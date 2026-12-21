from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.db.models import Q
from django.urls import reverse

from utilities.querysets import RestrictedQuerySet

from .policy import Impact, Priority, Urgency


class ChangeRequest(models.Model):
    class ChangeType(models.TextChoices):
        STANDARD = 'standard', 'Standard'
        NORMAL = 'normal', 'Normal'
        EMERGENCY = 'emergency', 'Emergency'

    ticket_number = models.CharField(max_length=32, unique=True, null=True, editable=False)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    reason = models.TextField(blank=True)
    change_type = models.CharField(max_length=16, choices=ChangeType, default=ChangeType.NORMAL)
    impact = models.CharField(max_length=10, choices=[(x.value, x.name.title()) for x in Impact])
    urgency = models.CharField(max_length=10, choices=[(x.value, x.name.title()) for x in Urgency])
    priority = models.CharField(max_length=2, choices=[(x.value, x.value) for x in Priority])
    security_relevant = models.BooleanField(
        'Security relevance', null=True, blank=True,
        help_text='Explicitly assess whether this change is security-relevant.',
    )
    risk_assessment = models.TextField(blank=True)
    method_of_procedure = models.TextField('Method of Procedure (MOP)', blank=True)
    pre_change_testing = models.TextField(blank=True)
    post_change_testing = models.TextField(blank=True)
    test_plan = models.TextField(blank=True)
    rollback_plan = models.TextField(blank=True)
    verification_plan = models.TextField(blank=True)
    teams_involved = models.TextField(blank=True)
    notification_requirements = models.TextField(blank=True)
    external_ticket_url = models.URLField(blank=True)
    external_ticket_id = models.CharField(max_length=200, blank=True)
    requested_date = models.DateTimeField(null=True, blank=True)
    window_start = models.DateTimeField(null=True, blank=True)
    window_end = models.DateTimeField(null=True, blank=True)
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+'
    )
    requester_snapshot = models.CharField(max_length=255)
    implementer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+', null=True, blank=True,
    )
    implementer_snapshot = models.CharField(max_length=255, blank=True)
    branch_link = models.OneToOneField(
        'BranchReference', on_delete=models.PROTECT, null=True, blank=True, related_name='+'
    )
    revision_number = models.PositiveIntegerField(default=1, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = RestrictedQuerySet.as_manager()

    class Meta:
        ordering = ('-created_at', '-pk')
        verbose_name = 'change request draft'

    def __str__(self):
        return f'{self.ticket_number or "Unsaved draft"}: {self.title}'

    def get_absolute_url(self):
        return reverse('plugins:netbox_change_control:changerequest', args=[self.pk])


class ChangeRevision(models.Model):
    change_request = models.ForeignKey(
        ChangeRequest, on_delete=models.PROTECT, related_name='revisions'
    )
    number = models.PositiveIntegerField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    actor_snapshot = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)
    plan = models.JSONField(encoder=DjangoJSONEncoder)

    class Meta:
        ordering = ('-number',)
        constraints = [
            models.UniqueConstraint(fields=('change_request', 'number'), name='cc_revision_number_unique'),
        ]


class AuditEvent(models.Model):
    change_request = models.ForeignKey(
        ChangeRequest, on_delete=models.PROTECT, related_name='audit_events'
    )
    revision = models.ForeignKey(ChangeRevision, on_delete=models.PROTECT, related_name='+')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    actor_snapshot = models.CharField(max_length=255)
    event_type = models.CharField(max_length=32)
    created_at = models.DateTimeField(auto_now_add=True)
    details = models.JSONField(default=dict)

    class Meta:
        ordering = ('created_at', 'pk')


class BranchMergeBlock(models.Model):
    branch_id = models.PositiveBigIntegerField(unique=True)


class BranchReference(models.Model):
    change_request = models.ForeignKey(
        ChangeRequest, on_delete=models.PROTECT, related_name='branch_references'
    )
    branch = models.OneToOneField(
        'netbox_branching.Branch', on_delete=models.PROTECT, related_name='change_control_reference'
    )
    name_snapshot = models.CharField(max_length=100)


class InventoryReference(models.Model):
    change_request = models.ForeignKey(
        ChangeRequest, on_delete=models.PROTECT, related_name='inventory_references'
    )
    object_type = models.CharField(max_length=100)
    object_id = models.PositiveBigIntegerField()
    name_snapshot = models.TextField()
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=('change_request', 'object_type', 'object_id'),
                condition=Q(active=True),
                name='cc_active_inventory_unique',
            ),
        ]
        indexes = [
            models.Index(fields=('object_type', 'object_id', 'active'), name='cc_inventory_lookup_idx'),
        ]
