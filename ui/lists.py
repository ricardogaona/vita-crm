from django.core.paginator import Paginator
from django.shortcuts import redirect
from django.urls import reverse

PAGE_SIZES = ("10", "15", "20")
DEFAULT_PAGE_SIZE = "10"


def default_list_url(viewname):
    """Dirección de un listado en el tamaño por defecto."""
    return f"{reverse(viewname)}?page_size={DEFAULT_PAGE_SIZE}"


def paginate(request, queryset):
    """Devuelve la página pedida, o una redirección si page_size no es 10, 15 o 20."""
    values = request.GET.getlist("page_size")
    if len(values) == 1 and values[0] in PAGE_SIZES:
        page = Paginator(queryset, int(values[0])).get_page(request.GET.get("page"))
        return page, None
    params = request.GET.copy()
    params.setlist("page_size", [DEFAULT_PAGE_SIZE])
    return None, redirect(f"{request.path}?{params.urlencode()}")
