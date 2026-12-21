import sys
from io import StringIO
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.db.models import Case, F, IntegerField, Value, When
from django.test import SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext


class BranchInspectionTests(SimpleTestCase):
    def setUp(self):
        self.changes = Mock()
        self.changes.aggregate.return_value = {
            'total': 4, 'missing_user': 1, 'missing_username': 1, 'possible_sync': 1,
        }
        self.changes.order_by.return_value.exclude.return_value.values_list.return_value.distinct.return_value = [10, 20]
        self.events = Mock()
        self.events.using.return_value.filter.return_value.count.return_value = 2
        self.branch = SimpleNamespace(
            pk=7, status='ready', ready=True, get_unmerged_changes=Mock(return_value=self.changes),
            events=self.events,
        )
        self.validator = Mock()

        class FakeBranch:
            class DoesNotExist(Exception):
                pass

        self.branch_model = FakeBranch
        FakeBranch.objects = Mock()
        FakeBranch.objects.using.return_value.get.return_value = self.branch
        FakeBranch._preaction_validators = {'merge': {self.validator}}
        package = ModuleType('netbox_branching')
        package.__version__ = '1.2.5'
        models = ModuleType('netbox_branching.models')
        models.Branch = FakeBranch
        choices = ModuleType('netbox_branching.choices')
        choices.BranchEventTypeChoices = SimpleNamespace(SYNCED='synced')
        self.package = package
        self.modules = patch.dict(sys.modules, {
            'netbox_branching': package, 'netbox_branching.models': models, 'netbox_branching.choices': choices,
        })
        self.modules.start()
        self.addCleanup(self.modules.stop)
        installed = patch(
            'netbox_change_control.management.commands.inspect_change_control_branch.apps.is_installed',
            return_value=True,
        )
        installed.start()
        self.addCleanup(installed.stop)
        self.users = Mock()
        self.users._default_manager.using.return_value.filter.return_value.values_list.return_value = [10]
        user_model = patch(
            'netbox_change_control.management.commands.inspect_change_control_branch.get_user_model',
            return_value=self.users,
        )
        user_model.start()
        self.addCleanup(user_model.stop)

    def test_reports_counts_without_executing_validators(self):
        output = StringIO()
        call_command('inspect_change_control_branch', '7', stdout=output)
        text = output.getvalue()
        self.assertIn('Unmerged change records: 4', text)
        self.assertIn('Distinct recorded user IDs: 2', text)
        self.assertIn('Recorded user IDs with no current account: 1', text)
        self.assertIn('Records matching the sync message prefix: 1', text)
        self.assertIn('Recorded successful sync events: 2', text)
        self.assertIn('Merge validators registered in this process: 1', text)
        self.assertIn('NOT VERIFIED', text)
        self.validator.assert_not_called()
        self.branch_model.objects.using.assert_called_once_with('default')
        self.users._default_manager.using.assert_called_once_with('default')
        self.events.using.return_value.filter.assert_called_once_with(type='synced')

    def test_rejects_non_ready_or_missing_branches(self):
        self.branch.ready = False
        with self.assertRaisesMessage(CommandError, 'Branch must be Ready'):
            call_command('inspect_change_control_branch', '7', stdout=StringIO())
        self.branch.get_unmerged_changes.assert_not_called()

        self.branch_model.objects.using.return_value.get.side_effect = self.branch_model.DoesNotExist
        with self.assertRaisesMessage(CommandError, 'Branch not found'):
            call_command('inspect_change_control_branch', '99', stdout=StringIO())

    def test_candidate_check_reports_observation_not_eligibility(self):
        self.users._default_manager.using.return_value.filter.return_value.exists.return_value = True
        for user_id, expected in ((10, 'observed'), (30, 'not observed')):
            with self.subTest(user_id=user_id):
                output = StringIO()
                call_command('inspect_change_control_branch', '7', '--candidate-user-id', str(user_id), stdout=output)
                self.assertIn(f'Candidate in recorded changes: {expected}; approval eligibility is NOT VERIFIED',
                              output.getvalue())
                decision = 'excluded' if user_id == 10 else 'unverified'
                self.assertIn(f'Authorship policy result: {decision}; approval eligibility is NOT VERIFIED',
                              output.getvalue())

    def test_rejects_unknown_candidate(self):
        self.users._default_manager.using.return_value.filter.return_value.exists.return_value = False
        with self.assertRaisesMessage(CommandError, 'Candidate user not found'):
            call_command('inspect_change_control_branch', '7', '--candidate-user-id', '99', stdout=StringIO())
        self.branch.get_unmerged_changes.assert_not_called()

    def test_rejects_unverified_branching_version(self):
        self.package.__version__ = '9.0.0'
        with self.assertRaisesMessage(CommandError, 'NetBox Branching 1.2.5 only'):
            call_command('inspect_change_control_branch', '7', stdout=StringIO())
        self.branch.get_unmerged_changes.assert_not_called()

    def test_requires_branching_to_be_enabled(self):
        with patch(
            'netbox_change_control.management.commands.inspect_change_control_branch.apps.is_installed',
            return_value=False,
        ):
            with self.assertRaisesMessage(CommandError, 'NetBox Branching must be installed and enabled'):
                call_command('inspect_change_control_branch', '7', stdout=StringIO())


