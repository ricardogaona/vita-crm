import re
from datetime import datetime
from urllib.parse import quote

from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django.views.decorators.vary import vary_on_headers

from clients.forms import ClientForm
from clients.models import Client
from professionals.models import Professional
from reservations.models import Reservation, StatusChoices
from reservations.views import calendar_return_path, reservation_detail_url
from services.models import Service
from ui.lists import default_list_url, paginate

from .forms import (
    RESERVATION_TAKEN,
    PerformedServiceForm,
    PerformedServiceItemForm,
    build_item_formset,
    expected_item_initial,
)
from .models import PerformedService
from .scheduling import attention_day, eligible_reservations, parse_performed_at

SEARCH_LIMIT = 20
PREFIX_RE = re.compile(r"items-\d+")
CANNOT_ORIGINATE = "Esta reserva no puede originar una atención."


def _page(title, description, breadcrumbs):
    if breadcrumbs:
        breadcrumbs[-1].pop("url", None)
    return {
        "page_title": title,
        "page_description": description,
        "breadcrumbs": breadcrumbs,
    }


def _parse_date(raw):
    text = (raw or "").strip()
    if not text:
        return None, ""
    try:
        return datetime.strptime(text, "%Y-%m-%d").date(), text
    except ValueError:
        return None, ""


def _flag(value):
    return value in (True, "on", "true", "True", "1")


def _selected_client(form):
    value = form["client"].value()
    if not value:
        return None, ""
    client = Client.objects.filter(pk=value).first()
    return client, value


def _posted_client_id(data):
    raw = str(data.get("client") or "").strip()
    if raw.isdigit():
        return int(raw)
    return None


def _lookup_day(raw):
    if raw in (None, ""):
        return ""
    if hasattr(raw, "year"):
        day = attention_day(raw)
    else:
        performed = parse_performed_at(str(raw))
        day = attention_day(performed) if performed else None
    return day.isoformat() if day else ""


def _attention_from_request(raw):
    text = (raw or "").strip()
    if not text.isdigit():
        return None
    return PerformedService.objects.filter(pk=int(text)).first()


def _reservation_choice(eligible, selected_id=None, keep=False):
    if keep and selected_id and str(selected_id).isdigit():
        kept = eligible.filter(pk=int(selected_id)).first()
        if kept is not None:
            return kept
    if eligible.count() == 1:
        return eligible.first()
    return None


def _preview(form, formset):
    services_total = 0
    for item_form in formset.forms:
        if _flag(item_form["DELETE"].value()):
            continue
        try:
            price = int(item_form["unit_price_gs"].value() or 0)
            quantity = int(item_form["quantity"].value() or 0)
        except (TypeError, ValueError):
            continue
        if quantity < 0 or price < 0:
            continue
        services_total += price * quantity
    try:
        charge = int(form["additional_charge_gs"].value() or 0)
    except (TypeError, ValueError):
        charge = 0
    if charge < 0:
        charge = 0
    return services_total, services_total + charge


def _deposit_gs(reservation):
    if reservation is None:
        return None
    return reservation.deposit_gs or 0


def _amount_due(total, deposit):
    return max((total or 0) - (deposit or 0), 0)


def _form_context(form, formset, cancel_url):
    selected_client, client_value = _selected_client(form)
    services_subtotal, grand_total = _preview(form, formset)
    reservation = form.selected_reservation
    deposit_gs = _deposit_gs(reservation)
    return {
        "form": form,
        "formset": formset,
        "cancel_url": cancel_url,
        "show_professional": form.show_professional,
        "selected_client": selected_client,
        "client_value": client_value,
        "eligible_reservations": form.eligible_reservations,
        "selected_reservation": reservation,
        "reservation_errors": form["reservation"].errors,
        "lookup_client": selected_client.pk if selected_client else "",
        "lookup_day": _lookup_day(form["performed_at"].value()),
        "services_subtotal": services_subtotal,
        "grand_total": grand_total,
        "deposit_gs": deposit_gs,
        "show_deposit": bool(deposit_gs),
        "amount_due": _amount_due(grand_total, deposit_gs),
        "locked_reservation": form.locked_reservation,
        "preload_expected_services": not form.instance.pk,
    }


def _reopen_attended_reservation(reservation, marked_at):
    """Vuelve a Confirmada solo si esta atención la dejó Atendida."""
    if reservation is None or reservation.status != StatusChoices.ATTENDED:
        return
    if reservation.attended_at != marked_at:
        return
    reservation.status = StatusChoices.CONFIRMED
    reservation.attended_at = None
    reservation.save(update_fields=["status", "attended_at", "updated_at"])


