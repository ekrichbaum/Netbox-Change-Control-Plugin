import os
import socket

from django.apps import apps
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


def get_merge_guard_status():
    status = {
        'host': socket.gethostname(),
        'pid': os.getpid(),
        'parent_pid': os.getppid(),
        'branching_installed': apps.is_installed('netbox_branching'),
        'branching_version': None,
        'supported_branching_version': False,
        'merge_validator_registered': False,
        'pre_merge_receiver_registered': False,
        'guard_table_readable': False,
    }
    if status['branching_installed']:
        from netbox_branching import __version__
        from netbox_branching.models import Branch
        from netbox_branching.signals import pre_merge

        sync_receivers, async_receivers = pre_merge._live_receivers(Branch)
        status.update({
            'branching_version': __version__,
            'supported_branching_version': __version__ == '1.2.5',
            'merge_validator_registered': validate_branch_merge in Branch._preaction_validators['merge'],
            'pre_merge_receiver_registered': prevent_blocked_merge in (*sync_receivers, *async_receivers),
        })
    BranchMergeBlock.objects.using(DEFAULT_DB_ALIAS).exists()
    status['guard_table_readable'] = True
    status['checks_passed'] = all((
        status['branching_installed'],
        status['supported_branching_version'],
        status['merge_validator_registered'],
        status['pre_merge_receiver_registered'],
        status['guard_table_readable'],
    ))
    return status
