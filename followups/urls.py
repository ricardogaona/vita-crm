from django.urls import path

from . import views

app_name = "seguimiento"

urlpatterns = [
    path("", views.seguimiento_list, name="lista"),
]
