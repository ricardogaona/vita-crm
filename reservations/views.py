from calendar import Calendar, monthrange
from collections import defaultdict
from datetime import date, datetime
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from django.contrib import messages
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import Resolver404, resolve, reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django.views.decorators.vary import vary_on_headers

from clients.forms import ClientForm
from clients.models import Client
from ui.lists import default_list_url, paginate

from .forms import ReservationForm
from .models import Reservation, StatusChoices

SEARCH_LIMIT = 20
CALENDAR_STATUSES = (StatusChoices.CONFIRMED, StatusChoices.ATTENDED)
CALENDAR_VIEWS = {"mes", "semana", "dia"}
MONTH_NAMES = (
    "",
    "Enero",
    "Febrero",
    "Marzo",
    "Abril",
    "Mayo",
    "Junio",
    "Julio",
    "Agosto",
    "Septiembre",
    "Octubre",
    "Noviembre",
    "Diciembre",
)
WEEKDAY_NAMES = ("Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom")


def _page(title, description, breadcrumbs):
    if breadcrumbs:
        breadcrumbs[-1].pop("url", None)
    return {
        "page_title": title,
        "page_description": description,
        "breadcrumbs": breadcrumbs,
    }


def _selected_client(form):
    value = form["client"].value()
    if not value:
        return None, ""
    client = Client.objects.filter(pk=value).first()
    return client, value


def _parse_date(raw):
    text = (raw or "").strip()
    if not text:
        return None, ""
    try:
        return datetime.strptime(text, "%Y-%m-%d").date(), text
    except ValueError:
        return None, ""


def _posted_client_id(data):
    raw = str(data.get("client") or "").strip()
    if raw.isdigit():
        return int(raw)
    return None


def _shift_month(day, offset):
    month_index = day.month - 1 + offset
    year = day.year + month_index // 12
    month = month_index % 12 + 1
    last_day = monthrange(year, month)[1]
    return date(year, month, min(day.day, last_day))


def _month_url(day):
    query = urlencode((("vista", "mes"), ("fecha", day.isoformat())))
    return f"{reverse('reservas:calendario')}?{query}"


def _calendar_return_path(raw):
    """Acepta solo la dirección interna del calendario, con vista y fecha si son válidas."""
    text = (raw or "").strip()
    if not text or not text.startswith("/") or text.startswith("//") or "\\" in text:
        return None
    parsed = urlsplit(text)
    if parsed.scheme or parsed.netloc:
        return None
    try:
        match = resolve(parsed.path)
    except Resolver404:
        return None
    if match.view_name != "reservas:calendario":
        return None
    query = parse_qs(parsed.query, keep_blank_values=False)
    params = []
    vista = query.get("vista") or []
    fecha = query.get("fecha") or []
    if len(vista) == 1 and vista[0] in CALENDAR_VIEWS:
        params.append(("vista", vista[0]))
    if len(fecha) == 1 and _parse_date(fecha[0])[0] is not None:
        params.append(("fecha", fecha[0]))
    path = reverse("reservas:calendario")
    if not params:
        return path
    return f"{path}?{urlencode(params)}"


def _month_grid(reference, today, weeks, reservations):
    by_day = defaultdict(list)
    for reservation in reservations:
        local_day = timezone.localtime(reservation.scheduled_at).date()
        by_day[local_day].append(reservation)
    return_path = quote(_month_url(reference), safe="")
    days = []
    for week in weeks:
        for day in week:
            entries = []
            for reservation in by_day.get(day, []):
                detail = reverse("reservas:detalle", kwargs={"pk": reservation.pk})
                entries.append(
                    {
                        "reservation": reservation,
                        "href": f"{detail}?volver={return_path}",
                    }
                )
            days.append(
                {
                    "iso": day.isoformat(),
                    "number": day.day,
                    "outside": day.month != reference.month,
                    "is_today": day == today,
                    "reservations": entries,
                }
            )
    return days


def _performed_service(reservation):
    from performed_services.models import PerformedService

    return (
        PerformedService.objects.filter(reservation=reservation)
        .select_related("client")
        .first()
    )


@require_GET
def reservation_list(request):
    query = request.GET.get("q", "").strip()
    status = request.GET.get("estado", "").strip()
    if status not in StatusChoices.values:
        status = ""
    scheduled_on, fecha = _parse_date(request.GET.get("fecha", ""))
    reservations = (
        Reservation.objects.select_related("client")
        .for_client_search(query)
        .by_status(status)
        .on_date(scheduled_on)
    )
    page_obj, response = paginate(request, reservations)
    if response is not None:
        return response
    context = _page(
        "Reservas",
        "Listado de reservas.",
        [{"label": "Reservas"}],
    )
    context.update(
        {
            "query": query,
            "estado": status,
            "fecha": fecha,
            "status_choices": StatusChoices.choices,
            "page_obj": page_obj,
        }
    )
    return render(request, "reservations/list.html", context)


@require_GET
def reservation_calendar(request):
    # Semana y día llegan después. Una vista ausente o desconocida abre el mes.
    today = timezone.localdate()
    reference = _parse_date(request.GET.get("fecha"))[0] or today
    weeks = Calendar(firstweekday=0).monthdatescalendar(reference.year, reference.month)
    first, last = weeks[0][0], weeks[-1][-1]
    reservations = (
        Reservation.objects.select_related("client")
        .filter(
            status__in=CALENDAR_STATUSES,
            scheduled_at__date__gte=first,
            scheduled_at__date__lte=last,
        )
        .order_by("scheduled_at", "pk")
    )
    context = _page(
        "Calendario",
        "Reservas confirmadas y atendidas del mes.",
        [
            {"label": "Reservas", "url": default_list_url("reservas:lista")},
            {"label": "Calendario"},
        ],
    )
    context.update(
        {
            "month_label": f"{MONTH_NAMES[reference.month]} {reference.year}",
            "weekday_names": WEEKDAY_NAMES,
            "days": _month_grid(reference, today, weeks, reservations),
            "previous_url": _month_url(_shift_month(reference, -1)),
            "next_url": _month_url(_shift_month(reference, 1)),
            "today_url": _month_url(today),
        }
    )
    return render(request, "reservations/calendar.html", context)


