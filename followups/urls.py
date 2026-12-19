from django.urls import path

from . import views

app_name = "seguimiento"

urlpatterns = [
    path("", views.seguimiento_list, name="lista"),
    path("<int:pk>/marcar/", views.marcar_contactada, name="marcar"),
    path("<int:pk>/quitar/", views.quitar_contacto, name="quitar"),
]
