from netbox.plugins import PluginConfig


class ChangeControlConfig(PluginConfig):
    name = 'netbox_change_control'
    verbose_name = 'Change Control'
    description = 'Change control for NetBox'
    version = '0.1.0.dev0'
    base_url = 'change-control'
    min_version = '4.7.7'
    max_version = '4.7.99'


config = ChangeControlConfig
