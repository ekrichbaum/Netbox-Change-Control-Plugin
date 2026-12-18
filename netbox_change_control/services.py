from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from .forms import PLAN_FIELDS
from .models import AuditEvent, ChangeRequest, ChangeRevision
from .policy import calculate_priority


class StaleRevision(ValidationError):
    pass


def _plan(change):
    return {
        **{field: getattr(change, field) for field in PLAN_FIELDS},
        'priority': change.priority,
    }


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

        for field in PLAN_FIELDS:
            setattr(change, field, data[field])
        change.priority = calculate_priority(change.impact, change.urgency).value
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
        return change
