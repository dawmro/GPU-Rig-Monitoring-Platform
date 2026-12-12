from django.urls import path
from . import views

app_name = "vast_ai"

urlpatterns = [
    path("", views.report, name="report"),
]