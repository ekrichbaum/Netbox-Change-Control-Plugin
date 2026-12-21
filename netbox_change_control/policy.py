"""Version 1 priority and role-based approval policy.

These rules do not authorize approvals or perform workflow transitions.
"""

from collections.abc import Collection
from enum import StrEnum


class Impact(StrEnum):
    LOW = 'low'
    MEDIUM = 'medium'
    HIGH = 'high'


class Urgency(StrEnum):
    LOW = 'low'
    MEDIUM = 'medium'
    HIGH = 'high'
    CRITICAL = 'critical'


class Priority(StrEnum):
    P1 = 'P1'
    P2 = 'P2'
    P3 = 'P3'
    P4 = 'P4'


class ApprovalRole(StrEnum):
    PEER = 'PEER'
    CAB = 'CAB'
    SECURITY = 'SECURITY'
    MANAGEMENT = 'MANAGEMENT'


class AuthorshipDecision(StrEnum):
    EXCLUDED = 'excluded'
    UNVERIFIED = 'unverified'


_PRIORITIES = {
    Impact.HIGH: (Priority.P2, Priority.P2, Priority.P1, Priority.P1),
    Impact.MEDIUM: (Priority.P3, Priority.P2, Priority.P2, Priority.P1),
    Impact.LOW: (Priority.P4, Priority.P3, Priority.P3, Priority.P2),
}
_URGENCY_INDEX = {
    Urgency.LOW: 0,
    Urgency.MEDIUM: 1,
    Urgency.HIGH: 2,
    Urgency.CRITICAL: 3,
}
_NORMAL_ROLES = {
    Priority.P4: frozenset({ApprovalRole.PEER}),
    Priority.P3: frozenset({ApprovalRole.PEER}),
    Priority.P2: frozenset({ApprovalRole.PEER, ApprovalRole.CAB}),
    Priority.P1: frozenset(ApprovalRole),
}
_NORMAL_ORDER = (
    ApprovalRole.PEER,
    ApprovalRole.SECURITY,
    ApprovalRole.CAB,
    ApprovalRole.MANAGEMENT,
)
_EMERGENCY_ROLES = {
    Priority.P4: frozenset({ApprovalRole.MANAGEMENT, ApprovalRole.PEER}),
    Priority.P3: frozenset({ApprovalRole.MANAGEMENT, ApprovalRole.PEER}),
    Priority.P2: frozenset({ApprovalRole.MANAGEMENT, ApprovalRole.CAB}),
    Priority.P1: frozenset({ApprovalRole.MANAGEMENT, ApprovalRole.CAB}),
}


def calculate_priority(impact: Impact, urgency: Urgency) -> Priority:
    """Derive priority without inferring change type or risk."""
    return _PRIORITIES[Impact(impact)][_URGENCY_INDEX[Urgency(urgency)]]


def assess_authorship(
    candidate_id: int,
    recorded_author_ids: Collection[int | None],
) -> AuthorshipDecision:
    """Exclude recorded authors without claiming complete history or approval authority."""
    if type(candidate_id) is not int or candidate_id < 1:
        raise ValueError('candidate ID must be a positive integer')
    if any(
        user_id is not None and (type(user_id) is not int or user_id < 1)
        for user_id in recorded_author_ids
    ):
        raise ValueError('recorded user IDs must be positive integers or None')
    if candidate_id in recorded_author_ids:
        return AuthorshipDecision.EXCLUDED
    return AuthorshipDecision.UNVERIFIED


def normal_approval_roles(
    priority: Priority, *, security_relevant: bool
) -> frozenset[ApprovalRole]:
    """Return normal-change roles after an explicit security assessment."""
    if not isinstance(security_relevant, bool):
        raise ValueError('security relevance must be explicitly assessed')
    roles = _NORMAL_ROLES[Priority(priority)]
    if security_relevant:
        roles = roles | {ApprovalRole.SECURITY}
    return roles


def normal_approval_order(
    priority: Priority, *, security_relevant: bool
) -> tuple[ApprovalRole, ...]:
    """Return required normal-change roles in their review order."""
    roles = normal_approval_roles(priority, security_relevant=security_relevant)
    return tuple(role for role in _NORMAL_ORDER if role in roles)


def emergency_approval_roles(
    priority: Priority, *, security_relevant: bool
) -> frozenset[ApprovalRole]:
    """Return roles required concurrently for an emergency change."""
    if not isinstance(security_relevant, bool):
        raise ValueError('security relevance must be explicitly assessed')
    roles = _EMERGENCY_ROLES[Priority(priority)]
    if security_relevant:
        roles = roles | {ApprovalRole.SECURITY}
    return roles
