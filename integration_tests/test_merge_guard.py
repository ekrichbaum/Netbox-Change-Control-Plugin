import sys
from dataclasses import dataclass
from io import StringIO
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError
from django.dispatch import Signal
from django.test import TestCase
from django.urls import reverse

from netbox_change_control.merge_guard import (
    get_merge_guard_status,
    is_branch_merge_blocked,
    prevent_blocked_merge,
    register_merge_guard,
    validate_branch_merge,
)
from netbox_change_control.models import BranchMergeBlock


@dataclass
class FakeIndicator:
    permitted: bool
    message: str = ''


class MergeGuardTests(TestCase):
    def setUp(self):
        self.branch = SimpleNamespace(pk=7)
        utilities = ModuleType('netbox_branching.utilities')
        utilities.BranchActionIndicator = FakeIndicator
        modules = patch.dict(sys.modules, {'netbox_branching.utilities': utilities})
        modules.start()
        self.addCleanup(modules.stop)

    def test_only_marked_branches_are_blocked(self):
        BranchMergeBlock.objects.create(branch_id=7)
        self.assertTrue(is_branch_merge_blocked(self.branch))
        self.assertFalse(validate_branch_merge(self.branch).permitted)
        with self.assertRaisesMessage(PermissionDenied, 'blocked from merging'):
            prevent_blocked_merge(sender=object, branch=self.branch)

        other = SimpleNamespace(pk=8)
        self.assertFalse(is_branch_merge_blocked(other))
        self.assertTrue(validate_branch_merge(other).permitted)
        prevent_blocked_merge(sender=object, branch=other)

    def test_database_errors_do_not_allow_merges(self):
        with patch.object(BranchMergeBlock.objects, 'using', side_effect=DatabaseError('unavailable')):
            with self.assertRaisesMessage(DatabaseError, 'unavailable'):
                validate_branch_merge(self.branch)
            with self.assertRaisesMessage(DatabaseError, 'unavailable'):
                prevent_blocked_merge(sender=object, branch=self.branch)

    def test_registration_is_idempotent(self):
        class FakeBranch:
            validators = set()

            @classmethod
            def register_preaction_check(cls, func, action):
                self.assertEqual(action, 'merge')
                cls.validators.add(func)

        models = ModuleType('netbox_branching.models')
        models.Branch = FakeBranch
        signals = ModuleType('netbox_branching.signals')
        signals.pre_merge = Signal()
        with patch.dict(sys.modules, {
            'netbox_branching.models': models, 'netbox_branching.signals': signals,
        }):
            register_merge_guard()
            register_merge_guard()
        self.assertEqual(FakeBranch.validators, {validate_branch_merge})
        self.assertEqual(len(signals.pre_merge.receivers), 1)

    def test_plugin_requires_branching_and_registers_guard(self):
        config = apps.get_app_config('netbox_change_control')
        with (
            patch('netbox_change_control.apps.is_installed') as installed,
            patch('netbox_change_control.merge_guard.register_merge_guard') as register,
            patch('netbox_change_control.inventory_guard.register_inventory_guard') as inventory_register,
        ):
            installed.return_value = False
            with self.assertRaisesMessage(ImproperlyConfigured, 'requires NetBox Branching'):
                config.ready()
            register.assert_not_called()
            installed.return_value = True
            config.ready()
            register.assert_called_once_with()
            inventory_register.assert_called_once_with()

    def test_status_checks_real_registration_and_table(self):
        class FakeBranch:
            _preaction_validators = {'merge': {validate_branch_merge}}

        package = ModuleType('netbox_branching')
        package.__version__ = '1.2.5'
        models = ModuleType('netbox_branching.models')
        models.Branch = FakeBranch
        signals = ModuleType('netbox_branching.signals')
        signals.pre_merge = Signal()
        signals.pre_merge.connect(prevent_blocked_merge, sender=FakeBranch)
        with (
            patch.dict(sys.modules, {
                'netbox_branching': package,
                'netbox_branching.models': models,
                'netbox_branching.signals': signals,
            }),
            patch('netbox_change_control.merge_guard.apps.is_installed', return_value=True),
        ):
            status = get_merge_guard_status()
            self.assertTrue(status['checks_passed'])
            self.assertTrue(status['guard_table_readable'])

            signals.pre_merge.disconnect(prevent_blocked_merge, sender=FakeBranch)
            self.assertFalse(get_merge_guard_status()['checks_passed'])
            signals.pre_merge.connect(prevent_blocked_merge, sender=FakeBranch)
            FakeBranch._preaction_validators['merge'].clear()
            self.assertFalse(get_merge_guard_status()['checks_passed'])
            FakeBranch._preaction_validators['merge'].add(validate_branch_merge)
            package.__version__ = '9.0.0'
            self.assertFalse(get_merge_guard_status()['checks_passed'])

    def test_status_fails_when_table_cannot_be_read(self):
        with patch.object(BranchMergeBlock.objects, 'using', side_effect=DatabaseError('unavailable')):
            with self.assertRaisesMessage(DatabaseError, 'unavailable'):
                get_merge_guard_status()

    def test_status_view_requires_active_superuser_and_disables_caching(self):
        url = reverse('plugins:netbox_change_control:merge_guard_status')
        self.assertEqual(self.client.get(url).status_code, 403)
        user = get_user_model().objects.create_user(username='ordinary')
        self.client.force_login(user)
        self.assertEqual(self.client.get(url).status_code, 403)
        user.is_superuser = True
        user.save(update_fields=['is_superuser'])
        with patch('netbox_change_control.views.get_merge_guard_status') as status:
            status.return_value = {'checks_passed': True}
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertIn('no-store', response['Cache-Control'])
            status.return_value = {'checks_passed': False}
            self.assertEqual(self.client.get(url).status_code, 503)
            self.assertEqual(self.client.post(url).status_code, 405)
            user.is_active = False
            user.save(update_fields=['is_active'])
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_worker_job_reports_success_or_failure(self):
        jobs = ModuleType('netbox.jobs')
        jobs.JobRunner = type('JobRunner', (), {})
        with patch.dict(sys.modules, {'netbox.jobs': jobs}):
            from netbox_change_control.jobs import MergeGuardStatusJob

            runner = SimpleNamespace(logger=Mock())
            with patch('netbox_change_control.jobs.get_merge_guard_status') as status:
                status.return_value = {'checks_passed': True}
                MergeGuardStatusJob.run(runner)
                runner.logger.info.assert_called_once()
                status.return_value = {'checks_passed': False}
                with self.assertRaisesMessage(RuntimeError, 'not registered or supported'):
                    MergeGuardStatusJob.run(runner)
                status.side_effect = DatabaseError('unavailable')
                with self.assertRaisesMessage(DatabaseError, 'unavailable'):
                    MergeGuardStatusJob.run(runner)

    def test_worker_command_uses_branch_merge_queue(self):
        models = ModuleType('netbox_branching.models')
        models.Branch = SimpleNamespace(_meta=SimpleNamespace(model_name='branch'))
        rqworker = ModuleType('utilities.rqworker')
        rqworker.get_queue_for_model = Mock(return_value='branch-queue')
        jobs = ModuleType('netbox_change_control.jobs')
        jobs.MergeGuardStatusJob = Mock()
        job = jobs.MergeGuardStatusJob.enqueue.return_value
        job.pk = 42
        job.get_absolute_url.return_value = '/core/jobs/42/'
        output = StringIO()
        with (
            patch.dict(sys.modules, {
                'netbox_branching.models': models,
                'utilities.rqworker': rqworker,
                'netbox_change_control.jobs': jobs,
            }),
            patch('netbox_change_control.management.commands.check_change_control_worker.apps.is_installed',
                  return_value=True),
        ):
            call_command('check_change_control_worker', stdout=output)
        rqworker.get_queue_for_model.assert_called_once_with('branch')
        jobs.MergeGuardStatusJob.enqueue.assert_called_once_with(queue_name='branch-queue')
        self.assertIn('diagnostic job 42 on queue branch-queue', output.getvalue())

    def test_worker_command_requires_branching(self):
        with patch(
            'netbox_change_control.management.commands.check_change_control_worker.apps.is_installed',
            return_value=False,
        ):
            with self.assertRaisesMessage(CommandError, 'must be installed and enabled'):
                call_command('check_change_control_worker', stdout=StringIO())
