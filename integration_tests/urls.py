from django.urls import include, path
from django.http import HttpResponse


urlpatterns = [
    path('plugins/', include(([
        path('branching/<int:pk>/', include(([
            path('', lambda request, pk: HttpResponse('Branch'), name='branch'),
        ], 'netbox_branching'), namespace='netbox_branching')),
        path('change-control/', include(
            ('netbox_change_control.urls', 'netbox_change_control'),
            namespace='netbox_change_control',
        )),
    ], 'plugins'), namespace='plugins')),
]
