from django.contrib import admin
from django.urls import path, include

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('accounts.urls')),
    path('', include('metrics_app.urls')),
    path('', include('dashboard.urls')),
    path('dashboard/vast-ai/', include('vast_ai.urls')),
]
