"""Compatibility probes for NetBox Branching, not merge protection."""

import logging
import uuid
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import Mock, patch

from django.apps import apps

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db import connections
from django.dispatch import Signal
from django.test import RequestFactory, SimpleTestCase, TransactionTestCase
from django.urls import reverse

BRANCHING_INSTALLED = apps.is_installed('netbox_branching')
if BRANCHING_INSTALLED:
    from rest_framework.test import APIRequestFactory, force_authenticate

    from core.signals import handle_changed_object
    from dcim.models import Site
    from netbox.context_managers import event_tracking
    from netbox_branching.api.views import BranchViewSet
    from netbox_branching.choices import BranchStatusChoices
    from netbox_branching.forms import BranchMergeForm
    from netbox_branching.jobs import MergeBranchJob
    from netbox_branching.models import Branch
    from netbox_branching.signals import pre_merge
    from netbox_branching.utilities import BranchActionIndicator, activate_branch
    from netbox_change_control.merge_guard import prevent_blocked_merge


@skipUnless(BRANCHING_INSTALLED, 'NetBox Branching is required')
class MergeValidatorCompatibilityTests(SimpleTestCase):
    def setUp(self):
        super().setUp()
        validators = patch.dict(Branch._preaction_validators, {'merge': set()})
        validators.start()
        self.addCleanup(validators.stop)
        self.branch = Branch(name='Compatibility probe', status=BranchStatusChoices.READY)
        self.calls = []

        def deny(branch):
            self.calls.append(branch)
            return BranchActionIndicator(False, 'Blocked for compatibility test')

        self.deny = deny
        Branch.register_preaction_check(deny, 'merge')

    def isolate_plugin_pre_merge(self):
        sync_receivers, _ = pre_merge._live_receivers(Branch)
        self.assertIn(prevent_blocked_merge, sync_receivers)
        signal = Signal()
        signal.connect(prevent_blocked_merge, sender=Branch)
        patcher = patch('netbox_branching.models.branches.pre_merge', signal)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_committed_direct_merge_and_job_invoke_validator(self):
        with self.assertRaisesRegex(Exception, 'not permitted'):
            self.branch.merge(user=None, commit=True)
        self.assertEqual(self.calls, [self.branch])

        branch = Branch(name='Job compatibility probe', status=BranchStatusChoices.READY)
        job = SimpleNamespace(object=branch, user=None, data={})
        runner = MergeBranchJob.__new__(MergeBranchJob)
        runner.job = job
        handler = logging.NullHandler()
        logger = logging.getLogger('netbox_branching.branch.merge')
        self.addCleanup(logger.removeHandler, handler)
        with (
            patch('netbox_branching.jobs.ListHandler', return_value=handler),
            patch.object(Branch, 'get_unmerged_changes', return_value=object()),
            patch.object(Branch, 'get_unsynced_changes') as unsynced,
            patch.object(MergeBranchJob, '_snapshot_changes_summary', return_value={}),
        ):
            unsynced.return_value.exists.return_value = False
            with self.assertRaisesRegex(Exception, 'not permitted'):
                runner.run(commit=True)
        self.assertEqual(self.calls, [self.branch, branch])

    def test_api_enqueues_before_the_merge_validator_runs(self):
        class Enqueued(Exception):
            pass

        request = APIRequestFactory().post('/merge/', {'commit': True}, format='json')
        user = SimpleNamespace(is_authenticated=True, has_perm=lambda permission: True)
        force_authenticate(request, user=user)
        view = BranchViewSet.as_view({'post': 'merge'})
        with (
            patch.object(BranchViewSet, 'get_permissions', return_value=[]),
            patch.object(BranchViewSet, 'get_object', return_value=self.branch),
            patch.object(BranchViewSet, '_check_conflicts', return_value=None),
            patch.object(MergeBranchJob, 'enqueue', side_effect=Enqueued) as enqueue,
        ):
            with self.assertRaises(Enqueued):
                view(request, pk=1)
        self.assertTrue(enqueue.call_args.kwargs['commit'])
        self.assertEqual(self.calls, [])

    def test_ui_form_disables_commit_when_validator_denies(self):
        with patch('netbox_branching.forms.misc.get_conflicts_token', return_value=None):
            form = BranchMergeForm(
                self.branch, {'commit': 'on', 'merge_strategy': 'iterative'},
                allow_commit=self.branch.can_merge,
            )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.cleaned_data['commit'])

    def test_dry_run_does_not_invoke_merge_validator(self):
        class ChangesReached(Exception):
            pass

        with (
            patch('netbox_branching.models.branches.pre_merge.send'),
            patch.object(Branch, 'get_unmerged_changes', side_effect=ChangesReached),
        ):
            with self.assertRaises(ChangesReached):
                self.branch.merge(user=None, commit=False)
        self.assertEqual(self.calls, [])

    def test_cached_permission_does_not_follow_later_policy_changes(self):
        allowed = {'value': True}

        def changing_validator(branch):
            return BranchActionIndicator(allowed['value'])

        Branch._preaction_validators['merge'].remove(self.deny)
        Branch.register_preaction_check(changing_validator, 'merge')
        self.assertTrue(self.branch.can_merge)
        allowed['value'] = False
        self.assertTrue(self.branch.can_merge)
        fresh = Branch(name='Fresh compatibility probe', status=BranchStatusChoices.READY)
        self.assertFalse(fresh.can_merge)

    def test_plugin_signal_blocks_cached_and_dry_run_merges(self):
        self.isolate_plugin_pre_merge()
        Branch._preaction_validators['merge'].remove(self.deny)
        self.assertTrue(self.branch.can_merge)
        with (
            patch('netbox_change_control.merge_guard.is_branch_merge_blocked', return_value=True),
            patch.object(Branch, 'get_unmerged_changes') as changes,
        ):
            for commit in (True, False):
                with self.subTest(commit=commit):
                    with self.assertRaisesMessage(PermissionDenied, 'blocked from merging'):
                        self.branch.merge(user=None, commit=commit)
            changes.assert_not_called()

    def test_plugin_signal_blocks_job_with_cached_permission(self):
        self.isolate_plugin_pre_merge()
        Branch._preaction_validators['merge'].remove(self.deny)
        self.assertTrue(self.branch.can_merge)
        runner = MergeBranchJob.__new__(MergeBranchJob)
        runner.job = SimpleNamespace(object=self.branch, user=None, data={})
        handler = logging.NullHandler()
        logger = logging.getLogger('netbox_branching.branch.merge')
        self.addCleanup(logger.removeHandler, handler)
        with (
            patch('netbox_change_control.merge_guard.is_branch_merge_blocked', return_value=True),
            patch('netbox_branching.jobs.ListHandler', return_value=handler),
            patch.object(Branch, 'get_unmerged_changes', return_value=object()) as changes,
            patch.object(Branch, 'get_unsynced_changes') as unsynced,
            patch.object(MergeBranchJob, '_snapshot_changes_summary', return_value={}),
        ):
            unsynced.return_value.exists.return_value = False
            with self.assertRaisesMessage(PermissionDenied, 'blocked from merging'):
                runner.run(commit=True)
            self.assertEqual(changes.call_count, 1)


