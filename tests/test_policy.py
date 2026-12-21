import importlib.util
import sys
import unittest
from pathlib import Path


spec = importlib.util.spec_from_file_location(
    'change_control_policy',
    Path(__file__).resolve().parents[1] / 'netbox_change_control' / 'policy.py',
)
policy = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = policy
spec.loader.exec_module(policy)


class PriorityPolicyTests(unittest.TestCase):
    def test_complete_priority_matrix(self):
        rows = {
            policy.Impact.HIGH: ('P2', 'P2', 'P1', 'P1'),
            policy.Impact.MEDIUM: ('P3', 'P2', 'P2', 'P1'),
            policy.Impact.LOW: ('P4', 'P3', 'P3', 'P2'),
        }
        for impact, expected in rows.items():
            for urgency, priority in zip(policy.Urgency, expected):
                with self.subTest(impact=impact, urgency=urgency):
                    self.assertEqual(policy.calculate_priority(impact, urgency), priority)

    def test_invalid_inputs_are_rejected(self):
        with self.assertRaises(ValueError):
            policy.calculate_priority('unknown', policy.Urgency.LOW)
        with self.assertRaises(ValueError):
            policy.calculate_priority(policy.Impact.LOW, 'unknown')

    def test_normal_approval_roles_and_security_assessment(self):
        expected = {
            policy.Priority.P4: {'PEER'},
            policy.Priority.P3: {'PEER'},
            policy.Priority.P2: {'PEER', 'CAB'},
            policy.Priority.P1: {'PEER', 'CAB', 'SECURITY', 'MANAGEMENT'},
        }
        for priority, roles in expected.items():
            with self.subTest(priority=priority):
                self.assertEqual(
                    policy.normal_approval_roles(priority, security_relevant=False), roles
                )
                self.assertEqual(
                    policy.normal_approval_roles(priority, security_relevant=True),
                    roles | {'SECURITY'},
                )
        with self.assertRaises(ValueError):
            policy.normal_approval_roles(policy.Priority.P4, security_relevant=None)
        with self.assertRaises(ValueError):
            policy.normal_approval_roles('P5', security_relevant=False)

    def test_normal_approval_order_skips_unrequired_roles(self):
        self.assertEqual(
            policy.normal_approval_order(policy.Priority.P2, security_relevant=True),
            ('PEER', 'SECURITY', 'CAB'),
        )
        self.assertEqual(
            policy.normal_approval_order(policy.Priority.P1, security_relevant=False),
            ('PEER', 'SECURITY', 'CAB', 'MANAGEMENT'),
        )

    def test_emergency_approval_roles_and_security_assessment(self):
        expected = {
            policy.Priority.P4: {'MANAGEMENT', 'PEER'},
            policy.Priority.P3: {'MANAGEMENT', 'PEER'},
            policy.Priority.P2: {'MANAGEMENT', 'CAB'},
            policy.Priority.P1: {'MANAGEMENT', 'CAB'},
        }
        for priority, roles in expected.items():
            with self.subTest(priority=priority):
                self.assertEqual(
                    policy.emergency_approval_roles(priority, security_relevant=False),
                    roles,
                )
                self.assertEqual(
                    policy.emergency_approval_roles(priority, security_relevant=True),
                    roles | {'SECURITY'},
                )
        with self.assertRaises(ValueError):
            policy.emergency_approval_roles(policy.Priority.P1, security_relevant=None)


class AuthorshipPolicyTests(unittest.TestCase):
    def test_recorded_users_are_excluded_even_with_missing_identity(self):
        self.assertEqual(
            policy.assess_authorship(7, {7, 9, None}),
            policy.AuthorshipDecision.EXCLUDED,
        )

    def test_unobserved_users_are_never_cleared(self):
        for authors in ({7}, {7, None}, set()):
            with self.subTest(authors=authors):
                self.assertEqual(
                    policy.assess_authorship(9, authors),
                    policy.AuthorshipDecision.UNVERIFIED,
                )

    def test_caller_cannot_assert_history_is_verified(self):
        with self.assertRaises(TypeError):
            policy.assess_authorship(9, {7}, history_verified=True)

    def test_invalid_evidence_is_rejected(self):
        for candidate, authors in ((0, {7}), (True, {7}), (9, {0}), (9, {True})):
            with self.subTest(candidate=candidate, authors=authors):
                with self.assertRaises(ValueError):
                    policy.assess_authorship(candidate, authors)
