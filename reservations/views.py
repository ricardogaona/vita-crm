from calendar import Calendar, monthrange
from collections import defaultdict
from datetime import date, datetime, timedelta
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
WEEKDAY_FULL = (
    "lunes",
    "martes",
    "miércoles",
    "jueves",
    "viernes",
    "sábado",
    "domingo",
)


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


def _calendar_url(vista, day):
    query = urlencode((("vista", vista), ("fecha", day.isoformat())))
    return f"{reverse('reservas:calendario')}?{query}"


def _month_url(day):
    return _calendar_url("mes", day)


def _week_bounds(day):
    monday = day - timedelta(days=day.weekday())
    return monday, monday + timedelta(days=6)


def _day_label(day):
    month = MONTH_NAMES[day.month].lower()
    return f"{day.day} de {month} de {day.year}"


def _week_label(start, end):
    start_month = MONTH_NAMES[start.month].lower()
    end_month = MONTH_NAMES[end.month].lower()
    if start.year == end.year and start.month == end.month:
        return f"{start.day}–{end.day} de {start_month} de {start.year}"
    if start.year == end.year:
        return f"{start.day} de {start_month} – {end.day} de {end_month} de {start.year}"
    return (
        f"{start.day} de {start_month} de {start.year} – "
        f"{end.day} de {end_month} de {end.year}"
    )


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


def _calendar_reservations(start, end):
    return (
        Reservation.objects.select_related("client")
        .filter(
            status__in=CALENDAR_STATUSES,
            scheduled_at__date__gte=start,
            scheduled_at__date__lte=end,
        )
        .order_by("scheduled_at", "pk")
    )


def _calendar_entry(reservation, return_path):
    detail = reverse("reservas:detalle", kwargs={"pk": reservation.pk})
    return {
        "reservation": reservation,
        "href": f"{detail}?volver={return_path}",
    }


def _calendar_page(description):
    return _page(
        "Calendario",
        description,
        [
            {"label": "Reservas", "url": default_list_url("reservas:lista")},
            {"label": "Calendario"},
        ],
    )


def _period_links(vista, reference, today, previous, following):
    return {
        "month_url": _calendar_url("mes", reference),
        "week_url": _calendar_url("semana", reference),
        "day_url": _calendar_url("dia", reference),
        "previous_url": _calendar_url(vista, previous),
        "next_url": _calendar_url(vista, following),
        "today_url": _calendar_url(vista, today),
    }


def _month_grid(reference, today, weeks, reservations):
    by_day = defaultdict(list)
    for reservation in reservations:
        local_day = timezone.localtime(reservation.scheduled_at).date()
        by_day[local_day].append(reservation)
    return_path = quote(_month_url(reference), safe="")
    days = []
    for week in weeks:
        for day in week:
            days.append(
                {
                    "iso": day.isoformat(),
                    "number": day.day,
                    "outside": day.month != reference.month,
                    "is_today": day == today,
                    "href": _calendar_url("dia", day),
                    "reservations": [
                        _calendar_entry(reservation, return_path)
                        for reservation in by_day.get(day, [])
                    ],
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


def _week_rows(days, reservations, return_path):
    by_slot = defaultdict(list)
    first_hour = None
    last_hour = None
    for reservation in reservations:
        local = timezone.localtime(reservation.scheduled_at)
        hour = local.hour
        first_hour = hour if first_hour is None else min(first_hour, hour)
        last_hour = hour if last_hour is None else max(last_hour, hour)
        by_slot[(local.date(), hour)].append(reservation)
    if first_hour is None:
        return []
    rows = []
    for hour in range(first_hour, last_hour + 1):
        cells = []
        for day in days:
            cells.append(
                {
                    "reservations": [
                        _calendar_entry(reservation, return_path)
                        for reservation in by_slot.get((day["date"], hour), [])
                    ]
                }
            )
        rows.append({"hour": f"{hour:02d}", "label": f"{hour:02d}:00", "cells": cells})
    return rows


def _reservation_week(request, reference, today):
    start, end = _week_bounds(reference)
    days = []
    for offset in range(7):
        day = start + timedelta(days=offset)
        days.append(
            {
                "date": day,
                "iso": day.isoformat(),
                "number": day.day,
                "weekday": WEEKDAY_NAMES[offset],
                "is_today": day == today,
                "href": _calendar_url("dia", day),
            }
        )
    context = _calendar_page("Reservas confirmadas y atendidas de la semana.")
    context.update(
        {
            "vista": "semana",
            "period_label": _week_label(start, end),
            "days": days,
            "hour_rows": _week_rows(
                days,
                _calendar_reservations(start, end),
                quote(_calendar_url("semana", reference), safe=""),
            ),
        }
    )
    context.update(
        _period_links(
            "semana",
            reference,
            today,
            reference - timedelta(days=7),
            reference + timedelta(days=7),
        )
    )
    return render(request, "reservations/calendar.html", context)


def _reservation_day(request, reference, today):
    context = _calendar_page("Reservas confirmadas y atendidas del día.")
    context.update(
        {
            "vista": "dia",
            "period_label": _day_label(reference),
            "weekday_name": WEEKDAY_FULL[reference.weekday()].capitalize(),
            "day_number": reference.day,
            "month_name": MONTH_NAMES[reference.month].lower(),
            "year": reference.year,
            "is_today": reference == today,
            "reservations": [
                _calendar_entry(
                    reservation,
                    quote(_calendar_url("dia", reference), safe=""),
                )
                for reservation in _calendar_reservations(reference, reference)
            ],
        }
    )
    context.update(
        _period_links(
            "dia",
            reference,
            today,
            reference - timedelta(days=1),
            reference + timedelta(days=1),
        )
    )
    return render(request, "reservations/calendar.html", context)


@require_GET
def reservation_calendar(request):
    # Una vista ausente o desconocida abre el mes.
    # Una fecha ausente o inválida abre el mes de hoy, aunque la vista sea válida.
    today = timezone.localdate()
    reference = _parse_date(request.GET.get("fecha"))[0]
    vista = (request.GET.get("vista") or "").strip()
    if reference is not None and vista == "semana":
        return _reservation_week(request, reference, today)
    if reference is not None and vista == "dia":
        return _reservation_day(request, reference, today)
    reference = reference or today
    weeks = Calendar(firstweekday=0).monthdatescalendar(reference.year, reference.month)
    first, last = weeks[0][0], weeks[-1][-1]
    context = _calendar_page("Reservas confirmadas y atendidas del mes.")
    context.update(
        {
            "period_label": f"{MONTH_NAMES[reference.month]} {reference.year}",
            "weekday_names": WEEKDAY_NAMES,
            "days": _month_grid(
                reference,
                today,
                weeks,
                _calendar_reservations(first, last),
            ),
        }
    )
    context.update(
        _period_links(
            "mes",
            reference,
            today,
            _shift_month(reference, -1),
            _shift_month(reference, 1),
        )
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
