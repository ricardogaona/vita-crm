from urllib.parse import urlencode

from django.contrib import messages
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from ui.lists import DEFAULT_PAGE_SIZE, PAGE_SIZES, paginate

from .models import Contacto
from .queries import CONTACTADA, PENDIENTE, por_estado
from .whatsapp import whatsapp_url


@require_http_methods(["GET"])
def seguimiento_list(request):
    estado = request.GET.get("estado")
    contactada = estado == CONTACTADA
    page_obj, response = paginate(request, por_estado(estado))
    if response is not None:
        return response
    if not contactada:
        for client in page_obj.object_list:
            client.whatsapp_url = whatsapp_url(client.phone, client.first_name)
    return render(
        request,
        "followups/list.html",
        {
            "page_title": "Seguimiento",
            "page_description": (
                "Clientas contactadas en este seguimiento."
                if contactada
                else "Clientas pendientes de seguimiento."
            ),
            "breadcrumbs": [{"label": "Seguimiento"}],
            "page_obj": page_obj,
            "contactada": contactada,
        },
    )


@require_POST
def marcar_contactada(request, pk):
    client = get_object_or_404(por_estado(PENDIENTE), pk=pk)
    try:
        with transaction.atomic():
            Contacto.objects.create(
                performed_service_id=client.latest_id,
                contacted_at=timezone.now(),
                user=request.user,
            )
    except IntegrityError:
        raise Http404
    messages.success(request, f"Se registró el contacto de {client}.")
    return _return_to_list(request)


@require_POST
def quitar_contacto(request, pk):
    client = get_object_or_404(por_estado(CONTACTADA), pk=pk)
    get_object_or_404(Contacto, performed_service_id=client.latest_id).delete()
    messages.success(request, f"Se quitó el contacto de {client}.")
    return _return_to_list(request)


def _return_to_list(request):
    page_size = request.POST.get("page_size", "")
    if page_size not in PAGE_SIZES:
        page_size = DEFAULT_PAGE_SIZE
    pairs = []
    if "estado" in request.POST:
        pairs.append(("estado", request.POST.get("estado", "")))
    pairs.append(("page_size", page_size))
    return redirect(f"{reverse('seguimiento:lista')}?{urlencode(pairs)}")