@skipUnless(BRANCHING_INSTALLED, 'NetBox Branching is required')
class BranchAuthorshipProbeTests(SimpleTestCase):
    def test_change_logging_requires_request_context(self):
        object_change = Mock(has_changes=True)
        instance = SimpleNamespace(to_objectchange=Mock(return_value=object_change))
        instance._meta = SimpleNamespace(model_name='site')
        user = SimpleNamespace(username='author')
        request = SimpleNamespace(user=user, id=uuid.uuid4())
        with (
            patch('core.signals.current_request') as current_request,
            patch('core.signals.events_queue'),
            patch('core.signals.enqueue_event'),
            patch('core.signals.model_inserts'),
        ):
            current_request.get.return_value = None
            handle_changed_object(sender=object, instance=instance, created=True)
            instance.to_objectchange.assert_not_called()
            object_change.save.assert_not_called()

            current_request.get.return_value = request
            handle_changed_object(sender=object, instance=instance, created=True)
            object_change.save.assert_called_once_with()
            self.assertIs(object_change.user, user)
            self.assertEqual(object_change.request_id, request.id)

    def test_sync_generated_record_uses_sync_operator(self):
        branch = Branch(name='Authorship probe')
        branch.__dict__['connection_name'] = 'sync_probe'
        sync_operator = SimpleNamespace(username='sync-operator')
        model = SimpleNamespace(_meta=SimpleNamespace(verbose_name='site'))
        changes = {
            (1, 2): {
                'content_type_id': 1,
                'object_id': 2,
                'object_repr': 'Test site',
                'model_class': model,
                'prechange_data': {'name': 'before'},
                'postchange_data': {'name': 'after'},
                'user_names': ['main-author'],
            },
        }
        with patch('netbox_branching.models.branches.ObjectChange_') as object_change:
            object_change._meta.get_field.return_value.max_length = 200
            branch._flush_sync_buffer(changes, sync_operator, uuid.uuid4(), Mock())

        created = object_change.objects.using.return_value.create.call_args.kwargs
        self.assertIs(created['user'], sync_operator)
        self.assertEqual(created['user_name'], 'sync-operator')
        self.assertIn('main-author', created['message'])


@skipUnless(BRANCHING_INSTALLED, 'NetBox Branching is required')
class BranchAuthorshipCompatibilityTests(TransactionTestCase):
    def test_sync_records_its_operator_as_a_branch_change_author(self):
        user_model = get_user_model()
        branch_author = user_model.objects.create_user(username='cc-branch-author')
        main_author = user_model.objects.create_user(username='cc-main-author')
        sync_operator = user_model.objects.create_user(username='cc-sync-operator')

        def request_for(user):
            request = RequestFactory().get(reverse('home'))
            request.id = uuid.uuid4()
            request.user = user
            return request

        with event_tracking(request_for(main_author)):
            site = Site.objects.create(name='CC compatibility site', slug='cc-compatibility-site')

        branch = Branch(name=f'cc-compatibility-{uuid.uuid4().hex[:12]}')
        branch.save(provision=False)

        def delete_test_branch():
            connections[branch.connection_name].close()
            existing = Branch.objects.filter(pk=branch.pk).first()
            if existing is not None:
                existing.delete()

        self.addCleanup(delete_test_branch)
        branch.provision(user=branch_author)
        branch.refresh_from_db()

        with activate_branch(branch), event_tracking(request_for(branch_author)):
            branch_site = Site.objects.get(pk=site.pk)
            branch_site.snapshot()
            branch_site.description = 'Edited on the branch'
            branch_site.save()

        with event_tracking(request_for(main_author)):
            site.snapshot()
            site.name = 'CC compatibility site updated'
            site.save()

        with patch.dict(Branch._preaction_validators, {'sync': set()}):
            branch.sync(user=sync_operator, commit=True)

        changes = list(branch.get_unmerged_changes().values('user_id', 'user_name', 'message'))
        self.assertTrue(any(change['user_id'] == branch_author.pk for change in changes))
        self.assertTrue(any(
            change['user_id'] == sync_operator.pk
            and change['message'].startswith('Synced from main (originally by ')
            for change in changes
        ))
