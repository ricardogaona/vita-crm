from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from ui.lists import paginate

from .queries import elegibles
from .whatsapp import whatsapp_url


@require_http_methods(["GET"])
def seguimiento_list(request):
    page_obj, response = paginate(request, elegibles())
    if response is not None:
        return response
    for client in page_obj.object_list:
        client.whatsapp_url = whatsapp_url(client.phone, client.first_name)
    return render(
        request,
        "followups/list.html",
        {
            "page_title": "Seguimiento",
            "page_description": "Clientas pendientes de seguimiento.",
            "breadcrumbs": [{"label": "Seguimiento"}],
            "page_obj": page_obj,
        },
    )
