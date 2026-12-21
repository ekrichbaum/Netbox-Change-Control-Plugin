from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import connections


INVENTORY_MODELS = (
    'dcim.device',
    'virtualization.virtualmachine',
    'dcim.site',
    'dcim.rack',
    'dcim.interface',
    'virtualization.vminterface',
    'ipam.ipaddress',
    'ipam.prefix',
    'ipam.vlan',
    'circuits.circuit',
    'adestis_netbox_applications.installedapplication',
    'adestis_netbox_applications.installedapplicationtypes',
    'adestis_netbox_applications.software',
    'adestis_netbox_applications.softwareversion',
)
APPLICATIONS_PLUGIN = 'adestis_netbox_applications'


class Command(BaseCommand):
    help = 'Read-only compatibility inspection of the planned inventory object types.'

    def handle(self, *args, **options):
        if not apps.is_installed('netbox_branching'):
            raise CommandError('NetBox Branching must be installed and enabled.')

        from netbox_branching import __version__
        from netbox_branching.utilities import supports_branching

        if __version__ != '1.2.5':
            raise CommandError('This inspection supports NetBox Branching 1.2.5 only.')

        tables = set(connections['default'].introspection.table_names())
        applications_installed = apps.is_installed(APPLICATIONS_PLUGIN)
        problems = []
        self.stdout.write(f'NetBox Branching version: {__version__}')
        for label in INVENTORY_MODELS:
            app_label, model_name = label.split('.')
            if app_label == APPLICATIONS_PLUGIN and not applications_installed:
                self.stdout.write(f'{label}: application plugin not installed')
                continue
            try:
                model = apps.get_model(app_label, model_name)
            except LookupError:
                problems.append(f'{label}: model not found')
                self.stdout.write(problems[-1])
                continue

            if model._meta.db_table not in tables:
                problems.append(f'{label}: table not visible on Main connection')
                self.stdout.write(problems[-1])
                continue
            branching = 'yes' if supports_branching(model) else 'no'
            self.stdout.write(f'{label}: table visible; Branching support: {branching}')

        self.stdout.write(
            'Inventory linking, permissions, deletion protection, and merge protection are NOT VERIFIED.'
        )
        if problems:
            raise CommandError('Some inventory models or tables are unavailable; see details above.')
