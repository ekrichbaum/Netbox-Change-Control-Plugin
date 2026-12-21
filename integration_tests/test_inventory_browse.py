from contextlib import contextmanager
from contextvars import ContextVar
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from netbox_branching.models import Branch
from netbox_change_control.forms import ChangeRequestForm
from netbox_change_control.inventory import available_inventory_models
from netbox_change_control.models import AuditEvent, ChangeRevision
from netbox_change_control.services import save_draft
from utilities.querysets import RestrictedQuerySet


class InventoryModelTests(SimpleTestCase):
    def test_optional_plugin_is_skipped_but_missing_core_model_fails(self):
        labels = ('dcim.device', 'adestis_netbox_applications.software')
        with (
            patch('netbox_change_control.inventory.INVENTORY_MODELS', labels),
            patch('netbox_change_control.inventory.apps.is_installed', return_value=False),
            patch('netbox_change_control.inventory.apps.get_model', return_value=Branch) as get_model,
        ):
            self.assertEqual(available_inventory_models(), {'dcim.device': Branch})
            get_model.assert_called_once_with('dcim', 'device')
            get_model.side_effect = LookupError('not registered')
            with self.assertRaisesMessage(ImproperlyConfigured, 'Inventory model dcim.device is unavailable'):
                available_inventory_models()


class InventoryBrowseTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username='browser')
        self.user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='netbox_change_control',
            codename__in=('add_changerequest', 'view_changerequest'),
        ))
        self.user.user_permissions.add(Permission.objects.get(
            content_type__app_label='netbox_branching', codename='view_branch',
        ))
        form = ChangeRequestForm(data={
            'title': 'Draft', 'change_type': 'normal', 'impact': 'low', 'urgency': 'low',
        }, user=self.user)
        self.assertTrue(form.is_valid(), form.errors)
        self.change = save_draft(actor=self.user, data=form.cleaned_data)
        self.url = reverse('plugins:netbox_change_control:inventory_browse', args=[self.change.pk])
        self.models = patch(
            'netbox_change_control.views.available_inventory_models',
            return_value={'dcim.device': Branch},
        )
        self.models.start()
        self.addCleanup(self.models.stop)
        self.client.force_login(self.user)

    def test_search_is_main_only_permission_filtered_and_read_only(self):
        visible = Branch.objects.create(name='visible-match')
        hidden = Branch.objects.create(name='hidden-match')
        Branch.objects.create(name='unrelated')
        active = ContextVar('test_inventory_branch', default='branch')
        original_restrict = RestrictedQuerySet.restrict
        original_str = Branch.__str__

        @contextmanager
        def deactivate():
            token = active.set(None)
            try:
                yield
            finally:
                active.reset(token)

        def restrict(queryset, user, action='view'):
            if queryset.model is Branch:
                self.assertIsNone(active.get())
                self.assertEqual(queryset._db, 'default')
                return original_restrict(queryset, user, action).exclude(pk=hidden.pk)
            return original_restrict(queryset, user, action)

        def display(branch):
            self.assertIsNone(active.get())
            return original_str(branch)

        revisions = ChangeRevision.objects.count()
        events = AuditEvent.objects.count()
        with (
            patch('netbox_change_control.views.deactivate_branch', deactivate),
            patch.object(RestrictedQuerySet, 'restrict', restrict),
            patch.object(Branch, '__str__', display),
        ):
            response = self.client.get(self.url, {'object_type': 'dcim.device', 'search': 'match'})
        self.assertContains(response, f'visible-match (ID {visible.pk})')
        self.assertNotContains(response, 'hidden-match')
        self.assertNotContains(response, 'unrelated')
        self.assertContains(response, 'Links are informational')
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(active.get(), 'branch')
        self.assertEqual(ChangeRevision.objects.count(), revisions)
        self.assertEqual(AuditEvent.objects.count(), events)

    def test_access_requires_permission_to_view_draft_and_object(self):
        Branch.objects.create(name='inventory-secret')
        self.user.user_permissions.remove(Permission.objects.get(
            content_type__app_label='netbox_branching', codename='view_branch',
        ))
        self.user = get_user_model().objects.get(pk=self.user.pk)
        self.client.force_login(self.user)
        response = self.client.get(self.url)
        self.assertNotContains(response, 'inventory-secret')
        self.assertContains(response, 'No matching visible objects.')

        other = get_user_model().objects.create_user(username='unauthorized')
        self.client.force_login(other)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_object_constraints_also_apply_to_the_draft(self):
        self.client.force_login(self.user)
        original_restrict = RestrictedQuerySet.restrict

        def restrict(queryset, user, action='view'):
            queryset = original_restrict(queryset, user, action)
            if queryset.model is type(self.change):
                return queryset.exclude(pk=self.change.pk)
            return queryset

        with patch.object(RestrictedQuerySet, 'restrict', restrict):
            self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_pagination_and_invalid_inputs(self):
        Branch.objects.bulk_create([Branch(name=f'object-{i:02}') for i in range(51)])
        response = self.client.get(self.url, {'object_type': 'dcim.device'})
        self.assertEqual(len(response.context['objects']), 50)
        self.assertContains(response, 'Next')
        response = self.client.get(self.url, {'object_type': 'dcim.device', 'page': 2})
        self.assertEqual(len(response.context['objects']), 1)
        self.assertContains(response, 'Previous')

        for data in (
            {'object_type': 'dcim.device', 'page': 999},
            {'object_type': 'dcim.device', 'page': 'invalid'},
            {'object_type': 'auth.user'},
        ):
            with self.subTest(data=data):
                response = self.client.get(self.url, data)
                self.assertTrue(response.context['form'].errors)
                self.assertFalse(response.context['searched'])
                self.assertNotContains(response, 'No matching visible objects.')
        self.assertEqual(self.client.post(self.url).status_code, 403)