class BranchInspectionDatabaseTests(TestCase):
    def test_counts_changes_using_only_read_queries(self):
        users = get_user_model().objects
        known = users.create(username='known', first_name='known')
        users.create(
            username='orphaned', first_name='old name',
            last_name='Synced from main (originally by someone)',
        )
        users.create(username='anonymous')
        changes = users.annotate(
            user_id=Case(
                When(username='known', then=Value(known.pk)),
                When(username='orphaned', then=Value(999999)),
                default=Value(None), output_field=IntegerField(),
            ),
            user_name=F('first_name'),
            message=F('last_name'),
        )
        events = Mock()
        events.using.return_value = users.annotate(
            type=Case(
                When(username='known', then=Value('provisioned')),
                default=Value('synced'),
            )
        )
        branch = SimpleNamespace(pk=7, status='ready', ready=True, get_unmerged_changes=lambda: changes, events=events)

        class FakeBranch:
            class DoesNotExist(Exception):
                pass

        FakeBranch.objects = Mock()
        FakeBranch.objects.using.return_value.get.return_value = branch
        FakeBranch._preaction_validators = {'merge': set()}
        package = ModuleType('netbox_branching')
        package.__version__ = '1.2.5'
        models = ModuleType('netbox_branching.models')
        models.Branch = FakeBranch
        choices = ModuleType('netbox_branching.choices')
        choices.BranchEventTypeChoices = SimpleNamespace(SYNCED='synced')
        output = StringIO()
        with (
            patch.dict(sys.modules, {
                'netbox_branching': package, 'netbox_branching.models': models, 'netbox_branching.choices': choices,
            }),
            patch('netbox_change_control.management.commands.inspect_change_control_branch.apps.is_installed',
                  return_value=True),
            CaptureQueriesContext(connection) as queries,
        ):
            call_command('inspect_change_control_branch', '7', '--candidate-user-id', str(known.pk), stdout=output)
        self.assertIn('Unmerged change records: 3', output.getvalue())
        self.assertIn('Records without a user ID: 1', output.getvalue())
        self.assertIn('Recorded user IDs with no current account: 1', output.getvalue())
        self.assertIn('Records matching the sync message prefix: 1', output.getvalue())
        self.assertIn('Recorded successful sync events: 2', output.getvalue())
        self.assertIn('Candidate in recorded changes: observed; approval eligibility is NOT VERIFIED', output.getvalue())
        self.assertIn('Authorship policy result: excluded; approval eligibility is NOT VERIFIED', output.getvalue())
        self.assertTrue(queries.captured_queries)
        self.assertTrue(all(query['sql'].lstrip().upper().startswith('SELECT') for query in queries))
