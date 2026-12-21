from django.apps import apps
from django.core.exceptions import ImproperlyConfigured


APPLICATIONS_PLUGIN = 'adestis_netbox_applications'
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

SEARCH_FIELDS = {
    'ipam.ipaddress': 'address',
    'ipam.prefix': 'prefix',
    'circuits.circuit': 'cid',
}


def available_inventory_models():
    models = {}
    for label in INVENTORY_MODELS:
        app_label, model_name = label.split('.')
        if app_label == APPLICATIONS_PLUGIN and not apps.is_installed(APPLICATIONS_PLUGIN):
            continue
        try:
            models[label] = apps.get_model(app_label, model_name)
        except LookupError as exc:
            raise ImproperlyConfigured(f'Inventory model {label} is unavailable.') from exc
    return models


def inventory_model(label):
    if label not in INVENTORY_MODELS:
        return None
    app_label, model_name = label.split('.')
    if app_label == APPLICATIONS_PLUGIN and not apps.is_installed(APPLICATIONS_PLUGIN):
        return None
    try:
        return apps.get_model(app_label, model_name)
    except LookupError as exc:
        raise ImproperlyConfigured(f'Inventory model {label} is unavailable.') from exc
