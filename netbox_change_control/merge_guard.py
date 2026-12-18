from django.core.exceptions import PermissionDenied
from django.db import DEFAULT_DB_ALIAS

from .models import BranchMergeBlock


BLOCKED_MESSAGE = 'This branch is blocked from merging by Change Control.'


def is_branch_merge_blocked(branch):
    return BranchMergeBlock.objects.using(DEFAULT_DB_ALIAS).filter(branch_id=branch.pk).exists()


def validate_branch_merge(branch):
    from netbox_branching.utilities import BranchActionIndicator

    blocked = is_branch_merge_blocked(branch)
    return BranchActionIndicator(permitted=not blocked, message=BLOCKED_MESSAGE if blocked else '')


def prevent_blocked_merge(sender, branch, **kwargs):
    if is_branch_merge_blocked(branch):
        raise PermissionDenied(BLOCKED_MESSAGE)


def register_merge_guard():
    from netbox_branching.models import Branch
    from netbox_branching.signals import pre_merge

    Branch.register_preaction_check(validate_branch_merge, 'merge')
    pre_merge.connect(
        prevent_blocked_merge,
        sender=Branch,
        dispatch_uid='netbox_change_control.prevent_blocked_merge',
    )
