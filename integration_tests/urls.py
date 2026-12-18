from django.urls import include, path


urlpatterns = [
    path('plugins/', include(([
        path('change-control/', include(
            ('netbox_change_control.urls', 'netbox_change_control'),
            namespace='netbox_change_control',
        )),
    ], 'plugins'), namespace='plugins')),
]
