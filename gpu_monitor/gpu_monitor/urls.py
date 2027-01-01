from django.contrib import admin
from django.urls import path, include
from django.views.i18n import JavaScriptCatalog

urlpatterns = [
    path('admin/', admin.site.urls),
    path('i18n/', include('django.conf.urls.i18n')),
    path('jsi18n/', JavaScriptCatalog.as_view(), name='javascript-catalog'),
    path('', include('accounts.urls')),
    path('', include('metrics_app.urls')),
    path('', include('dashboard.urls')),
    path('', include('alerts.urls')),
    path('dashboard/vast-ai/', include('vast_ai.urls')),
]
