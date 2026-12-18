from django.apps import apps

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
        super().ready()
        if apps.is_installed('netbox_branching'):
            from .merge_guard import register_merge_guard
            register_merge_guard()


config = ChangeControlConfig
