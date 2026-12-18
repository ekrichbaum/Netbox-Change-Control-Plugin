import importlib.util
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path


spec = importlib.util.spec_from_file_location(
    'change_control_workflow',
    Path(__file__).resolve().parents[1] / 'netbox_change_control' / 'workflow.py',
)
workflow = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = workflow
spec.loader.exec_module(workflow)


def plan(**overrides):
    values = {
        'title': 'Firewall upgrade',
        'description': 'Upgrade firmware',
        'reason': 'Security update',
        'urgency': 'Normal',
        'impact': 'Brief interruption',
        'rollback_plan': 'Restore previous firmware',
        'notification_requirements': 'Notify operations',
        'implementation_at': datetime(2027, 1, 1, tzinfo=timezone.utc),
        'device_ids': (10, 11),
        'first_approver_id': 2,
        'second_approver_id': 3,
    }
    values.update(overrides)
    return workflow.ChangePlan(**values)


class ApprovalWorkflowTests(unittest.TestCase):
    def test_sequential_approvals(self):
        request = workflow.ChangeRequest(requester_id=1, plan=plan())
        with self.assertRaises(ValueError):
            request.approve(3)
        with self.assertRaises(ValueError):
            request.approve(1)
        request = request.approve(2)
        self.assertEqual(request.status, 'pending_second_approval')
        request = request.approve(3)
        self.assertEqual(request.status, 'approved')
        self.assertEqual((request.first_approval.user_id, request.second_approval.user_id), (2, 3))
        with self.assertRaises(ValueError):
            request.approve(3)

    def test_changes_invalidate_approvals_but_noop_does_not(self):
        request = workflow.ChangeRequest(requester_id=1, plan=plan()).approve(2).approve(3)
        self.assertIs(request.revise(plan()), request)
        revised = request.revise(plan(impact='Longer interruption'))
        self.assertEqual(revised.revision, 2)
        self.assertEqual(revised.status, 'pending_first_approval')
        self.assertIsNone(revised.first_approval)
        self.assertIsNone(revised.second_approval)
        self.assertEqual(request.status, 'approved')

    def test_requester_cannot_be_an_approver_including_after_revision(self):
        with self.assertRaises(ValueError):
            workflow.ChangeRequest(requester_id=1, plan=plan(first_approver_id=1))
        request = workflow.ChangeRequest(requester_id=1, plan=plan())
        with self.assertRaises(ValueError):
            request.revise(plan(second_approver_id=1))

    def test_plan_requires_inventory_and_timezone(self):
        with self.assertRaises(ValueError):
            plan(device_ids=())
        with self.assertRaises(ValueError):
            plan(implementation_at=datetime(2027, 1, 1))
        with self.assertRaises(ValueError):
            plan(rollback_plan=' ')


if __name__ == '__main__':
    unittest.main()