def _save_attention(form, formset):
    with transaction.atomic():
        # La validación del formulario ya pisó la reserva en memoria.
        previous_id = None
        marked_at = None
        if form.instance.pk:
            stored = (
                PerformedService.objects.filter(pk=form.instance.pk)
                .values_list("reservation_id", "performed_at")
                .first()
            )
            if stored is not None:
                previous_id, marked_at = stored
        attention = form.save(commit=False)
        attention.save()
        formset.instance = attention
        formset.save()
        attention.recalculate_total()
        attention.save(update_fields=["total_price_gs", "updated_at"])
        if previous_id and previous_id != attention.reservation_id:
            previous = Reservation.objects.get(pk=previous_id)
            _reopen_attended_reservation(previous, marked_at)
        if attention.reservation_id:
            reservation = attention.reservation
            reservation.status = StatusChoices.ATTENDED
            reservation.attended_at = attention.performed_at
            reservation.save(update_fields=["status", "attended_at", "updated_at"])
        return attention


def _refresh_reservation_choices(form, request, attention):
    client_id = _posted_client_id(request.POST)
    client = Client.objects.filter(pk=client_id).first() if client_id else None
    performed = parse_performed_at(request.POST.get("performed_at"))
    day = attention_day(performed) if performed else None
    current = attention if attention.pk else None
    form.eligible_reservations = eligible_reservations(client, day, current)
    form.selected_reservation = None


def _bind_attention(request, attention, data=None, locked_reservation=None):
    posted = data if data is not None else request.POST
    Client.objects.lock_for_update(
        _posted_client_id(posted),
        attention.client_id if attention.pk else None,
    )
    form = PerformedServiceForm(
        posted,
        instance=attention,
        locked_reservation=locked_reservation,
    )
    formset = build_item_formset(posted, instance=attention)
    if form.is_valid() and formset.is_valid():
        try:
            return _save_attention(form, formset), form, formset
        except IntegrityError:
            form.add_error("reservation", RESERVATION_TAKEN)
            _refresh_reservation_choices(form, request, attention)
    return None, form, formset


@require_GET
def performed_service_list(request):
    query = request.GET.get("q", "").strip()
    professional_id = request.GET.get("profesional", "").strip()
    if not professional_id.isdigit():
        professional_id = ""
    start, desde = _parse_date(request.GET.get("desde", ""))
    end, hasta = _parse_date(request.GET.get("hasta", ""))
    attentions = (
        PerformedService.objects.select_related("client", "professional")
        .annotate(item_count=Count("items"))
        .for_client_search(query)
        .for_professional(professional_id)
        .between(start, end)
        .order_by("-performed_at", "-pk")
    )
    page_obj, response = paginate(request, attentions)
    if response is not None:
        return response
    context = _page(
        "Atenciones",
        "Listado de atenciones.",
        [{"label": "Atenciones"}],
    )
    context.update(
        {
            "query": query,
            "profesional": professional_id,
            "desde": desde,
            "hasta": hasta,
            "professionals": Professional.objects.all(),
            "page_obj": page_obj,
        }
    )
    return render(request, "performed_services/list.html", context)


@require_http_methods(["GET", "POST"])
def performed_service_create(request):
    attention = PerformedService()
    if request.method == "POST":
        with transaction.atomic():
            saved, form, formset = _bind_attention(request, attention)
            if saved is not None:
                messages.success(request, f"Se registró la atención de {saved.client}.")
                return redirect("atenciones:detalle", pk=saved.pk)
    else:
        form = PerformedServiceForm(instance=attention)
        formset = build_item_formset(instance=attention)
    context = _page(
        "Nueva atención",
        "Elegí la clienta, la profesional y los servicios.",
        [
            {"label": "Atenciones", "url": default_list_url("atenciones:lista")},
            {"label": "Nueva"},
        ],
    )
    context.update(_form_context(form, formset, default_list_url("atenciones:lista")))
    return render(request, "performed_services/form.html", context)


def _reservation_attention_return(request, reservation):
    volver = calendar_return_path(
        request.GET.get("volver") or request.POST.get("volver")
    )
    detail_url = reservation_detail_url(reservation.pk, volver)
    create_url = reverse(
        "atenciones:nueva_desde_reserva",
        kwargs={"pk": reservation.pk},
    )
    if volver:
        create_url = f"{create_url}?volver={quote(volver, safe='')}"
    return volver, detail_url, create_url


def _refuse_reservation_attention(request, detail_url):
    messages.error(request, CANNOT_ORIGINATE)
    return redirect(detail_url)


