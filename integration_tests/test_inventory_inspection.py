import sys
from io import StringIO
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections
from django.test import SimpleTestCase

from netbox_change_control.management.commands.inspect_change_control_inventory import INVENTORY_MODELS


class InventoryInspectionTests(SimpleTestCase):
    def setUp(self):
        package = ModuleType('netbox_branching')
        package.__version__ = '1.2.5'
        utilities = ModuleType('netbox_branching.utilities')
        utilities.supports_branching = Mock(side_effect=lambda model: model.branchable)
        modules = patch.dict(sys.modules, {
            'netbox_branching': package,
            'netbox_branching.utilities': utilities,
        })
        modules.start()
        self.addCleanup(modules.stop)
        self.package = package
        self.models = {
            label: SimpleNamespace(
                _meta=SimpleNamespace(db_table=label.replace('.', '_')),
                branchable=label != 'dcim.site',
            )
            for label in INVENTORY_MODELS
        }
        self.get_model = patch(
            'netbox_change_control.management.commands.inspect_change_control_inventory.apps.get_model',
            side_effect=lambda app, name: self.models[f'{app}.{name}'],
        )
        self.get_model.start()
        self.addCleanup(self.get_model.stop)
        self.installed = patch(
            'netbox_change_control.management.commands.inspect_change_control_inventory.apps.is_installed',
            return_value=True,
        )
        self.installed.start()
        self.addCleanup(self.installed.stop)
        self.tables = patch.object(
            connections['default'].introspection, 'table_names',
            return_value=[model._meta.db_table for model in self.models.values()],
        )
        self.table_names = self.tables.start()
        self.addCleanup(self.tables.stop)

    def test_reports_branching_support_without_reading_objects(self):
        output = StringIO()
        call_command('inspect_change_control_inventory', stdout=output)
        text = output.getvalue()
        self.assertIn('dcim.device: table visible; Branching support: yes', text)
        self.assertIn('dcim.site: table visible; Branching support: no', text)
        self.assertIn(
            'adestis_netbox_applications.softwareversion: table visible; Branching support: yes', text,
        )
        self.assertIn('deletion protection, and merge protection are NOT VERIFIED', text)
        self.table_names.assert_called_once_with()

    def test_missing_optional_plugin_is_explicit(self):
        self.installed.stop()
        self.installed = patch(
            'netbox_change_control.management.commands.inspect_change_control_inventory.apps.is_installed',
            side_effect=lambda name: name == 'netbox_branching',
        )
        self.installed.start()
        self.addCleanup(self.installed.stop)
        output = StringIO()
        call_command('inspect_change_control_inventory', stdout=output)
        self.assertIn(
            'adestis_netbox_applications.installedapplication: application plugin not installed',
            output.getvalue(),
        )

    def test_missing_installed_model_or_table_fails_explicitly(self):
        self.get_model.stop()

        def find_model(app, name):
            if (app, name) == ('dcim', 'device'):
                raise LookupError('missing model')
            return self.models[f'{app}.{name}']

        self.get_model = patch(
            'netbox_change_control.management.commands.inspect_change_control_inventory.apps.get_model',
            side_effect=find_model,
        )
        self.get_model.start()
        self.addCleanup(self.get_model.stop)
        self.table_names.return_value.remove(self.models['dcim.site']._meta.db_table)
        output = StringIO()
        with self.assertRaisesMessage(CommandError, 'Some inventory models or tables are unavailable'):
            call_command('inspect_change_control_inventory', stdout=output)
        self.assertIn('dcim.device: model not found', output.getvalue())
        self.assertIn('dcim.site: table not visible on Main connection', output.getvalue())

    def test_unsupported_branching_version_fails_before_inspection(self):
        self.package.__version__ = '9.0.0'
        with self.assertRaisesMessage(CommandError, 'NetBox Branching 1.2.5 only'):
            call_command('inspect_change_control_inventory', stdout=StringIO())
        self.table_names.assert_not_called()
