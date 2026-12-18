from django.urls import path

from . import views


urlpatterns = [
    path('', views.change_request_list, name='changerequest_list'),
    path('add/', views.change_request_edit, name='changerequest_add'),
    path('guard-status/', views.merge_guard_status, name='merge_guard_status'),
    path('<int:pk>/', views.change_request_detail, name='changerequest'),
    path('<int:pk>/edit/', views.change_request_edit, name='changerequest_edit'),
]