@require_http_methods(["GET", "POST"])
def performed_service_create_from_reservation(request, pk):
    reservation = get_object_or_404(
        Reservation.objects.select_related("client"),
        pk=pk,
    )
    volver, detail_url, create_url = _reservation_attention_return(request, reservation)
    attention = PerformedService()
    if request.method == "POST":
        with transaction.atomic():
            reservation = (
                Reservation.objects.select_for_update()
                .select_related("client")
                .get(pk=reservation.pk)
            )
            if not reservation.can_originate_attention():
                return _refuse_reservation_attention(request, detail_url)
            posted = request.POST.copy()
            posted["client"] = str(reservation.client_id)
            posted["reservation"] = str(reservation.pk)
            saved, form, formset = _bind_attention(
                request,
                attention,
                data=posted,
                locked_reservation=reservation,
            )
            if saved is not None:
                messages.success(request, f"Se registró la atención de {saved.client}.")
                return redirect("atenciones:detalle", pk=saved.pk)
            if not reservation.can_originate_attention():
                return _refuse_reservation_attention(request, detail_url)
    else:
        if not reservation.can_originate_attention():
            return _refuse_reservation_attention(request, detail_url)
        form = PerformedServiceForm(
            instance=attention,
            locked_reservation=reservation,
        )
        formset = build_item_formset(
            instance=attention,
            initial=expected_item_initial(reservation),
        )
    context = _page(
        "Nueva atención",
        "Registrá la atención de esta reserva.",
        [
            {
                "label": "Reservas",
                "url": volver or reverse("reservas:calendario"),
            },
            {"label": str(reservation), "url": detail_url},
            {"label": "Nueva atención"},
        ],
    )
    context.update(_form_context(form, formset, detail_url))
    context["create_url"] = create_url
    context["volver"] = volver or ""
    return render(request, "performed_services/form.html", context)


@require_GET
def performed_service_detail(request, pk):
    attention = get_object_or_404(
        PerformedService.objects.select_related(
            "client",
            "professional",
            "reservation",
            "reservation__client",
        ).prefetch_related("items__service"),
        pk=pk,
    )
    context = _page(
        str(attention),
        "Datos de la atención.",
        [
            {"label": "Atenciones", "url": default_list_url("atenciones:lista")},
            {"label": str(attention)},
        ],
    )
    context["attention"] = attention
    return render(request, "performed_services/detail.html", context)


@require_http_methods(["GET", "POST"])
def performed_service_edit(request, pk):
    attention = get_object_or_404(
        PerformedService.objects.select_related("client", "reservation", "professional"),
        pk=pk,
    )
    if request.method == "POST":
        with transaction.atomic():
            saved, form, formset = _bind_attention(request, attention)
            if saved is not None:
                messages.success(request, f"Se actualizó la atención de {saved.client}.")
                return redirect("atenciones:detalle", pk=saved.pk)
    else:
        form = PerformedServiceForm(instance=attention)
        formset = build_item_formset(instance=attention)
    context = _page(
        f"Editar {attention}",
        "Los cambios quedan en la atención y en sus servicios.",
        [
            {"label": "Atenciones", "url": default_list_url("atenciones:lista")},
            {
                "label": str(attention),
                "url": reverse("atenciones:detalle", kwargs={"pk": attention.pk}),
            },
            {"label": "Editar"},
        ],
    )
    context.update(
        _form_context(
            form,
            formset,
            reverse("atenciones:detalle", kwargs={"pk": attention.pk}),
        )
    )
    context["attention"] = attention
    return render(request, "performed_services/form.html", context)


@require_POST
def performed_service_delete(request, pk):
    attention = get_object_or_404(
        PerformedService.objects.select_related("client", "reservation"),
        pk=pk,
    )
    name = str(attention.client)
    with transaction.atomic():
        reservation = attention.reservation
        marked_at = attention.performed_at
        attention.delete()
        _reopen_attended_reservation(reservation, marked_at)
    messages.success(request, f"Se eliminó la atención de {name}.")
    return redirect(default_list_url("atenciones:lista"))


def _options_for_request(client, performed_raw, attention_raw, reservation_raw, keep):
    performed_at = parse_performed_at(performed_raw)
    day = attention_day(performed_at) if performed_at else None
    attention = _attention_from_request(attention_raw)
    eligible = eligible_reservations(client, day, attention)
    selected = _reservation_choice(eligible, reservation_raw, keep=keep)
    return {
        "eligible_reservations": eligible,
        "selected_reservation": selected,
        "reservation_errors": [],
        "lookup_client": client.pk if client is not None else "",
        "lookup_day": day.isoformat() if day else "",
        "preload_expected_services": attention is None,
    }


