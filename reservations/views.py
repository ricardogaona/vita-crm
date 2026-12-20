from calendar import Calendar, monthrange
from collections import defaultdict
from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, quote, urlencode, urlsplit

import re

from django.contrib import messages
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import Resolver404, resolve, reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django.views.decorators.vary import vary_on_headers

from clients.forms import ClientForm
from clients.models import Client
from services.models import Service
from ui.lists import PAGE_SIZES, paginate

from .forms import ExpectedServiceForm, ReservationForm, build_expected_formset
from .models import Reservation, StatusChoices

SEARCH_LIMIT = 20
EXPECTED_PREFIX_RE = re.compile(r"expected-\d+")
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


def _expected_formset(request, reservation):
    if request.method == "POST" and "expected-TOTAL_FORMS" not in request.POST:
        return None
    data = request.POST if request.method == "POST" else None
    return build_expected_formset(data, instance=reservation)


def _forms_are_valid(form, formset):
    if not form.is_valid():
        return False
    if formset is None:
        return True
    return formset.is_valid()


def _save_reservation(form, formset):
    reservation = form.save()
    if formset is not None:
        formset.instance = reservation
        formset.save()
    return reservation


def _service_prefix(raw):
    prefix = raw or ""
    if not EXPECTED_PREFIX_RE.fullmatch(prefix):
        return None
    return prefix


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


def _reservations_home():
    return reverse("reservas:calendario")


def reservation_detail_url(pk, return_path=None):
    detail = reverse("reservas:detalle", kwargs={"pk": pk})
    if not return_path:
        return detail
    return f"{detail}?volver={quote(return_path, safe='')}"


def _safe_internal_path(raw):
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
    return parsed, match


def _list_return_path(parsed):
    query = parse_qs(parsed.query, keep_blank_values=False)
    params = []
    q = query.get("q") or []
    if len(q) == 1 and q[0].strip():
        params.append(("q", q[0].strip()))
    fecha = query.get("fecha") or []
    if len(fecha) == 1 and _parse_date(fecha[0])[0] is not None:
        params.append(("fecha", fecha[0]))
    estado = query.get("estado") or []
    if len(estado) == 1 and estado[0] in StatusChoices.values:
        params.append(("estado", estado[0]))
    page_size = query.get("page_size") or []
    if len(page_size) == 1 and page_size[0] in PAGE_SIZES:
        params.append(("page_size", page_size[0]))
    page = query.get("page") or []
    if len(page) == 1 and page[0].isdigit() and int(page[0]) >= 1:
        params.append(("page", page[0]))
    path = reverse("reservas:lista")
    if not params:
        return path
    return f"{path}?{urlencode(params)}"


def calendar_return_path(raw):
    """Acepta la dirección interna del calendario o del listado, sin parámetros ajenos."""
    resolved = _safe_internal_path(raw)
    if resolved is None:
        return None
    parsed, match = resolved
    if match.view_name == "reservas:lista":
        return _list_return_path(parsed)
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
    return {
        "reservation": reservation,
        "href": f"{reverse('reservas:detalle', kwargs={'pk': reservation.pk})}?volver={return_path}",
    }


