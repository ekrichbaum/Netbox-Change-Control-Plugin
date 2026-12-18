from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.urls import reverse

from netbox_change_control.forms import ChangeRequestForm
from netbox_change_control.models import AuditEvent, ChangeRequest, ChangeRevision
from netbox_change_control.services import StaleRevision, save_draft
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
        form = ChangeRequestForm(data={**self.data, **overrides})
        self.assertTrue(form.is_valid(), form.errors)
        return form.cleaned_data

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
