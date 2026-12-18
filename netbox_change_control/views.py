from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from netbox_branching.models import Branch

from .forms import ChangeRequestForm
from .merge_guard import get_merge_guard_status
from .models import ChangeRequest
from .services import InvalidBranch, StaleRevision, save_draft


def _require_permission(user, action):
    if not user.is_authenticated or not user.is_active or not user.has_perm(
        f'netbox_change_control.{action}_changerequest'
    ):
        raise PermissionDenied


def _visible_requests(user):
    return ChangeRequest.objects.using('default').restrict(user, 'view')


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
    visible = {
        branch.pk: branch for branch in
        Branch.objects.using('default').restrict(request.user, 'view').filter(pk__in=branch_ids)
    }
    history = []
    for revision in revisions:
        plan = dict(revision.plan)
        branch = plan.get('branch')
        if branch:
            plan['branch'] = (
                f'{branch["name"]} (ID {branch["id"]})'
                if branch['id'] in visible else 'Restricted branch'
            )
        history.append((revision, plan))
    return render(request, 'netbox_change_control/changerequest_detail.html', {
        'change': change,
        'history': history,
        'visible_branch': visible.get(change.branch_link.branch_id) if change.branch_link_id else None,
        'can_edit': (
            request.user.has_perm('netbox_change_control.change_changerequest')
            and ChangeRequest.objects.using('default').restrict(request.user, 'change').filter(pk=pk).exists()
        ),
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
        except ChangeRequest.DoesNotExist as exc:
            raise Http404 from exc
        else:
            return redirect(change.get_absolute_url())
    return render(request, 'netbox_change_control/changerequest_form.html', {
        'form': form,
        'change': change,
        'branch_restricted': bool(change and change.branch_link_id and 'branch' not in form.fields),
    })
