import sys
from dataclasses import dataclass
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from django.apps import apps
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError
from django.dispatch import Signal
from django.test import TestCase

from netbox_change_control.merge_guard import (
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

    def test_plugin_registers_guard_only_when_branching_is_installed(self):
        config = apps.get_app_config('netbox_change_control')
        with (
            patch('netbox_change_control.apps.is_installed') as installed,
            patch('netbox_change_control.merge_guard.register_merge_guard') as register,
        ):
            installed.return_value = False
            config.ready()
            register.assert_not_called()
            installed.return_value = True
            config.ready()
            register.assert_called_once_with()
