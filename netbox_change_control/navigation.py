from netbox.plugins import PluginMenuItem


menu_items = (
    PluginMenuItem(
        link='plugins:netbox_change_control:changerequest_list',
        link_text='Change request drafts',
        permissions=['netbox_change_control.view_changerequest'],
    ),
)
