from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.models.deletion import ProtectedError
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from integration_tests.settings import clear_events
from netbox_branching.models import Branch

from netbox_change_control.forms import ChangeRequestForm
from netbox_change_control.models import (
    AuditEvent, BranchMergeBlock, BranchReference, ChangeRequest, ChangeRevision,
)
from netbox_change_control.services import (
    InvalidBranch, InvalidImplementer, StaleRevision, create_draft_branch, save_draft,
)
from utilities.querysets import RestrictedQuerySet


class DraftTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='requester')
        self.user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='netbox_change_control',
            codename__in=('add_changerequest', 'change_changerequest', 'view_changerequest'),
        ))
        self.data = {
            'title': 'Upgrade router', 'description': 'Upgrade', 'reason': 'Security',
            'change_type': 'normal', 'impact': 'medium', 'urgency': 'high',
        }

    def cleaned(self, **overrides):
        form = ChangeRequestForm(data={**self.data, **overrides}, user=self.user)
        self.assertTrue(form.is_valid(), form.errors)
        return form.cleaned_data

    def grant_branch_creation_permissions(self):
        self.user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='netbox_branching',
            codename__in=('add_branch', 'view_branch', 'change_branch'),
        ))
        self.user = get_user_model().objects.get(pk=self.user.pk)

    def test_create_and_replace_failed_branch_preserves_evidence(self):
        self.grant_branch_creation_permissions()
        change = save_draft(actor=self.user, data=self.cleaned())
        self.client.force_login(self.user)
        url = reverse('plugins:netbox_change_control:create_branch', args=[change.pk])
        self.assertContains(self.client.get(change.get_absolute_url()), 'Create branch')
        response = self.client.post(url, {'revision_number': 1})
        self.assertEqual(response.status_code, 302)
        change.refresh_from_db()
        first = change.branch_link.branch
        self.assertEqual(first.owner, self.user)
        self.assertEqual(change.revisions.get(number=2).plan['branch']['id'], first.pk)
        self.assertEqual(self.client.post(url, {'revision_number': 1}).status_code, 400)
        self.assertEqual(self.client.post(url, {'revision_number': 2}).status_code, 400)
        first.status = 'failed'
        first.save()
        self.assertContains(self.client.get(change.get_absolute_url()), 'Create replacement branch')
        self.assertEqual(self.client.post(url, {'revision_number': 2}).status_code, 302)
        change.refresh_from_db()
        self.assertNotEqual(change.branch_link.branch_id, first.pk)
        self.assertEqual(change.branch_references.count(), 2)
        self.assertTrue(Branch.objects.filter(pk=first.pk).exists())
        with self.assertRaises(ProtectedError), transaction.atomic():
            first.delete()
        self.assertEqual(change.revisions.get(number=3).plan['branch']['id'], change.branch_link.branch_id)

    def test_branch_creation_denies_permissions_and_rolls_back_audit_failure(self):
        change = save_draft(actor=self.user, data=self.cleaned())
        with self.assertRaises(PermissionDenied):
            create_draft_branch(actor=self.user, pk=change.pk, expected_revision=1)
        self.grant_branch_creation_permissions()
        original_save = Branch.save
        queued = []

        def save_with_enqueue(branch, *args, **kwargs):
            original_save(branch, *args, **kwargs)
            transaction.on_commit(lambda: queued.append(branch.pk), using=kwargs.get('using'))

        with (
            patch.object(Branch, 'save', save_with_enqueue),
            patch.object(AuditEvent.objects, 'using') as using,
            patch.object(clear_events, 'send') as clear,
        ):
            using.return_value.create.side_effect = RuntimeError('audit unavailable')
            with self.captureOnCommitCallbacks(execute=True):
                with self.assertRaisesMessage(RuntimeError, 'audit unavailable'):
                    create_draft_branch(actor=self.user, pk=change.pk, expected_revision=1)
            clear.assert_called_once()
        self.assertEqual(queued, [])
        change.refresh_from_db()
        self.assertIsNone(change.branch_link_id)
        self.assertFalse(Branch.objects.exists())
        self.assertEqual(change.revision_number, 1)

    def test_branch_creation_rechecks_branch_constraints(self):
        self.grant_branch_creation_permissions()
        change = save_draft(actor=self.user, data=self.cleaned())
        original_restrict = RestrictedQuerySet.restrict

        def restrict(queryset, user, action='view'):
            if queryset.model is Branch and action == 'add':
                return queryset.none()
            return original_restrict(queryset, user, action)

        with patch.object(RestrictedQuerySet, 'restrict', restrict):
            with self.assertRaises(PermissionDenied):
                create_draft_branch(actor=self.user, pk=change.pk, expected_revision=1)
        self.assertFalse(Branch.objects.exists())
        self.assertFalse(BranchReference.objects.exists())

    def test_enqueue_failure_retains_pending_branch_and_prevents_duplicate(self):
        self.grant_branch_creation_permissions()
        change = save_draft(actor=self.user, data=self.cleaned())
        original_save = Branch.save

        def save_with_failed_enqueue(branch, *args, **kwargs):
            branch.status = 'new'
            original_save(branch, *args, **kwargs)

            def enqueue():
                raise RuntimeError('queue unavailable')

            transaction.on_commit(enqueue, using=kwargs.get('using'))

        with patch.object(Branch, 'save', save_with_failed_enqueue), patch.object(clear_events, 'send') as clear:
            with self.assertRaisesMessage(RuntimeError, 'queue unavailable'):
                with self.captureOnCommitCallbacks(execute=True):
                    create_draft_branch(actor=self.user, pk=change.pk, expected_revision=1)
            clear.assert_not_called()
        change.refresh_from_db()
        self.assertEqual(change.branch_link.branch.status, 'new')
        self.assertEqual(change.revision_number, 2)
        with self.assertRaises(InvalidBranch):
            create_draft_branch(actor=self.user, pk=change.pk, expected_revision=2)
        form = ChangeRequestForm(data={**self.data, 'revision_number': 2}, instance=change, user=self.user)
        self.assertTrue(form.is_valid(), form.errors)
        with self.assertRaisesMessage(InvalidBranch, 'being provisioned'):
            save_draft(actor=self.user, data=form.cleaned_data, pk=change.pk, expected_revision=2)
        self.assertEqual(Branch.objects.count(), 1)

    def test_create_and_revise_preserves_snapshots_and_audit(self):
        change = save_draft(actor=self.user, data=self.cleaned())
        self.assertEqual(change.priority, 'P2')
        self.assertEqual(change.ticket_number, f'CHG-{change.created_at.year}-{change.pk:04d}')
        self.assertEqual(change.requester_snapshot, 'requester')
        self.assertEqual(change.revisions.get(number=1).plan['title'], 'Upgrade router')

        updated = save_draft(
            actor=self.user, data=self.cleaned(title='Upgrade firewall'), pk=change.pk,
            expected_revision=1,
        )
        self.assertEqual(updated.revision_number, 2)
        self.assertEqual(updated.revisions.get(number=1).plan['title'], 'Upgrade router')
        self.assertEqual(updated.revisions.get(number=2).plan['title'], 'Upgrade firewall')
        self.assertEqual(list(updated.audit_events.values_list('event_type', flat=True)), ['created', 'revised'])

        save_draft(actor=self.user, data=self.cleaned(title='Upgrade firewall'), pk=change.pk, expected_revision=2)
        self.assertEqual(ChangeRevision.objects.count(), 2)
        self.assertEqual(AuditEvent.objects.count(), 2)

    def test_stale_edit_and_audit_failure_leave_existing_data_unchanged(self):
        change = save_draft(actor=self.user, data=self.cleaned())
        with self.assertRaises(StaleRevision):
            save_draft(actor=self.user, data=self.cleaned(title='Stale'), pk=change.pk, expected_revision=0)
        with patch.object(AuditEvent.objects, 'using') as using:
            using.return_value.create.side_effect = RuntimeError('audit unavailable')
            with self.assertRaisesRegex(RuntimeError, 'audit unavailable'):
                save_draft(actor=self.user, data=self.cleaned(title='Not saved'), pk=change.pk, expected_revision=1)
        change.refresh_from_db()
        self.assertEqual(change.title, 'Upgrade router')
        self.assertEqual(change.revision_number, 1)
        self.assertEqual(ChangeRevision.objects.count(), 1)

    def test_permissions_are_enforced_and_window_is_validated(self):
        other = get_user_model().objects.create_user(username='other')
        with self.assertRaises(PermissionDenied):
            save_draft(actor=other, data=self.cleaned())
        form = ChangeRequestForm(data={
            **self.data, 'window_start': '2027-01-02T10:00', 'window_end': '2027-01-02T09:00',
        })
        self.assertFalse(form.is_valid())
        self.assertIn('maintenance window', str(form.errors))

    def test_draft_views_create_edit_and_deny_anonymous_access(self):
        list_url = reverse('plugins:netbox_change_control:changerequest_list')
        add_url = reverse('plugins:netbox_change_control:changerequest_add')
        self.assertEqual(self.client.get(list_url).status_code, 403)
        self.client.force_login(self.user)
        response = self.client.post(add_url, self.data)
        self.assertEqual(response.status_code, 302)
        change = ChangeRequest.objects.get()
        self.assertEqual(self.client.get(change.get_absolute_url()).status_code, 200)
        edit_url = reverse('plugins:netbox_change_control:changerequest_edit', args=[change.pk])
        response = self.client.post(edit_url, {**self.data, 'title': 'Edited', 'revision_number': 1})
        self.assertEqual(response.status_code, 302)
        response = self.client.post(edit_url, {**self.data, 'title': 'Stale', 'revision_number': 1})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'This draft changed since you opened it')
        change.refresh_from_db()
        self.assertEqual(change.title, 'Edited')

    def test_object_constraints_filter_views_and_roll_back_create(self):
        other = get_user_model().objects.create_user(username='other')
        other.user_permissions.add(*self.user.user_permissions.all())
        visible = save_draft(actor=self.user, data=self.cleaned())
        hidden = save_draft(actor=other, data=self.cleaned(title='Hidden'))
        original_restrict = RestrictedQuerySet.restrict

        def restrict_to_own(queryset, user, action='view'):
            return original_restrict(queryset, user, action).filter(requester=user)

        self.client.force_login(self.user)
        with patch.object(RestrictedQuerySet, 'restrict', restrict_to_own):
            response = self.client.get(reverse('plugins:netbox_change_control:changerequest_list'))
            self.assertContains(response, visible.title)
            self.assertNotContains(response, hidden.title)
            self.assertEqual(self.client.get(hidden.get_absolute_url()).status_code, 404)
            edit = reverse('plugins:netbox_change_control:changerequest_edit', args=[hidden.pk])
            self.assertEqual(self.client.post(edit, {**self.data, 'revision_number': 1}).status_code, 404)

        def deny_add(queryset, user, action='view'):
            if action == 'add':
                return queryset.none()
            return original_restrict(queryset, user, action)

        with patch.object(RestrictedQuerySet, 'restrict', deny_add):
            with self.assertRaises(PermissionDenied):
                save_draft(actor=self.user, data=self.cleaned(title='Denied'))
        self.assertFalse(ChangeRequest.objects.filter(title='Denied').exists())
        self.assertEqual(ChangeRevision.objects.count(), 2)
        self.assertEqual(AuditEvent.objects.count(), 2)

    def test_form_does_not_accept_forged_owner_or_priority(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse('plugins:netbox_change_control:changerequest_add'),
            {**self.data, 'priority': 'P4', 'requester': '999'},
        )
        self.assertEqual(response.status_code, 302)
        change = ChangeRequest.objects.get()
        self.assertEqual(change.priority, 'P2')
        self.assertEqual(change.requester, self.user)

    def test_method_of_procedure_is_saved_displayed_and_revisioned(self):
        self.client.force_login(self.user)
        add_url = reverse('plugins:netbox_change_control:changerequest_add')
        response = self.client.post(add_url, {
            **self.data, 'method_of_procedure': '1. Back up configuration.',
        })
        self.assertEqual(response.status_code, 302)
        change = ChangeRequest.objects.get()
        self.assertEqual(change.method_of_procedure, '1. Back up configuration.')
        self.assertEqual(
            change.revisions.get(number=1).plan['method_of_procedure'],
            '1. Back up configuration.',
        )
        self.assertContains(self.client.get(change.get_absolute_url()), '1. Back up configuration.')
        edit_url = reverse('plugins:netbox_change_control:changerequest_edit', args=[change.pk])
        self.assertContains(self.client.get(edit_url), '1. Back up configuration.')
        response = self.client.post(edit_url, {
            **self.data, 'method_of_procedure': '1. Back up and verify.',
            'revision_number': 1,
        })
        self.assertEqual(response.status_code, 302)
        change.refresh_from_db()
        self.assertEqual(change.method_of_procedure, '1. Back up and verify.')
        self.assertEqual(change.revisions.get(number=1).plan['method_of_procedure'], '1. Back up configuration.')
        self.assertEqual(change.revisions.get(number=2).plan['method_of_procedure'], '1. Back up and verify.')
        self.assertIn('method_of_procedure', change.audit_events.last().details['changed_fields'])

    def test_security_assessment_is_revisioned_and_used_for_normal_preview(self):
        self.client.force_login(self.user)
        add_url = reverse('plugins:netbox_change_control:changerequest_add')
        self.assertEqual(self.client.post(add_url, self.data).status_code, 302)
        change = ChangeRequest.objects.get()
        self.assertIsNone(change.security_relevant)
        self.assertIsNone(change.revisions.get(number=1).plan['security_relevant'])
        detail = self.client.get(change.get_absolute_url())
        self.assertContains(detail, 'Assess security relevance to preview the policy roles.')
        self.assertIsNone(detail.context['preview_roles'])

        edit_url = reverse('plugins:netbox_change_control:changerequest_edit', args=[change.pk])
        self.assertEqual(self.client.post(edit_url, {
            **self.data, 'security_relevant': 'True', 'revision_number': 1,
        }).status_code, 302)
        change.refresh_from_db()
        self.assertIs(change.security_relevant, True)
        self.assertIs(change.revisions.get(number=2).plan['security_relevant'], True)
        self.assertIsNone(change.revisions.get(number=1).plan['security_relevant'])
        self.assertIn('security_relevant', change.audit_events.last().details['changed_fields'])
        detail = self.client.get(change.get_absolute_url())
        self.assertEqual(detail.context['preview_roles'], ('PEER', 'SECURITY', 'CAB'))
        self.assertContains(detail, 'Informational only.')
        self.assertContains(detail, 'Proposed review order:')

        self.assertEqual(self.client.post(edit_url, {
            **self.data, 'security_relevant': 'False', 'revision_number': 2,
        }).status_code, 302)
        change.refresh_from_db()
        self.assertIs(change.security_relevant, False)
        self.assertIs(change.revisions.get(number=3).plan['security_relevant'], False)
        self.assertEqual(self.client.get(change.get_absolute_url()).context['preview_roles'], ('PEER', 'CAB'))
        form = self.client.get(edit_url).context['form']
        self.assertEqual(form['security_relevant'].value(), False)

    def test_emergency_and_standard_previews_and_invalid_assessment(self):
        self.client.force_login(self.user)
        change = save_draft(actor=self.user, data=self.cleaned(
            change_type='emergency', security_relevant='True',
        ))
        detail = self.client.get(change.get_absolute_url())
        self.assertEqual(set(detail.context['preview_roles']), {'CAB', 'MANAGEMENT', 'SECURITY'})
        self.assertContains(detail, 'Proposed concurrent roles')
        self.assertContains(detail, 'emergency classification requires separate authorization')

        change = save_draft(
            actor=self.user, data=self.cleaned(change_type='standard', security_relevant='True'),
            pk=change.pk, expected_revision=1,
        )
        detail = self.client.get(change.get_absolute_url())
        self.assertIsNone(detail.context['preview_roles'])
        self.assertContains(detail, 'eligibility has not been evaluated')
        form = ChangeRequestForm(data={**self.data, 'security_relevant': 'invalid'}, user=self.user)
        self.assertFalse(form.is_valid())
        self.assertIn('security_relevant', form.errors)

    def test_partial_draft_plan_checks_are_read_only(self):
        self.client.force_login(self.user)
        change = save_draft(actor=self.user, data=self.cleaned(test_plan='   '))
        detail = self.client.get(change.get_absolute_url())
        self.assertContains(detail, 'Test plan')
        self.assertContains(detail, 'Rollback plan')
        self.assertContains(detail, 'Security relevance assessment')
        self.assertContains(detail, 'not a preflight check or submission decision')
        self.assertEqual(detail.context['missing_plan_items'], [
            'Test plan', 'Rollback plan', 'Security relevance assessment',
        ])

        change = save_draft(
            actor=self.user,
            data=self.cleaned(test_plan='Verify connectivity', security_relevant='False'),
            pk=change.pk, expected_revision=1,
        )
        self.assertEqual(
            self.client.get(change.get_absolute_url()).context['missing_plan_items'],
            ['Rollback plan'],
        )
        change = save_draft(
            actor=self.user,
            data=self.cleaned(test_plan='Verify connectivity', rollback_plan='Restore config', security_relevant='False'),
            pk=change.pk, expected_revision=2,
        )
        revisions = ChangeRevision.objects.count()
        events = AuditEvent.objects.count()
        detail = self.client.get(change.get_absolute_url())
        self.assertEqual(detail.context['missing_plan_items'], [])
        self.assertContains(detail, 'The checked plan information is present.')
        self.assertContains(detail, 'Branch readiness, conflicts, authorship, and merge protection')
        self.assertContains(detail, 'Submission is not available.')
        self.assertEqual(ChangeRevision.objects.count(), revisions)
        self.assertEqual(AuditEvent.objects.count(), events)

    def test_implementer_is_revisioned_and_requires_an_active_account(self):
        self.user.user_permissions.add(Permission.objects.get(
            content_type__app_label='auth', codename='view_user',
        ))
        implementer = get_user_model().objects.create_user(username='implementer')
        inactive = get_user_model().objects.create_user(username='inactive', is_active=False)
        self.client.force_login(self.user)
        add_url = reverse('plugins:netbox_change_control:changerequest_add')
        response = self.client.post(add_url, {**self.data, 'implementer': implementer.pk})
        self.assertEqual(response.status_code, 302)
        change = ChangeRequest.objects.get()
        self.assertEqual(change.implementer_id, implementer.pk)
        self.assertEqual(change.revisions.get(number=1).plan['implementer'], {
            'id': implementer.pk, 'name': 'implementer',
        })
        self.assertContains(self.client.get(change.get_absolute_url()), 'implementer')
        with self.assertRaises(ProtectedError):
            implementer.delete()

        selected_data = self.cleaned(implementer=implementer.pk)
        implementer.is_active = False
        implementer.save(update_fields=['is_active'])
        other_change = save_draft(actor=self.user, data=self.cleaned(title='Another draft'))
        with self.assertRaisesMessage(InvalidImplementer, 'must be active'):
            save_draft(actor=self.user, data=selected_data, pk=other_change.pk, expected_revision=1)
        implementer.is_active = True
        implementer.save(update_fields=['is_active'])

        edit_url = reverse('plugins:netbox_change_control:changerequest_edit', args=[change.pk])
        response = self.client.post(edit_url, {
            **self.data, 'implementer': inactive.pk, 'revision_number': 1,
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn('implementer', response.context['form'].errors)
        change.refresh_from_db()
        self.assertEqual(change.implementer_id, implementer.pk)

        implementer.username = 'renamed'
        implementer.is_active = False
        implementer.save()
        response = self.client.post(edit_url, {
            **self.data, 'title': 'Updated', 'implementer': implementer.pk, 'revision_number': 1,
        })
        self.assertEqual(response.status_code, 302)
        change.refresh_from_db()
        self.assertEqual(change.revisions.get(number=2).plan['implementer']['name'], 'implementer')
        response = self.client.post(edit_url, {
            **self.data, 'title': 'Updated', 'implementer': '', 'revision_number': 2,
        })
        self.assertEqual(response.status_code, 302)
        change.refresh_from_db()
        self.assertIsNone(change.implementer_id)
        self.assertIsNone(change.revisions.get(number=3).plan['implementer'])
        self.assertIn('implementer', change.audit_events.last().details['changed_fields'])
        implementer.delete()
        self.assertEqual(change.revisions.get(number=1).plan['implementer']['name'], 'implementer')

    def test_implementer_visibility_restricts_selection_and_history(self):
        self.user.user_permissions.add(Permission.objects.get(
            content_type__app_label='auth', codename='view_user',
        ))
        hidden = get_user_model().objects.create_user(username='hidden-implementer')
        alternative = get_user_model().objects.create_user(username='alternative')
        change = save_draft(actor=self.user, data=self.cleaned(implementer=hidden.pk))
        original_restrict = RestrictedQuerySet.restrict

        def restrict_users(queryset, user, action='view'):
            queryset = original_restrict(queryset, user, action)
            return queryset.exclude(pk=hidden.pk) if queryset.model is get_user_model() else queryset

        self.client.force_login(self.user)
        with patch.object(RestrictedQuerySet, 'restrict', restrict_users):
            detail = self.client.get(change.get_absolute_url())
            self.assertContains(detail, 'Restricted user')
            self.assertNotContains(detail, 'hidden-implementer')
            edit_url = reverse('plugins:netbox_change_control:changerequest_edit', args=[change.pk])
            self.assertNotContains(self.client.get(edit_url), 'hidden-implementer')
            response = self.client.post(edit_url, {
                **self.data, 'title': 'Safe edit', 'implementer': alternative.pk, 'revision_number': 1,
            })
            self.assertEqual(response.status_code, 302)
            change.refresh_from_db()
            self.assertEqual(change.implementer_id, hidden.pk)
            data = self.cleaned()
            data['implementer'] = alternative
            with self.assertRaises(InvalidImplementer):
                save_draft(actor=self.user, data=data, pk=change.pk, expected_revision=2)
            data['implementer'] = hidden
            with self.assertRaises(InvalidImplementer):
                save_draft(actor=self.user, data=data)

    def grant_branch_permissions(self, user):
        user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='netbox_branching',
            codename__in=('view_branch', 'change_branch'),
        ))

    def test_branch_selection_is_informational_revisioned_and_reserved(self):
        self.grant_branch_permissions(self.user)
        first = Branch.objects.create(name='First test branch')
        second = Branch.objects.create(name='Second test branch')
        self.client.force_login(self.user)
        add_url = reverse('plugins:netbox_change_control:changerequest_add')
        response = self.client.post(add_url, {**self.data, 'branch': first.pk})
        self.assertEqual(response.status_code, 302)
        change = ChangeRequest.objects.get()
        self.assertEqual(change.branch_link.branch_id, first.pk)
        self.assertFalse(BranchMergeBlock.objects.exists())
        self.assertEqual(change.revisions.get(number=1).plan['branch'], {
            'id': first.pk, 'name': first.name,
        })
        detail = self.client.get(change.get_absolute_url())
        self.assertContains(detail, 'First test branch')
        self.assertContains(detail, 'do not prevent merges')

        edit_url = reverse('plugins:netbox_change_control:changerequest_edit', args=[change.pk])
        response = self.client.post(edit_url, {**self.data, 'branch': second.pk, 'revision_number': 1})
        self.assertEqual(response.status_code, 302)
        change.refresh_from_db()
        self.assertEqual(change.branch_link.branch_id, second.pk)
        self.assertEqual(change.revisions.get(number=2).plan['branch']['id'], second.pk)
        self.assertIn('branch', change.audit_events.last().details['changed_fields'])
        self.assertEqual(BranchReference.objects.filter(change_request=change).count(), 2)
        with self.assertRaises(ProtectedError):
            first.delete()
        with self.assertRaises(ProtectedError):
            second.delete()

        another = self.cleaned(title='Another request')
        another['branch'] = first
        with self.assertRaisesMessage(InvalidBranch, 'already associated'):
            save_draft(actor=self.user, data=another)
        self.assertEqual(ChangeRequest.objects.count(), 1)
        response = self.client.post(edit_url, {**self.data, 'branch': first.pk, 'revision_number': 2})
        self.assertEqual(response.status_code, 302)
        change.refresh_from_db()
        self.assertEqual(change.branch_link.branch_id, first.pk)
        self.assertEqual(BranchReference.objects.count(), 2)
        response = self.client.post(edit_url, {**self.data, 'branch': '', 'revision_number': 3})
        self.assertEqual(response.status_code, 302)
        change.refresh_from_db()
        self.assertIsNone(change.branch_link_id)
        self.assertIsNone(change.revisions.get(number=4).plan['branch'])
        with self.assertRaises(ProtectedError):
            first.delete()

    def test_branch_reference_rolls_back_if_audit_fails(self):
        self.grant_branch_permissions(self.user)
        branch = Branch.objects.create(name='Test branch')
        data = self.cleaned(branch=branch.pk)
        with patch.object(AuditEvent.objects, 'using') as using:
            using.return_value.create.side_effect = RuntimeError('audit unavailable')
            with self.assertRaisesMessage(RuntimeError, 'audit unavailable'):
                save_draft(actor=self.user, data=data)
        self.assertFalse(ChangeRequest.objects.exists())
        self.assertFalse(BranchReference.objects.exists())

    def test_branch_visibility_and_permissions_are_enforced(self):
        self.grant_branch_permissions(self.user)
        branch = Branch.objects.create(name='Sensitive branch')
        change = save_draft(actor=self.user, data=self.cleaned(branch=branch.pk))
        other = get_user_model().objects.create_user(username='other')
        other.user_permissions.add(*self.user.user_permissions.filter(
            content_type__app_label='netbox_change_control'
        ))
        self.client.force_login(other)
        detail = self.client.get(change.get_absolute_url())
        self.assertContains(detail, 'Restricted branch')
        self.assertNotContains(detail, 'Sensitive branch')
        edit_url = reverse('plugins:netbox_change_control:changerequest_edit', args=[change.pk])
        edit_page = self.client.get(edit_url)
        self.assertNotContains(edit_page, 'Sensitive branch')
        self.assertContains(edit_page, 'You cannot change the branch reference')
        response = self.client.post(edit_url, {
            **self.data, 'title': 'Permitted edit', 'branch': '', 'revision_number': 1,
        })
        self.assertEqual(response.status_code, 302)
        change.refresh_from_db()
        self.assertEqual(change.branch_link.branch_id, branch.pk)

        forged = self.cleaned()
        forged['branch'] = branch
        with self.assertRaisesMessage(InvalidBranch, 'must be able to view and change'):
            save_draft(actor=other, data=forged)

    def test_unready_and_object_restricted_branches_cannot_be_selected(self):
        self.grant_branch_permissions(self.user)
        unready = Branch.objects.create(name='Unready', status='new')
        hidden = Branch.objects.create(name='Hidden')
        original_restrict = RestrictedQuerySet.restrict

        def restrict_branches(queryset, user, action='view'):
            queryset = original_restrict(queryset, user, action)
            return queryset.exclude(pk=hidden.pk) if queryset.model is Branch else queryset

        with patch.object(RestrictedQuerySet, 'restrict', restrict_branches):
            for branch in (unready, hidden):
                form = ChangeRequestForm(data={**self.data, 'branch': branch.pk}, user=self.user)
                self.assertFalse(form.is_valid())
                data = self.cleaned()
                data['branch'] = branch
                with self.assertRaises(InvalidBranch):
                    save_draft(actor=self.user, data=data)