def _calendar_page(description):
    return _page(
        "Calendario",
        description,
        [
            {"label": "Reservas", "url": _reservations_home()},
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
            "list_return": quote(request.get_full_path(), safe=""),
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
    reservation = Reservation()
    form = ReservationForm(request.POST or None)
    formset = _expected_formset(request, reservation)
    if request.method == "POST" and _forms_are_valid(form, formset):
        with transaction.atomic():
            Client.objects.lock_for_update(form.cleaned_data["client"].pk)
            reservation = _save_reservation(form, formset)
        messages.success(request, f"Se registró la reserva de {reservation.client}.")
        day = timezone.localtime(reservation.scheduled_at).date()
        return redirect(_month_url(day))
    selected, client_value = _selected_client(form)
    context = _page(
        "Nueva reserva",
        "Elegí la clienta, la fecha y el estado.",
        [
            {"label": "Reservas", "url": _reservations_home()},
            {"label": "Nueva"},
        ],
    )
    context.update(
        {
            "form": form,
            "formset": formset or build_expected_formset(instance=reservation),
            "selected_client": selected,
            "client_value": client_value,
            "cancel_url": _reservations_home(),
        }
    )
    return render(request, "reservations/form.html", context)


@require_GET
def reservation_detail(request, pk):
    reservation = get_object_or_404(
        Reservation.objects.select_related("client").prefetch_related(
            "expected_services__service"
        ),
        pk=pk,
    )
    volver = calendar_return_path(request.GET.get("volver"))
    back = volver or _reservations_home()
    context = _page(
        str(reservation),
        "Datos de la reserva.",
        [
            {"label": "Reservas", "url": back},
            {"label": str(reservation)},
        ],
    )
    performed_service = _performed_service(reservation)
    can_create_attention = (
        performed_service is None and reservation.can_originate_attention()
    )
    create_attention_url = reverse(
        "atenciones:nueva_desde_reserva",
        kwargs={"pk": reservation.pk},
    )
    if volver:
        create_attention_url = f"{create_attention_url}?volver={quote(volver, safe='')}"
    context.update(
        {
            "reservation": reservation,
            "performed_service": performed_service,
            "can_create_attention": can_create_attention,
            "create_attention_url": create_attention_url,
            "edit_url": (
                f"{reverse('reservas:editar', kwargs={'pk': reservation.pk})}"
                f"?volver={quote(volver, safe='')}"
                if volver
                else reverse("reservas:editar", kwargs={"pk": reservation.pk})
            ),
        }
    )
    return render(request, "reservations/detail.html", context)


@require_http_methods(["GET", "POST"])
def reservation_edit(request, pk):
    reservation = get_object_or_404(Reservation.objects.select_related("client"), pk=pk)
    volver = calendar_return_path(
        request.GET.get("volver") or request.POST.get("volver")
    )
    detail_url = reservation_detail_url(reservation.pk, volver)
    if request.method != "POST" and reservation.has_performed_services():
        messages.error(
            request,
            "No se puede editar esta reserva porque ya tiene una atención.",
        )
        return redirect(detail_url)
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
                    "No se puede editar esta reserva porque ya tiene una atención.",
                )
                return redirect(detail_url)
            form = ReservationForm(request.POST, instance=reservation)
            formset = _expected_formset(request, reservation)
            if _forms_are_valid(form, formset):
                reservation = _save_reservation(form, formset)
                messages.success(request, f"Se actualizó la reserva de {reservation.client}.")
                return redirect(reservation_detail_url(reservation.pk, volver))
    else:
        form = ReservationForm(instance=reservation)
        formset = _expected_formset(request, reservation)
    selected, client_value = _selected_client(form)
    context = _page(
        f"Editar {reservation}",
        "Los cambios quedan en la reserva.",
        [
            {"label": "Reservas", "url": volver or _reservations_home()},
            {
                "label": str(reservation),
                "url": detail_url,
            },
            {"label": "Editar"},
        ],
    )
    context.update(
        {
            "form": form,
            "formset": formset or build_expected_formset(instance=reservation),
            "reservation": reservation,
            "selected_client": selected,
            "client_value": client_value,
            "cancel_url": detail_url,
        }
    )
    return render(request, "reservations/form.html", context)


@require_POST
def reservation_delete(request, pk):
    reservation = get_object_or_404(Reservation.objects.select_related("client"), pk=pk)
    if reservation.has_performed_services():
        messages.error(
            request,
            "No se puede eliminar esta reserva porque ya tiene una atención.",
        )
        return redirect("reservas:detalle", pk=reservation.pk)
    name = str(reservation.client)
    reservation.delete()
    messages.success(request, f"Se eliminó la reserva de {name}.")
    return redirect(_reservations_home())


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


@vary_on_headers("HX-Request")
@require_GET
def expected_row(request):
    try:
        index = int(request.GET.get("index", ""))
    except ValueError:
        return HttpResponseBadRequest("Índice inválido.")
    if index < 0 or index > 29:
        return HttpResponseBadRequest("Índice inválido.")
    formset = build_expected_formset(instance=Reservation(), extra=index + 1)
    form = formset.forms[index]
    return render(
        request,
        "reservations/partials/expected_row.html",
        {"form": form, "next_total": index + 1},
    )


@vary_on_headers("HX-Request")
@require_GET
def service_search(request):
    prefix = _service_prefix(request.GET.get("prefix"))
    if prefix is None:
        return HttpResponseBadRequest("Prefijo inválido.")
    query = (request.GET.get("servicio_q") or "").strip()
    services = Service.objects.none()
    if query:
        services = (
            Service.objects.filter(is_active=True)
            .filter(Q(code__icontains=query) | Q(name__icontains=query))
            .order_by("code", "pk")[:SEARCH_LIMIT]
        )
    return render(
        request,
        "reservations/partials/service_results.html",
        {"services": services, "query": query, "prefix": prefix},
    )


@vary_on_headers("HX-Request")
@require_GET
def service_select(request, pk):
    prefix = _service_prefix(request.GET.get("prefix"))
    if prefix is None:
        return HttpResponseBadRequest("Prefijo inválido.")
    service = get_object_or_404(Service, pk=pk, is_active=True)
    form = ExpectedServiceForm(
        prefix=prefix,
        initial={"service": service.pk, "quantity": 1},
    )
    return render(
        request,
        "reservations/partials/service_picker.html",
        {"form": form},
    )
