from urllib.parse import urlencode

from django.core.paginator import EmptyPage, Paginator
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import TextField
from django.db.models.functions import Cast
from django.http import Http404, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from netbox_branching.choices import BranchStatusChoices
from netbox_branching.models import Branch
from netbox_branching.utilities import deactivate_branch

from .access import visible_users
from .forms import (
    ChangeRequestForm, InventoryBrowseForm, InventoryRevisionForm, InventorySelectionForm,
)
from .inventory import APPLICATIONS_PLUGIN, SEARCH_FIELDS, available_inventory_models, inventory_model
from .merge_guard import get_merge_guard_status
from .models import ChangeRequest
from .policy import emergency_approval_roles, normal_approval_order
from .services import (
    InvalidBranch, InvalidImplementer, InvalidInventory, StaleRevision, add_inventory_reference,
    create_draft_branch, remove_inventory_reference, save_draft,
)


def _require_permission(user, action):
    if not user.is_authenticated or not user.is_active or not user.has_perm(
        f'netbox_change_control.{action}_changerequest'
    ):
        raise PermissionDenied


def _visible_requests(user):
    return ChangeRequest.objects.using('default').restrict(user, 'view')


def _can_edit_request(user, pk):
    return (
        user.has_perm('netbox_change_control.change_changerequest')
        and ChangeRequest.objects.using('default').restrict(user, 'change').filter(pk=pk).exists()
    )


@never_cache
@require_http_methods(['GET'])
def merge_guard_status(request):
    if not request.user.is_authenticated or not request.user.is_active or not request.user.is_superuser:
        raise PermissionDenied
    status = get_merge_guard_status()
    return JsonResponse(status, status=200 if status['checks_passed'] else 503)


@require_http_methods(['GET'])
def change_request_list(request):
    _require_permission(request.user, 'view')
    return render(request, 'netbox_change_control/changerequest_list.html', {
        'changes': _visible_requests(request.user),
    })


@require_http_methods(['POST'])
def change_request_create_branch(request, pk):
    _require_permission(request.user, 'view')
    _require_permission(request.user, 'change')
    form = InventoryRevisionForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest('A valid draft revision is required.', content_type='text/plain')
    try:
        change = create_draft_branch(
            actor=request.user, pk=pk, expected_revision=form.cleaned_data['revision_number'],
        )
    except ValidationError as exc:
        return HttpResponseBadRequest('; '.join(exc.messages), content_type='text/plain')
    except ChangeRequest.DoesNotExist as exc:
        raise Http404 from exc
    return redirect(change.get_absolute_url())


@never_cache
@require_http_methods(['GET', 'POST'])
def inventory_browse(request, pk):
    _require_permission(request.user, 'view')
    change = get_object_or_404(_visible_requests(request.user), pk=pk)
    models = available_inventory_models()
    initial = {'object_type': next(iter(models))} if models else {}
    data = request.POST if request.method == 'POST' else request.GET or initial
    form = InventoryBrowseForm(data, inventory_models=models)
    if request.method == 'POST':
        _require_permission(request.user, 'change')
        if not _can_edit_request(request.user, pk):
            raise Http404
        selection = InventorySelectionForm(request.POST)
        if form.is_valid() and selection.is_valid():
            try:
                change = add_inventory_reference(
                    actor=request.user, pk=pk, object_type=form.cleaned_data['object_type'],
                    object_id=selection.cleaned_data['object_id'],
                    expected_revision=selection.cleaned_data['revision_number'],
                )
            except (InvalidInventory, StaleRevision) as exc:
                form.add_error(None, exc)
            except ChangeRequest.DoesNotExist as exc:
                raise Http404 from exc
            else:
                return redirect(change.get_absolute_url())
        else:
            form.add_error(None, 'Select a valid inventory object and draft revision.')
    objects = []
    searched = False
    previous_url = None
    next_url = None
    if form.is_valid():
        label = form.cleaned_data['object_type']
        model = models[label]
        search = form.cleaned_data['search'].strip()
        page_number = form.cleaned_data['page'] or 1
        with deactivate_branch():
            queryset = model.objects.using('default').restrict(request.user, 'view').order_by('pk')
            if search:
                field = SEARCH_FIELDS.get(label, 'name')
                queryset = queryset.annotate(
                    inventory_search=Cast(field, output_field=TextField())
                ).filter(inventory_search__icontains=search)
            paginator = Paginator(queryset, 50)
            try:
                page = paginator.page(page_number)
            except EmptyPage:
                form.add_error('page', 'That page does not exist.')
            else:
                searched = True
                objects = [(obj.pk, str(obj)) for obj in page]
                params = {'object_type': label, 'search': search}
                if page.has_previous():
                    previous_url = '?' + urlencode({**params, 'page': page.previous_page_number()})
                if page.has_next():
                    next_url = '?' + urlencode({**params, 'page': page.next_page_number()})
    return render(request, 'netbox_change_control/inventory_browse.html', {
        'change': change,
        'form': form,
        'objects': objects,
        'searched': searched,
        'previous_url': previous_url,
        'next_url': next_url,
        'can_edit': _can_edit_request(request.user, pk),
        'applications_available': any(
            label.startswith(APPLICATIONS_PLUGIN + '.') for label in models
        ),
    })


@require_http_methods(['POST'])
def inventory_remove(request, pk, reference_id):
    _require_permission(request.user, 'view')
    _require_permission(request.user, 'change')
    form = InventoryRevisionForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest('A valid draft revision is required.', content_type='text/plain')
    try:
        change = remove_inventory_reference(
            actor=request.user, pk=pk, reference_id=reference_id,
            expected_revision=form.cleaned_data['revision_number'],
        )
    except (InvalidInventory, StaleRevision) as exc:
        return HttpResponseBadRequest('; '.join(exc.messages), content_type='text/plain')
    except ChangeRequest.DoesNotExist as exc:
        raise Http404 from exc
    return redirect(change.get_absolute_url())


