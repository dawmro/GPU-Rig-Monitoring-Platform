from django.urls import path

from . import views

app_name = 'alerts'

urlpatterns = [
    path('dashboard/alerts/', views.history, name='history'),
    path('dashboard/alerts/bell/', views.bell, name='bell'),
    path('dashboard/alerts/bell/count/', views.bell_count, name='bell-count'),
    path('dashboard/alerts/bell/list/', views.bell_list, name='bell-list'),
    path('dashboard/alerts/clear/', views.clear_alerts, name='clear'),
]