from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q

from netbox_branching.choices import BranchStatusChoices
from netbox_branching.models import Branch

from .models import ChangeRequest


PLAN_FIELDS = (
    'title', 'description', 'reason', 'change_type', 'impact', 'urgency',
    'risk_assessment', 'method_of_procedure', 'pre_change_testing', 'post_change_testing', 'test_plan',
    'rollback_plan', 'verification_plan', 'teams_involved',
    'notification_requirements', 'external_ticket_url', 'external_ticket_id',
    'requested_date', 'window_start', 'window_end',
)


class ChangeRequestForm(forms.ModelForm):
    revision_number = forms.IntegerField(required=False, widget=forms.HiddenInput)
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
        fields = PLAN_FIELDS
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
        if self.instance.pk:
            self.fields['revision_number'].required = True
            self.initial['revision_number'] = self.instance.revision_number

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get('window_start'), cleaned.get('window_end')
        if start and end and end < start:
            raise ValidationError('The maintenance window end must not precede its start.')
        return cleaned
