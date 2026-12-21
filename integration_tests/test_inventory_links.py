from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.db import transaction
from django.db.models import ProtectedError
from django.db.models.signals import pre_delete
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from netbox_branching.models import Branch
from netbox_change_control.forms import ChangeRequestForm
from netbox_change_control.inventory_guard import (
    _require_read_committed, _targets_main, prevent_linked_inventory_deletion, register_inventory_guard,
)
from netbox_change_control.models import AuditEvent, ChangeRevision, InventoryReference
from netbox_change_control.services import (
    InvalidInventory, StaleRevision, add_inventory_reference, remove_inventory_reference, save_draft,
)
from utilities.querysets import RestrictedQuerySet


LABEL = 'netbox_branching.branch'


class InventoryGuardRoutingTests(SimpleTestCase):
    def test_registration_is_idempotent(self):
        uid = f'netbox_change_control.inventory_guard.{LABEL}'
        self.addCleanup(pre_delete.disconnect, sender=Branch, dispatch_uid=uid)
        with patch('netbox_change_control.inventory_guard.INVENTORY_MODELS', (LABEL,)):
            register_inventory_guard()
            register_inventory_guard()
        receivers, _ = pre_delete._live_receivers(Branch)
        self.assertEqual(receivers.count(prevent_linked_inventory_deletion), 1)

    def test_branch_table_is_distinguished_from_main_fallback(self):
        with patch('netbox_change_control.inventory_guard._resolved_tables') as resolve:
            resolve.side_effect = [(1, 2, 3), (4, 2, 3)]
            self.assertFalse(_targets_main(Branch, 'schema_branch'))
            resolve.side_effect = [(1, 2, 3), (1, 2, 3)]
            self.assertTrue(_targets_main(Branch, 'schema_branch'))
            resolve.side_effect = [(1, 2, 3), (1, 9, 3)]
            with self.assertRaisesMessage(ImproperlyConfigured, 'Cannot verify Main'):
                _targets_main(Branch, 'schema_branch')
            resolve.side_effect = [(1, 2, 3), (None, 2, 3)]
            with self.assertRaisesMessage(ImproperlyConfigured, 'Cannot determine'):
                _targets_main(Branch, 'schema_branch')
            self.assertTrue(_targets_main(Branch, 'default'))
            with self.assertRaisesMessage(ImproperlyConfigured, 'Unsupported inventory deletion database'):
                _targets_main(Branch, 'other')

    def test_postgres_requires_read_committed(self):
        cursor = MagicMock()
        connection = SimpleNamespace(vendor='postgresql', cursor=MagicMock())
        connection.cursor.return_value.__enter__.return_value = cursor
        with patch('netbox_change_control.inventory_guard.connections', {'default': connection}):
            cursor.fetchone.return_value = ('read committed',)
            _require_read_committed('default')
            cursor.fetchone.return_value = ('repeatable read',)
            with self.assertRaisesMessage(ImproperlyConfigured, 'requires READ COMMITTED'):
                _require_read_committed('default')

    def test_branch_local_delete_skips_main_guard(self):
        with (
            patch('netbox_change_control.inventory_guard._targets_main', return_value=False),
            patch('netbox_change_control.inventory_guard._require_read_committed') as isolation,
        ):
            prevent_linked_inventory_deletion(Branch, Branch(pk=1), 'schema_branch')
        isolation.assert_not_called()


class InventoryLinkTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='editor')
        self.user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='netbox_change_control',
            codename__in=('add_changerequest', 'view_changerequest', 'change_changerequest'),
        ))
        self.user.user_permissions.add(Permission.objects.get(
            content_type__app_label='netbox_branching', codename='view_branch',
        ))
        form = ChangeRequestForm(data={
            'title': 'Draft', 'change_type': 'normal', 'impact': 'low', 'urgency': 'low',
        }, user=self.user)
        self.assertTrue(form.is_valid(), form.errors)
        self.change = save_draft(actor=self.user, data=form.cleaned_data)
        self.target = Branch.objects.create(name='Main object')
        self.client.force_login(self.user)
        patches = (
            patch('netbox_change_control.services.inventory_model', side_effect=self.resolve),
            patch('netbox_change_control.views.inventory_model', side_effect=self.resolve),
            patch('netbox_change_control.views.available_inventory_models', return_value={LABEL: Branch}),
        )
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        pre_delete.connect(
            prevent_linked_inventory_deletion, sender=Branch, weak=False,
            dispatch_uid='test_inventory_deletion_guard',
        )
        self.addCleanup(
            pre_delete.disconnect, sender=Branch, dispatch_uid='test_inventory_deletion_guard',
        )

    @staticmethod
    def resolve(label):
        return Branch if label == LABEL else None

    def add(self, expected_revision=1):
        return add_inventory_reference(
            actor=self.user, pk=self.change.pk, object_type=LABEL,
            object_id=self.target.pk, expected_revision=expected_revision,
        )

    def test_ui_links_revisions_and_protects_until_removed(self):
        url = reverse('plugins:netbox_change_control:inventory_browse', args=[self.change.pk])
        response = self.client.post(url, {
            'object_type': LABEL, 'object_id': self.target.pk, 'revision_number': 1,
        })
        self.assertEqual(response.status_code, 302)
        reference = InventoryReference.objects.get(active=True)
        self.change.refresh_from_db()
        self.assertEqual(self.change.revision_number, 2)
        self.assertEqual(self.change.revisions.get(number=2).plan['inventory_objects'][0]['name'], 'Main object')
        self.assertIn('inventory_objects', self.change.audit_events.last().details['changed_fields'])
        self.assertContains(self.client.get(self.change.get_absolute_url()), 'Main object')

        with self.assertRaises(ProtectedError):
            with transaction.atomic():
                self.target.delete()
        self.assertTrue(Branch.objects.filter(pk=self.target.pk).exists())
        remove_url = reverse(
            'plugins:netbox_change_control:inventory_remove', args=[self.change.pk, reference.pk],
        )
        self.assertEqual(self.client.post(remove_url, {'revision_number': 2}).status_code, 302)
        reference.refresh_from_db()
        self.assertFalse(reference.active)
        self.change.refresh_from_db()
        self.assertEqual(self.change.revision_number, 3)
        self.assertEqual(self.change.revisions.get(number=3).plan['inventory_objects'], [])
        detail = self.client.get(self.change.get_absolute_url())
        self.assertNotContains(detail, 'Main object')
        self.assertContains(detail, 'Restricted or unavailable object')
        self.target.delete()

    def test_duplicates_stale_edits_and_audit_failure(self):
        self.add()
        self.add(expected_revision=2)
        self.assertEqual(InventoryReference.objects.count(), 1)
        self.assertEqual(ChangeRevision.objects.count(), 2)
        with self.assertRaises(StaleRevision):
            self.add(expected_revision=1)
        reference = InventoryReference.objects.get()
        with patch.object(AuditEvent.objects, 'using') as using:
            using.return_value.create.side_effect = RuntimeError('audit unavailable')
            with self.assertRaisesMessage(RuntimeError, 'audit unavailable'):
                remove_inventory_reference(
                    actor=self.user, pk=self.change.pk, reference_id=reference.pk, expected_revision=2,
                )
        reference.refresh_from_db()
        self.change.refresh_from_db()
        self.assertTrue(reference.active)
        self.assertEqual(self.change.revision_number, 2)
        self.assertEqual(ChangeRevision.objects.count(), 2)

    def test_bulk_delete_is_rolled_back_when_one_object_is_linked(self):
        self.add()
        other = Branch.objects.create(name='Other object')
        with self.assertRaises(ProtectedError):
            with transaction.atomic():
                Branch.objects.filter(pk__in=[self.target.pk, other.pk]).delete()
        self.assertTrue(Branch.objects.filter(pk=self.target.pk).exists())
        self.assertTrue(Branch.objects.filter(pk=other.pk).exists())

    def test_change_constraint_is_rechecked_after_linking(self):
        original_restrict = RestrictedQuerySet.restrict

        def restrict(queryset, user, action='view'):
            queryset = original_restrict(queryset, user, action)
            if queryset.model is type(self.change) and action == 'change':
                return queryset.filter(revision_number=1)
            return queryset

        with patch.object(RestrictedQuerySet, 'restrict', restrict):
            with self.assertRaises(PermissionDenied):
                self.add()
        self.change.refresh_from_db()
        self.assertEqual(self.change.revision_number, 1)
        self.assertFalse(InventoryReference.objects.exists())

    def test_hidden_object_is_not_disclosed_or_removable(self):
        self.add()
        reference = InventoryReference.objects.get()
        original_restrict = RestrictedQuerySet.restrict

        def restrict(queryset, user, action='view'):
            queryset = original_restrict(queryset, user, action)
            if queryset.model is Branch:
                return queryset.exclude(pk=self.target.pk)
            return queryset

        with patch.object(RestrictedQuerySet, 'restrict', restrict):
            response = self.client.get(self.change.get_absolute_url())
            self.assertNotContains(response, 'Main object')
            self.assertContains(response, 'Restricted or unavailable object')
            with self.assertRaises(InvalidInventory):
                remove_inventory_reference(
                    actor=self.user, pk=self.change.pk, reference_id=reference.pk, expected_revision=2,
                )
        reference.refresh_from_db()
        self.assertTrue(reference.active)

    def test_forged_target_and_unauthorized_user_are_rejected(self):
        with self.assertRaises(InvalidInventory):
            add_inventory_reference(
                actor=self.user, pk=self.change.pk, object_type='auth.user',
                object_id=self.target.pk, expected_revision=1,
            )
        other = get_user_model().objects.create_user(username='other')
        with self.assertRaises(PermissionDenied):
            add_inventory_reference(
                actor=other, pk=self.change.pk, object_type=LABEL,
                object_id=self.target.pk, expected_revision=1,
            )
        self.assertFalse(InventoryReference.objects.exists())