@never_cache
@require_http_methods(['GET'])
def change_request_detail(request, pk):
    _require_permission(request.user, 'view')
    change = get_object_or_404(_visible_requests(request.user), pk=pk)
    revisions = list(change.revisions.using('default').all())
    branch_ids = {
        revision.plan['branch']['id'] for revision in revisions
        if revision.plan.get('branch')
    }
    if change.branch_link_id:
        branch_ids.add(change.branch_link.branch_id)
    implementer_ids = {
        revision.plan['implementer']['id'] for revision in revisions
        if revision.plan.get('implementer')
    }
    if change.implementer_id:
        implementer_ids.add(change.implementer_id)
    visible_implementer_ids = set(
        visible_users(request.user).filter(pk__in=implementer_ids).values_list('pk', flat=True)
    )
    visible = {
        branch.pk: branch for branch in
        Branch.objects.using('default').restrict(request.user, 'view').filter(pk__in=branch_ids)
    }
    inventory = list(change.inventory_references.using('default').filter(active=True).order_by('pk'))
    inventory_ids = {}
    for reference in inventory:
        inventory_ids.setdefault(reference.object_type, set()).add(reference.object_id)
    visible_inventory = set()
    with deactivate_branch():
        for label, object_ids in inventory_ids.items():
            model = inventory_model(label)
            if model is not None:
                visible_ids = model.objects.using('default').restrict(request.user, 'view').filter(
                    pk__in=object_ids,
                ).values_list('pk', flat=True)
                visible_inventory.update((label, object_id) for object_id in visible_ids)
    inventory_display = [
        (reference, (reference.object_type, reference.object_id) in visible_inventory)
        for reference in inventory
    ]
    visible_reference_ids = {reference.pk for reference, permitted in inventory_display if permitted}
    history = []
    for revision in revisions:
        plan = dict(revision.plan)
        branch = plan.get('branch')
        if branch:
            plan['branch'] = (
                f'{branch["name"]} (ID {branch["id"]})'
                if branch['id'] in visible else 'Restricted branch'
            )
        implementer = plan.get('implementer')
        if implementer:
            plan['implementer'] = (
                f'{implementer["name"]} (ID {implementer["id"]})'
                if implementer['id'] in visible_implementer_ids else 'Restricted user'
            )
        if 'inventory_objects' in plan:
            plan['inventory_objects'] = ', '.join(
                f'{item["name"]} ({item["type"]}, ID {item["id"]})'
                if item['reference_id'] in visible_reference_ids else 'Restricted or unavailable object'
                for item in plan['inventory_objects']
            )
        history.append((revision, plan))
    preview_roles = None
    if change.security_relevant is not None:
        if change.change_type == ChangeRequest.ChangeType.NORMAL:
            preview_roles = normal_approval_order(
                change.priority, security_relevant=change.security_relevant,
            )
        elif change.change_type == ChangeRequest.ChangeType.EMERGENCY:
            preview_roles = sorted(emergency_approval_roles(
                change.priority, security_relevant=change.security_relevant,
            ))
    missing_plan_items = [
        label for value, label in (
            (change.test_plan, 'Test plan'),
            (change.rollback_plan, 'Rollback plan'),
        ) if not value.strip()
    ]
    if change.security_relevant is None:
        missing_plan_items.append('Security relevance assessment')
    visible_branch = visible.get(change.branch_link.branch_id) if change.branch_link_id else None
    can_create_branch = (
        _can_edit_request(request.user, pk)
        and all(request.user.has_perm(f'netbox_branching.{action}_branch') for action in ('add', 'view', 'change'))
        and (not change.branch_link_id or (visible_branch and visible_branch.status == BranchStatusChoices.FAILED))
    )
    return render(request, 'netbox_change_control/changerequest_detail.html', {
        'change': change,
        'history': history,
        'inventory': inventory_display,
        'preview_roles': preview_roles,
        'missing_plan_items': missing_plan_items,
        'visible_implementer': change.implementer_id in visible_implementer_ids,
        'visible_branch': visible_branch,
        'can_create_branch': can_create_branch,
        'can_edit': _can_edit_request(request.user, pk),
    })


@require_http_methods(['GET', 'POST'])
def change_request_edit(request, pk=None):
    action = 'add' if pk is None else 'change'
    _require_permission(request.user, action)
    change = None
    if pk is not None:
        _require_permission(request.user, 'view')
        change = get_object_or_404(
            _visible_requests(request.user).restrict(request.user, 'change'), pk=pk
        )
    form = ChangeRequestForm(request.POST or None, instance=change, user=request.user)
    if request.method == 'POST' and form.is_valid():
        try:
            change = save_draft(
                actor=request.user,
                data=form.cleaned_data,
                pk=pk,
                expected_revision=form.cleaned_data.get('revision_number'),
            )
        except StaleRevision as exc:
            form.add_error(None, exc)
        except InvalidBranch as exc:
            form.add_error('branch' if 'branch' in form.fields else None, exc)
        except InvalidImplementer as exc:
            form.add_error('implementer' if 'implementer' in form.fields else None, exc)
        except ChangeRequest.DoesNotExist as exc:
            raise Http404 from exc
        else:
            return redirect(change.get_absolute_url())
    return render(request, 'netbox_change_control/changerequest_form.html', {
        'form': form,
        'change': change,
        'branch_restricted': bool(change and change.branch_link_id and 'branch' not in form.fields),
        'implementer_restricted': bool(change and change.implementer_id and 'implementer' not in form.fields),
    })
