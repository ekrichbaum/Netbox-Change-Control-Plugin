from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from netbox.api.viewsets.mixins import discard_events_on_rollback
from netbox_branching.choices import BranchStatusChoices
from netbox_branching.models import Branch
from netbox_branching.utilities import deactivate_branch

from .access import visible_users
from .forms import PLAN_FIELDS
from .inventory import inventory_model
from .models import AuditEvent, BranchReference, ChangeRequest, ChangeRevision, InventoryReference
from .policy import calculate_priority


class StaleRevision(ValidationError):
    pass


class InvalidBranch(ValidationError):
    pass


class InvalidImplementer(ValidationError):
    pass


class InvalidInventory(ValidationError):
    pass


def _plan(change):
    reference = change.branch_link if change.branch_link_id else None
    return {
        **{field: getattr(change, field) for field in PLAN_FIELDS},
        'priority': change.priority,
        'implementer': (
            {'id': change.implementer_id, 'name': change.implementer_snapshot}
            if change.implementer_id else None
        ),
        'branch': (
            {'id': reference.branch_id, 'name': reference.name_snapshot} if reference else None
        ),
        'inventory_objects': [
            {
                'reference_id': item.pk, 'type': item.object_type,
                'id': item.object_id, 'name': item.name_snapshot,
            }
            for item in change.inventory_references.using('default').filter(active=True).order_by('pk')
        ],
    }


def _record_revision(change, actor, previous, current):
    revision = ChangeRevision.objects.using('default').create(
        change_request=change,
        number=change.revision_number,
        actor=actor,
        actor_snapshot=actor.get_username(),
        plan=current,
    )
    AuditEvent.objects.using('default').create(
        change_request=change,
        revision=revision,
        actor=actor,
        actor_snapshot=actor.get_username(),
        event_type='created' if previous is None else 'revised',
        details={'changed_fields': [
            field for field in current if previous is None or previous[field] != current[field]
        ]},
    )


def save_draft(*, actor, data, pk=None, expected_revision=None):
    """Create or revise a draft and its audit evidence in one main-DB transaction."""
    action = 'add' if pk is None else 'change'
    if not actor.is_authenticated or not actor.is_active or not actor.has_perm(
        f'netbox_change_control.{action}_changerequest'
    ):
        raise PermissionDenied
    with transaction.atomic(using='default'):
        if pk is None:
            change = ChangeRequest(requester=actor, requester_snapshot=actor.get_username())
            previous = None
        else:
            change = (
                ChangeRequest.objects.using('default')
                .restrict(actor, 'change')
                .select_for_update()
                .get(pk=pk)
            )
            if expected_revision != change.revision_number:
                raise StaleRevision('This draft changed since you opened it. Reload and try again.')
            previous = _plan(change)

        selected_user = data.get('implementer')
        if selected_user is not None and (
            not isinstance(selected_user, get_user_model()) or selected_user.pk is None
        ):
            raise InvalidImplementer('Select a valid implementer.')
        current_user_id = change.implementer_id
        selected_user_id = (
            selected_user.pk if selected_user is not None
            else current_user_id if 'implementer' not in data else None
        )
        if selected_user_id != current_user_id:
            user_ids = [value for value in (current_user_id, selected_user_id) if value is not None]
            permitted_users = {
                user.pk: user for user in
                visible_users(actor).filter(pk__in=user_ids).order_by('pk').select_for_update()
            }
            if any(user_id not in permitted_users for user_id in user_ids):
                raise InvalidImplementer('You must be able to view the selected and current implementers.')
            if selected_user_id is not None:
                selected_user = permitted_users[selected_user_id]
                if not selected_user.is_active:
                    raise InvalidImplementer('The selected implementer must be active.')
            change.implementer = selected_user
            change.implementer_snapshot = selected_user.get_username() if selected_user else ''

        reference = change.branch_link if change.branch_link_id else None
        selected = data['branch'] if 'branch' in data else (reference.branch if reference else None)
        if selected is not None and (not isinstance(selected, Branch) or selected.pk is None):
            raise InvalidBranch('Select a valid branch.')
        current_branch_id = reference.branch_id if reference else None
        selected_id = selected.pk if selected else None
        branch_changed = selected_id != current_branch_id
        if branch_changed:
            branch_ids = [value for value in (current_branch_id, selected_id) if value is not None]
            permitted = {
                branch.pk: branch for branch in
                Branch.objects.using('default').restrict(actor, 'view').restrict(actor, 'change')
                .filter(pk__in=branch_ids).order_by('pk').select_for_update()
            }
            if any(branch_id not in permitted for branch_id in branch_ids):
                raise InvalidBranch('You must be able to view and change the selected and current branches.')
            if current_branch_id and permitted[current_branch_id].status in (
                BranchStatusChoices.NEW, BranchStatusChoices.PROVISIONING,
            ):
                raise InvalidBranch('A branch being provisioned cannot be removed or replaced.')
            if selected_id is not None:
                selected = permitted[selected_id]
                if not selected.ready:
                    raise InvalidBranch('The selected branch must be Ready.')
                reference = BranchReference.objects.using('default').filter(branch_id=selected_id).first()
                if reference is not None and reference.change_request_id != change.pk:
                    raise InvalidBranch('This branch is already associated with another draft.')
            else:
                reference = None

        for field in PLAN_FIELDS:
            setattr(change, field, data[field])
        change.priority = calculate_priority(change.impact, change.urgency).value
        if pk is None:
            change.full_clean(exclude=('ticket_number',))
            change.save(using='default')
        if branch_changed and selected_id is not None and reference is None:
            reference = BranchReference.objects.using('default').create(
                change_request=change, branch=selected, name_snapshot=selected.name,
            )
        change.branch_link = reference
        change.full_clean(exclude=('ticket_number',))
        current = _plan(change)
        if previous == current:
            return change
        if previous is not None:
            change.revision_number += 1
        change.save(using='default')
        if pk is None:
            change.ticket_number = f'CHG-{change.created_at.year}-{change.pk:04d}'
            change.save(using='default', update_fields=('ticket_number',))
        if not ChangeRequest.objects.using('default').restrict(actor, action).filter(pk=change.pk).exists():
            raise PermissionDenied

        _record_revision(change, actor, previous, current)
        return change


