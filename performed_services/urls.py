from django.urls import path

from . import views

app_name = "atenciones"

urlpatterns = [
    path("", views.performed_service_list, name="lista"),
    path("nueva/", views.performed_service_create, name="nueva"),
    path(
        "nueva/reserva/<int:pk>/",
        views.performed_service_create_from_reservation,
        name="nueva_desde_reserva",
    ),
    path("clientas/buscar/", views.client_search, name="clientas_buscar"),
    path("clientas/nueva/", views.client_create_modal, name="clienta_nueva"),
    path(
        "clientas/<int:pk>/seleccionar/",
        views.client_select,
        name="clienta_seleccionar",
    ),
    path("reservas/opciones/", views.reservation_options, name="reservas_opciones"),
    path("items/fila/", views.item_row, name="item_fila"),
    path("items/previstos/", views.expected_items, name="items_previstos"),
    path("items/precio/", views.item_price, name="precio_item"),
    path("servicios/buscar/", views.service_search, name="servicios_buscar"),
    path(
        "servicios/<int:pk>/seleccionar/",
        views.service_select,
        name="servicio_seleccionar",
    ),
    path("<int:pk>/", views.performed_service_detail, name="detalle"),
    path("<int:pk>/editar/", views.performed_service_edit, name="editar"),
    path("<int:pk>/eliminar/", views.performed_service_delete, name="eliminar"),
]
