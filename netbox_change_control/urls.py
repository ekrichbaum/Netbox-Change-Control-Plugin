from django.urls import path

from . import views


urlpatterns = [
    path('', views.change_request_list, name='changerequest_list'),
    path('add/', views.change_request_edit, name='changerequest_add'),
    path('guard-status/', views.merge_guard_status, name='merge_guard_status'),
    path('<int:pk>/', views.change_request_detail, name='changerequest'),
    path('<int:pk>/edit/', views.change_request_edit, name='changerequest_edit'),
    path('<int:pk>/create-branch/', views.change_request_create_branch, name='create_branch'),
    path('<int:pk>/inventory/', views.inventory_browse, name='inventory_browse'),
    path('<int:pk>/inventory/<int:reference_id>/remove/', views.inventory_remove, name='inventory_remove'),
]