class MethodOfProcedureMigrationTests(TransactionTestCase):
    def test_existing_drafts_and_revisions_survive_migration(self):
        def restore_migrations():
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())

        self.addCleanup(restore_migrations)
        executor = MigrationExecutor(connection)
        executor.migrate([('netbox_change_control', '0001_initial')])
        old_apps = executor.loader.project_state([('netbox_change_control', '0001_initial')]).apps
        user = old_apps.get_model('auth', 'User').objects.create(username='existing')
        change = old_apps.get_model('netbox_change_control', 'ChangeRequest').objects.create(
            title='Existing draft', impact='low', urgency='low', priority='P4',
            requester_id=user.pk, requester_snapshot='existing',
        )
        old_apps.get_model('netbox_change_control', 'ChangeRevision').objects.create(
            change_request_id=change.pk, number=1, actor_id=user.pk,
            actor_snapshot='existing', plan={'title': 'Existing draft'},
        )

        executor = MigrationExecutor(connection)
        executor.migrate([('netbox_change_control', '0002_changerequest_method_of_procedure')])
        new_apps = executor.loader.project_state([
            ('netbox_change_control', '0002_changerequest_method_of_procedure')
        ]).apps
        change = new_apps.get_model('netbox_change_control', 'ChangeRequest').objects.get(pk=change.pk)
        self.assertEqual(change.method_of_procedure, '')
        self.assertEqual(change.revisions.get().plan, {'title': 'Existing draft'})

    def test_existing_drafts_remain_unlinked_after_branch_migration(self):
        def restore_migrations():
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())

        self.addCleanup(restore_migrations)
        executor = MigrationExecutor(connection)
        executor.migrate([('netbox_change_control', '0003_branchmergeblock')])
        old_apps = executor.loader.project_state([('netbox_change_control', '0003_branchmergeblock')]).apps
        user = old_apps.get_model('auth', 'User').objects.create(username='existing')
        old_change = old_apps.get_model('netbox_change_control', 'ChangeRequest').objects.create(
            title='Existing draft', impact='low', urgency='low', priority='P4',
            requester_id=user.pk, requester_snapshot='existing',
        )
        old_apps.get_model('netbox_change_control', 'ChangeRevision').objects.create(
            change_request_id=old_change.pk, number=1, actor_id=user.pk,
            actor_snapshot='existing', plan={'title': 'Existing draft'},
        )
        executor = MigrationExecutor(connection)
        executor.migrate([('netbox_change_control', '0004_branch_reference')])
        new_apps = executor.loader.project_state([('netbox_change_control', '0004_branch_reference')]).apps
        change = new_apps.get_model('netbox_change_control', 'ChangeRequest').objects.get(pk=old_change.pk)
        self.assertIsNone(change.branch_link_id)
        self.assertEqual(change.revisions.get().plan, {'title': 'Existing draft'})

    def test_existing_drafts_remain_unassessed_after_security_migration(self):
        def restore_migrations():
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())

        self.addCleanup(restore_migrations)
        executor = MigrationExecutor(connection)
        executor.migrate([('netbox_change_control', '0004_branch_reference')])
        old_apps = executor.loader.project_state([('netbox_change_control', '0004_branch_reference')]).apps
        user = old_apps.get_model('auth', 'User').objects.create(username='existing')
        old_change = old_apps.get_model('netbox_change_control', 'ChangeRequest').objects.create(
            title='Existing draft', impact='low', urgency='low', priority='P4',
            requester_id=user.pk, requester_snapshot='existing',
        )
        old_apps.get_model('netbox_change_control', 'ChangeRevision').objects.create(
            change_request_id=old_change.pk, number=1, actor_id=user.pk,
            actor_snapshot='existing', plan={'title': 'Existing draft'},
        )
        executor = MigrationExecutor(connection)
        executor.migrate([('netbox_change_control', '0005_changerequest_security_relevant')])
        new_apps = executor.loader.project_state([
            ('netbox_change_control', '0005_changerequest_security_relevant')
        ]).apps
        change = new_apps.get_model('netbox_change_control', 'ChangeRequest').objects.get(pk=old_change.pk)
        self.assertIsNone(change.security_relevant)
        self.assertEqual(change.revisions.get().plan, {'title': 'Existing draft'})

    def test_existing_drafts_remain_unassigned_after_implementer_migration(self):
        def restore_migrations():
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())

        self.addCleanup(restore_migrations)
        executor = MigrationExecutor(connection)
        executor.migrate([('netbox_change_control', '0005_changerequest_security_relevant')])
        old_apps = executor.loader.project_state([
            ('netbox_change_control', '0005_changerequest_security_relevant')
        ]).apps
        user = old_apps.get_model('auth', 'User').objects.create(username='existing')
        old_change = old_apps.get_model('netbox_change_control', 'ChangeRequest').objects.create(
            title='Existing draft', impact='low', urgency='low', priority='P4',
            requester_id=user.pk, requester_snapshot='existing', security_relevant=False,
        )
        old_apps.get_model('netbox_change_control', 'ChangeRevision').objects.create(
            change_request_id=old_change.pk, number=1, actor_id=user.pk,
            actor_snapshot='existing', plan={'title': 'Existing draft', 'security_relevant': False},
        )
        executor = MigrationExecutor(connection)
        executor.migrate([('netbox_change_control', '0006_changerequest_implementer_and_more')])
        new_apps = executor.loader.project_state([
            ('netbox_change_control', '0006_changerequest_implementer_and_more')
        ]).apps
        change = new_apps.get_model('netbox_change_control', 'ChangeRequest').objects.get(pk=old_change.pk)
        self.assertIsNone(change.implementer_id)
        self.assertEqual(change.implementer_snapshot, '')
        self.assertEqual(change.revisions.get().plan, {'title': 'Existing draft', 'security_relevant': False})
