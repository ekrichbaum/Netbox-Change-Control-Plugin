from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import Q

from netbox_branching.choices import BranchStatusChoices
from netbox_branching.models import Branch

from .access import visible_users
from .models import ChangeRequest


PLAN_FIELDS = (
    'title', 'description', 'reason', 'change_type', 'impact', 'urgency',
    'security_relevant', 'risk_assessment', 'method_of_procedure', 'pre_change_testing', 'post_change_testing', 'test_plan',
    'rollback_plan', 'verification_plan', 'teams_involved',
    'notification_requirements', 'external_ticket_url', 'external_ticket_id',
    'requested_date', 'window_start', 'window_end',
)


class ChangeRequestForm(forms.ModelForm):
    revision_number = forms.IntegerField(required=False, widget=forms.HiddenInput)
    security_relevant = forms.TypedChoiceField(
        choices=(('', 'Not assessed'), ('True', 'Yes'), ('False', 'No')),
        coerce={'True': True, 'False': False}.__getitem__,
        empty_value=None,
        required=False,
        label='Security relevance',
        help_text='Explicitly assess whether this change is security-relevant.',
    )
    implementer = forms.ModelChoiceField(
        queryset=get_user_model()._default_manager.none(),
        required=False,
        help_text='Select a visible active user. Assignment does not grant permissions.',
    )
    branch = forms.ModelChoiceField(
        queryset=Branch.objects.none(),
        required=False,
        label='Associated branch',
        help_text=(
            'Select an available Ready branch you may view and change. '
            'Informational only: this association does not protect the branch from merging.'
        ),
    )

    class Meta:
        model = ChangeRequest
        fields = (*PLAN_FIELDS, 'implementer')
        widgets = {
            field: forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M')
            for field in ('requested_date', 'window_start', 'window_end')
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        branches = Branch.objects.using('default').restrict(user, 'view').restrict(user, 'change')
        current_id = self.instance.branch_link.branch_id if self.instance.branch_link_id else None
        if current_id and not branches.filter(pk=current_id).exists():
            self.fields.pop('branch')
        else:
            self.fields['branch'].queryset = branches.filter(
                (Q(status=BranchStatusChoices.READY) | Q(pk=current_id))
                & (Q(change_control_reference__isnull=True)
                   | Q(change_control_reference__change_request_id=self.instance.pk))
            )
            self.initial['branch'] = current_id
        users = visible_users(user)
        implementer_id = self.instance.implementer_id
        if implementer_id and not users.filter(pk=implementer_id).exists():
            self.fields.pop('implementer')
        else:
            self.fields['implementer'].queryset = users.filter(
                Q(is_active=True) | Q(pk=implementer_id)
            )
        if self.instance.pk:
            self.fields['revision_number'].required = True
            self.initial['revision_number'] = self.instance.revision_number

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get('window_start'), cleaned.get('window_end')
        if start and end and end < start:
            raise ValidationError('The maintenance window end must not precede its start.')
        return cleaned


class InventoryBrowseForm(forms.Form):
    object_type = forms.ChoiceField(label='Object type')
    search = forms.CharField(max_length=200, required=False, label='Search')
    page = forms.IntegerField(min_value=1, required=False, widget=forms.HiddenInput)

    def __init__(self, *args, inventory_models, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['object_type'].choices = [
            (label, f'{model._meta.verbose_name_plural} ({model._meta.app_config.verbose_name})')
            for label, model in inventory_models.items()
        ]


class InventorySelectionForm(forms.Form):
    object_id = forms.IntegerField(min_value=1)
    revision_number = forms.IntegerField(min_value=1)


class InventoryRevisionForm(forms.Form):
    revision_number = forms.IntegerField(min_value=1)
