"""Approval rules independent of the eventual NetBox persistence and views."""

from dataclasses import dataclass, replace
from datetime import datetime, timezone


@dataclass(frozen=True)
class ChangePlan:
    title: str
    description: str
    reason: str
    urgency: str
    impact: str
    rollback_plan: str
    notification_requirements: str
    implementation_at: datetime
    device_ids: tuple[int, ...]
    first_approver_id: int
    second_approver_id: int

    def __post_init__(self):
        for field in (
            'title', 'description', 'reason', 'urgency', 'impact',
            'rollback_plan', 'notification_requirements',
        ):
            if not getattr(self, field).strip():
                raise ValueError(f'{field} is required')
        if self.implementation_at.utcoffset() is None:
            raise ValueError('implementation_at must include a timezone')
        if not self.device_ids or any(device_id <= 0 for device_id in self.device_ids):
            raise ValueError('at least one valid device ID is required')
        if self.first_approver_id <= 0 or self.second_approver_id <= 0:
            raise ValueError('both approvers are required')


@dataclass(frozen=True)
class Approval:
    user_id: int
    approved_at: datetime


@dataclass(frozen=True)
class ChangeRequest:
    requester_id: int
    plan: ChangePlan
    revision: int = 1
    first_approval: Approval | None = None
    second_approval: Approval | None = None

    def __post_init__(self):
        if self.requester_id <= 0:
            raise ValueError('requester is required')
        if self.requester_id in (self.plan.first_approver_id, self.plan.second_approver_id):
            raise ValueError('the requester cannot be an approver')

    @property
    def status(self):
        if self.first_approval is None:
            return 'pending_first_approval'
        if self.second_approval is None:
            return 'pending_second_approval'
        return 'approved'

    def approve(self, user_id: int):
        if self.status == 'approved':
            raise ValueError('this revision is already approved')
        expected = (
            self.plan.first_approver_id
            if self.first_approval is None
            else self.plan.second_approver_id
        )
        if user_id != expected or user_id == self.requester_id:
            raise ValueError('user is not the approver for this level')
        approval = Approval(user_id=user_id, approved_at=datetime.now(timezone.utc))
        if self.first_approval is None:
            return replace(self, first_approval=approval)
        return replace(self, second_approval=approval)

    def revise(self, plan: ChangePlan):
        if plan == self.plan:
            return self
        return replace(
            self, plan=plan, revision=self.revision + 1,
            first_approval=None, second_approval=None,
        )