def _lock_inventory_change(actor, pk, expected_revision):
    if not actor.is_authenticated or not actor.is_active or not actor.has_perm(
        'netbox_change_control.change_changerequest'
    ) or not actor.has_perm('netbox_change_control.view_changerequest'):
        raise PermissionDenied
    change = (
        ChangeRequest.objects.using('default').restrict(actor, 'view').restrict(actor, 'change')
        .select_for_update(of=('self',)).get(pk=pk)
    )
    if expected_revision != change.revision_number:
        raise StaleRevision('This draft changed since you opened it. Reload and try again.')
    return change


def _visible_inventory_object(actor, label, object_id):
    model = inventory_model(label)
    if model is None or type(object_id) is not int or object_id < 1:
        raise InvalidInventory('The selected inventory object is unavailable.')
    with deactivate_branch():
        obj = (
            model.objects.using('default').restrict(actor, 'view').order_by().select_for_update(of=('self',))
            .filter(pk=object_id).first()
        )
        if obj is None:
            raise InvalidInventory('The selected inventory object is unavailable or not visible.')
        return str(obj)


def _record_changed_revision(change, actor, previous):
    change.revision_number += 1
    change.save(using='default')
    if not ChangeRequest.objects.using('default').restrict(actor, 'change').filter(pk=change.pk).exists():
        raise PermissionDenied
    _record_revision(change, actor, previous, _plan(change))


def create_draft_branch(*, actor, pk, expected_revision):
    if not all(actor.has_perm(f'netbox_branching.{action}_branch') for action in ('add', 'view', 'change')):
        raise PermissionDenied
    with (
        deactivate_branch(),
        transaction.atomic(using='default'),
        discard_events_on_rollback(create_draft_branch, using='default'),
    ):
        change = _lock_inventory_change(actor, pk, expected_revision)
        if change.branch_link_id:
            branch_id = change.branch_link.branch_id
            branch = (
                Branch.objects.using('default').restrict(actor, 'view').restrict(actor, 'change')
                .select_for_update(of=('self',)).filter(pk=branch_id).first()
            )
            if branch is None:
                raise InvalidBranch('You must be able to view and change the current branch.')
            if branch.status != BranchStatusChoices.FAILED:
                raise InvalidBranch('A branch is already associated with this draft.')
        previous = _plan(change)
        branch = Branch(name=f'{change.ticket_number}-r{change.revision_number + 1}', owner=actor)
        branch.full_clean()
        branch.save(using='default')
        for action in ('add', 'view', 'change'):
            if not Branch.objects.using('default').restrict(actor, action).filter(pk=branch.pk).exists():
                raise PermissionDenied
        reference = BranchReference.objects.using('default').create(
            change_request=change, branch=branch, name_snapshot=branch.name,
        )
        change.branch_link = reference
        _record_changed_revision(change, actor, previous)
        return change


def add_inventory_reference(*, actor, pk, object_type, object_id, expected_revision):
    with transaction.atomic(using='default'):
        change = _lock_inventory_change(actor, pk, expected_revision)
        name = _visible_inventory_object(actor, object_type, object_id)
        if change.inventory_references.using('default').filter(
            object_type=object_type, object_id=object_id, active=True,
        ).exists():
            return change
        previous = _plan(change)
        InventoryReference.objects.using('default').create(
            change_request=change, object_type=object_type,
            object_id=object_id, name_snapshot=name,
        )
        _record_changed_revision(change, actor, previous)
        return change


def remove_inventory_reference(*, actor, pk, reference_id, expected_revision):
    with transaction.atomic(using='default'):
        change = _lock_inventory_change(actor, pk, expected_revision)
        reference = change.inventory_references.using('default').filter(
            pk=reference_id, active=True,
        ).first()
        if reference is None:
            raise InvalidInventory('The inventory reference is unavailable.')
        _visible_inventory_object(actor, reference.object_type, reference.object_id)
        previous = _plan(change)
        reference.active = False
        reference.save(using='default', update_fields=('active',))
        _record_changed_revision(change, actor, previous)
        return change