@require_http_methods(["GET", "POST"])
def reservation_create(request):
    form = ReservationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            Client.objects.lock_for_update(form.cleaned_data["client"].pk)
            reservation = form.save()
        messages.success(request, f"Se registró la reserva de {reservation.client}.")
        return redirect("reservas:detalle", pk=reservation.pk)
    selected, client_value = _selected_client(form)
    context = _page(
        "Nueva reserva",
        "Elegí la clienta, la fecha y el estado.",
        [
            {"label": "Reservas", "url": default_list_url("reservas:lista")},
            {"label": "Nueva"},
        ],
    )
    context.update(
        {
            "form": form,
            "selected_client": selected,
            "client_value": client_value,
            "cancel_url": default_list_url("reservas:lista"),
        }
    )
    return render(request, "reservations/form.html", context)


@require_GET
def reservation_detail(request, pk):
    reservation = get_object_or_404(
        Reservation.objects.select_related("client"),
        pk=pk,
    )
    back = _calendar_return_path(request.GET.get("volver")) or default_list_url(
        "reservas:lista"
    )
    context = _page(
        str(reservation),
        "Datos de la reserva.",
        [
            {"label": "Reservas", "url": back},
            {"label": str(reservation)},
        ],
    )
    context.update(
        {
            "reservation": reservation,
            "performed_service": _performed_service(reservation),
        }
    )
    return render(request, "reservations/detail.html", context)


@require_http_methods(["GET", "POST"])
def reservation_edit(request, pk):
    reservation = get_object_or_404(Reservation.objects.select_related("client"), pk=pk)
    if request.method != "POST" and reservation.has_performed_services():
        messages.error(
            request,
            "No se puede editar esta reserva porque tiene servicios realizados.",
        )
        return redirect("reservas:detalle", pk=reservation.pk)
    if request.method == "POST":
        with transaction.atomic():
            Client.objects.lock_for_update(
                reservation.client_id,
                _posted_client_id(request.POST),
            )
            reservation = (
                Reservation.objects.select_for_update()
                .select_related("client")
                .get(pk=reservation.pk)
            )
            if reservation.has_performed_services():
                messages.error(
                    request,
                    "No se puede editar esta reserva porque tiene servicios realizados.",
                )
                return redirect("reservas:detalle", pk=reservation.pk)
            form = ReservationForm(request.POST, instance=reservation)
            if form.is_valid():
                reservation = form.save()
                messages.success(request, f"Se actualizó la reserva de {reservation.client}.")
                return redirect("reservas:detalle", pk=reservation.pk)
    else:
        form = ReservationForm(instance=reservation)
    selected, client_value = _selected_client(form)
    context = _page(
        f"Editar {reservation}",
        "Los cambios quedan en la reserva.",
        [
            {"label": "Reservas", "url": default_list_url("reservas:lista")},
            {
                "label": str(reservation),
                "url": reverse("reservas:detalle", kwargs={"pk": reservation.pk}),
            },
            {"label": "Editar"},
        ],
    )
    context.update(
        {
            "form": form,
            "reservation": reservation,
            "selected_client": selected,
            "client_value": client_value,
            "cancel_url": reverse("reservas:detalle", kwargs={"pk": reservation.pk}),
        }
    )
    return render(request, "reservations/form.html", context)


@require_POST
def reservation_delete(request, pk):
    reservation = get_object_or_404(Reservation.objects.select_related("client"), pk=pk)
    if reservation.has_performed_services():
        messages.error(
            request,
            "No se puede eliminar esta reserva porque tiene servicios realizados.",
        )
        return redirect("reservas:detalle", pk=reservation.pk)
    name = str(reservation.client)
    reservation.delete()
    messages.success(request, f"Se eliminó la reserva de {name}.")
    return redirect(default_list_url("reservas:lista"))


@vary_on_headers("HX-Request")
@require_GET
def client_search(request):
    query = (request.GET.get("client_q") or "").strip()
    clients = Client.objects.none()
    if query:
        clients = Client.objects.search(query)[:SEARCH_LIMIT]
    return render(
        request,
        "reservations/partials/client_results.html",
        {"clients": clients, "query": query},
    )


@vary_on_headers("HX-Request")
@require_GET
def client_select(request, pk):
    client = get_object_or_404(Client, pk=pk)
    return render(
        request,
        "reservations/partials/client_picker.html",
        {"selected_client": client, "client_value": client.pk},
    )


@vary_on_headers("HX-Request")
@require_http_methods(["GET", "POST"])
def client_create_modal(request):
    form = ClientForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        client = form.save()
        response = render(
            request,
            "reservations/partials/client_created.html",
            {"selected_client": client},
        )
        # Let the picker swap settle, then ask the page to hide the modal.
        response["HX-Reswap"] = "none"
        response["HX-Trigger-After-Settle"] = "closeNewClientModal"
        return response
    return render(
        request,
        "reservations/partials/client_modal_form.html",
        {"form": form},
    )
