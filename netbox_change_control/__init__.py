from django.apps import apps
from django.core.exceptions import ImproperlyConfigured

from netbox.plugins import PluginConfig


class ChangeControlConfig(PluginConfig):
    name = 'netbox_change_control'
    verbose_name = 'Change Control'
    description = 'Change control for NetBox'
    version = '0.1.0.dev0'
    base_url = 'change-control'
    min_version = '4.7.7'
    max_version = '4.7.99'

    def ready(self):
        if not apps.is_installed('netbox_branching'):
            raise ImproperlyConfigured('Change Control requires NetBox Branching to be enabled.')
        super().ready()
        from .merge_guard import register_merge_guard
        register_merge_guard()
        from .inventory_guard import register_inventory_guard
        register_inventory_guard()


config = ChangeControlConfig