@vary_on_headers("HX-Request")
@require_GET
def client_search(request):
    query = (request.GET.get("client_q") or "").strip()
    clients = Client.objects.none()
    if query:
        clients = Client.objects.search(query).distinct()[:SEARCH_LIMIT]
    return render(
        request,
        "performed_services/partials/client_results.html",
        {"clients": clients, "query": query},
    )


@vary_on_headers("HX-Request")
@require_GET
def client_select(request, pk):
    client = get_object_or_404(Client, pk=pk)
    context = {
        "selected_client": client,
        "client_value": client.pk,
    }
    context.update(
        _options_for_request(
            client,
            request.GET.get("performed_at"),
            request.GET.get("atencion"),
            None,
            keep=False,
        )
    )
    return render(request, "performed_services/partials/client_selected.html", context)


@vary_on_headers("HX-Request")
@require_http_methods(["GET", "POST"])
def client_create_modal(request):
    form = ClientForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        client = form.save()
        context = {
            "selected_client": client,
            "client_value": client.pk,
            "oob": True,
        }
        context.update(
            _options_for_request(
                client,
                request.POST.get("performed_at"),
                request.POST.get("atencion"),
                None,
                keep=False,
            )
        )
        response = render(
            request,
            "performed_services/partials/client_created.html",
            context,
        )
        response["HX-Reswap"] = "none"
        response["HX-Trigger-After-Settle"] = "closeNewClientModal"
        return response
    return render(
        request,
        "reservations/partials/client_modal_form.html",
        {
            "form": form,
            "form_action": reverse("atenciones:clienta_nueva"),
            "hx_include": "#id_performed_at,[name=atencion]",
            "disable_save": True,
        },
    )


@vary_on_headers("HX-Request")
@require_GET
def reservation_options(request):
    raw_client = (request.GET.get("client") or "").strip()
    client = Client.objects.filter(pk=int(raw_client)).first() if raw_client.isdigit() else None
    keep = request.GET.get("conservar") in {"1", "on", "true", "True"}
    context = _options_for_request(
        client,
        request.GET.get("performed_at"),
        request.GET.get("atencion"),
        request.GET.get("reservation"),
        keep=keep,
    )
    return render(request, "performed_services/partials/reservation_field.html", context)


def _reservation_from_request(raw):
    text = (raw or "").strip()
    if not text.isdigit():
        return None
    return Reservation.objects.filter(pk=int(text)).first()


@vary_on_headers("HX-Request")
@require_GET
def expected_items(request):
    if _attention_from_request(request.GET.get("atencion")) is not None:
        return HttpResponse(status=204)
    reservation = _reservation_from_request(request.GET.get("reservation"))
    formset = build_item_formset(
        instance=PerformedService(),
        initial=expected_item_initial(reservation),
    )
    return render(
        request,
        "performed_services/partials/expected_items.html",
        {"formset": formset},
    )


@vary_on_headers("HX-Request")
@require_GET
def item_row(request):
    try:
        index = int(request.GET.get("index", ""))
    except ValueError:
        return HttpResponseBadRequest("Índice inválido.")
    if index < 0 or index > 29:
        return HttpResponseBadRequest("Índice inválido.")
    formset = build_item_formset(instance=PerformedService(), extra=index + 1)
    form = formset.forms[index]
    return render(
        request,
        "performed_services/partials/item_row.html",
        {"form": form, "next_total": index + 1},
    )


def _service_prefix(raw):
    prefix = raw or ""
    if not PREFIX_RE.fullmatch(prefix):
        return None
    return prefix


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
        "performed_services/partials/service_results.html",
        {"services": services, "query": query, "prefix": prefix},
    )


@vary_on_headers("HX-Request")
@require_GET
def service_select(request, pk):
    prefix = _service_prefix(request.GET.get("prefix"))
    if prefix is None:
        return HttpResponseBadRequest("Prefijo inválido.")
    service = get_object_or_404(Service, pk=pk, is_active=True)
    form = PerformedServiceItemForm(
        prefix=prefix,
        initial={"service": service.pk, "unit_price_gs": service.price_gs},
    )
    return render(
        request,
        "performed_services/partials/service_picker.html",
        {"form": form, "swap_price": True},
    )


@vary_on_headers("HX-Request")
@require_GET
def item_price(request):
    prefix = request.GET.get("prefix", "")
    if not PREFIX_RE.fullmatch(prefix):
        return HttpResponseBadRequest("Prefijo inválido.")
    service = Service.objects.filter(
        pk=request.GET.get(f"{prefix}-service"),
        is_active=True,
    ).first()
    form = PerformedServiceItemForm(
        prefix=prefix,
        initial={"unit_price_gs": service.price_gs if service else None},
    )
    return render(
        request,
        "performed_services/partials/unit_price.html",
        {"field": form["unit_price_gs"]},
    )
