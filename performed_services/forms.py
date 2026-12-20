from django import forms
from django.db.models import Q
from django.forms.models import BaseInlineFormSet, inlineformset_factory
from django.urls import reverse
from django.utils import timezone

from clients.models import Client
from professionals.models import Professional
from reservations.models import Reservation, StatusChoices
from services.models import Service
from ui.forms import TablerModelForm

from .models import (
    PRICE_MESSAGE,
    QUANTITY_MESSAGE,
    PerformedService,
    PerformedServiceItem,
)
from .scheduling import BUENOS_AIRES, attention_day, eligible_reservations, parse_performed_at

RESERVATION_REQUIRED = "Indicá la reserva."
RESERVATION_TAKEN = "Esa reserva ya tiene una atención."
OTHER_CLIENT = "Esa reserva es de otra clienta."
OTHER_DAY = "Esa reserva es de otro día."
NOT_CONFIRMED = "Esa reserva no está confirmada."
FUTURE_DATE = "La fecha no puede ser posterior a hoy."
CLIENT_REQUIRED = "Indicá la clienta."
PROFESSIONAL_REQUIRED = "Indicá la profesional."
PERFORMED_AT_REQUIRED = "Indicá la fecha y hora de la atención."
INACTIVE_PROFESSIONAL = "Elegí una profesional activa."
INACTIVE_SERVICE = "Ese servicio no está activo."
SERVICE_REQUIRED = "Elegí un servicio."
ITEMS_REQUIRED = "Agregá al menos un servicio."

DATETIME_FORMAT = "%Y-%m-%dT%H:%M"
DATETIME_INPUT_FORMATS = [DATETIME_FORMAT, "%Y-%m-%dT%H:%M:%S"]


class PerformedServiceDateTimeInput(forms.DateTimeInput):
    input_type = "datetime-local"


class PerformedServiceForm(TablerModelForm):
    class Meta:
        model = PerformedService
        fields = (
            "reservation",
            "client",
            "professional",
            "performed_at",
            "notes",
            "additional_charge_gs",
            "additional_charge_description",
        )
        widgets = {
            "reservation": forms.HiddenInput(),
            "client": forms.HiddenInput(),
            "notes": forms.Textarea(attrs={"rows": 4}),
            "performed_at": PerformedServiceDateTimeInput(format=DATETIME_FORMAT),
            "additional_charge_description": forms.TextInput(),
        }
        error_messages = {
            "reservation": {"invalid_choice": "Elegí una reserva válida."},
            "client": {
                "required": CLIENT_REQUIRED,
                "invalid_choice": "Elegí una clienta válida.",
            },
            "professional": {
                "required": PROFESSIONAL_REQUIRED,
                "invalid_choice": "Elegí una profesional válida.",
            },
            "performed_at": {
                "required": PERFORMED_AT_REQUIRED,
                "invalid": "Indicá una fecha y hora válidas.",
            },
            "additional_charge_gs": {
                "required": "Indicá el cargo adicional.",
                "invalid": "Indicá un importe válido.",
                "min_value": PRICE_MESSAGE,
            },
        }
        help_texts = {
            "performed_at": "Fecha y hora en que se realizó la atención.",
            "additional_charge_gs": "Importe extra que no está en el catálogo. Empezá en 0 si no hay.",
            "additional_charge_description": "Por ejemplo, diseño personalizado.",
        }
        labels = {
            "additional_charge_gs": "Cargo adicional",
            "additional_charge_description": "Descripción del cargo",
        }

    def __init__(self, *args, locked_reservation=None, **kwargs):
        # El estilo del mixin valida el formulario durante super() y llama a clean().
        self.locked_reservation = locked_reservation
        self.show_professional = self._should_show_professional(kwargs.get("instance"))
        super().__init__(*args, **kwargs)
        performed_at = self.fields["performed_at"]
        performed_at.input_formats = DATETIME_INPUT_FORMATS
        performed_at.widget.format = DATETIME_FORMAT
        if self.locked_reservation is None:
            performed_at.widget.attrs.update(
                {
                    "hx-get": reverse("atenciones:reservas_opciones"),
                    "hx-trigger": "change",
                    "hx-target": "#attention-reservation-slot",
                    "hx-swap": "innerHTML",
                    "hx-include": "#id_client,#id_reservation,[name=atencion]",
                    "hx-disabled-elt": "#attention-save",
                    "hx-sync": "#attention-reservation-slot:replace",
                }
            )
        if not self.is_bound and not self.instance.pk:
            if self.locked_reservation is not None:
                when = timezone.localtime(
                    self.locked_reservation.scheduled_at,
                    BUENOS_AIRES,
                )
            else:
                when = timezone.localtime(timezone.now(), BUENOS_AIRES)
            when = when.replace(second=0, microsecond=0)
            performed_at.initial = when
            self.initial["performed_at"] = when
        if self.locked_reservation is not None:
            self.fields["client"].initial = self.locked_reservation.client_id
            self.initial["client"] = self.locked_reservation.client_id
            self.fields["reservation"].initial = self.locked_reservation.pk
            self.initial["reservation"] = self.locked_reservation.pk
        self.fields["additional_charge_gs"].initial = 0
        self.fields["client"].queryset = Client.objects.all()
        self.fields["reservation"].required = False
        self.fields["reservation"].queryset = Reservation.objects.all()
        self._configure_professional()
        client, day = self._client_and_day()
        attention = self.instance if self.instance.pk else None
        self.eligible_reservations = eligible_reservations(client, day, attention)
        self.selected_reservation = self._selected_reservation(self.eligible_reservations)
        # El estilo consulta los errores y valida antes de estos ajustes.
        self._errors = None

    @staticmethod
    def _should_show_professional(instance):
        active = Professional.objects.filter(is_active=True)
        count = active.count()
        if instance is not None and instance.pk:
            only_active_is_saved = (
                count == 1 and active.filter(pk=instance.professional_id).exists()
            )
            return not only_active_is_saved
        return count != 1

    def _configure_professional(self):
        active = Professional.objects.filter(is_active=True)
        count = active.count()
        current_id = self.instance.professional_id if self.instance.pk else None
        self.show_professional = self._should_show_professional(self.instance)
        professionals = active
        if current_id:
            professionals = Professional.objects.filter(Q(is_active=True) | Q(pk=current_id))
        field = self.fields["professional"]
        field.queryset = professionals
        field.empty_label = "Elegí una profesional"
        if not self.show_professional and count == 1:
            field.required = False
            field.widget = forms.HiddenInput()
            assigned = active.get().pk
            field.initial = assigned
            self.initial["professional"] = assigned

    def _client_and_day(self):
        if self.is_bound:
            raw_client = self.data.get("client")
            client = None
            if raw_client and str(raw_client).isdigit():
                client = Client.objects.filter(pk=int(raw_client)).first()
            performed = parse_performed_at(self.data.get("performed_at"))
            return client, attention_day(performed) if performed else None
        if self.instance.pk:
            return self.instance.client, attention_day(self.instance.performed_at)
        if self.locked_reservation is not None:
            return (
                self.locked_reservation.client,
                attention_day(self.locked_reservation.scheduled_at),
            )
        return None, None

    def _selected_reservation(self, eligible):
        if self.locked_reservation is not None:
            return self.locked_reservation
        if self.is_bound:
            raw = self.data.get("reservation")
            if raw and str(raw).isdigit():
                return eligible.filter(pk=int(raw)).first()
            return None
        if self.instance.pk and self.instance.reservation_id:
            current = eligible.filter(pk=self.instance.reservation_id).first()
            if current is not None:
                return current
        if eligible.count() == 1:
            return eligible.first()
        return None

    def clean(self):
        cleaned = super().clean()
        performed_at = cleaned.get("performed_at")
        today = timezone.now().astimezone(BUENOS_AIRES).date()
        if performed_at and attention_day(performed_at) > today:
            self.add_error("performed_at", FUTURE_DATE)
        if not self.show_professional:
            active = Professional.objects.filter(is_active=True)
            if active.count() == 1:
                cleaned["professional"] = active.get()
        professional = cleaned.get("professional")
        if not Professional.objects.filter(is_active=True).exists():
            self.add_error("professional", INACTIVE_PROFESSIONAL)
        elif professional and not professional.is_active:
            if not self.instance.pk or self.instance.professional_id != professional.pk:
                self.add_error("professional", INACTIVE_PROFESSIONAL)
        client = cleaned.get("client")
        reservation = cleaned.get("reservation")
        if self.locked_reservation is not None:
            reservation = self.locked_reservation
            client = self.locked_reservation.client
            cleaned["reservation"] = reservation
            cleaned["client"] = client
        day = attention_day(performed_at) if performed_at else None
        attention = self.instance if self.instance.pk else None
        if reservation is None:
            has_choice = (
                client is not None
                and day is not None
                and eligible_reservations(client, day, attention).exists()
            )
            if has_choice:
                self.add_error("reservation", RESERVATION_REQUIRED)
            return cleaned
        if client is not None and reservation.client_id != client.pk:
            self.add_error("reservation", OTHER_CLIENT)
        if performed_at is not None and attention_day(reservation.scheduled_at) != day:
            self.add_error("reservation", OTHER_DAY)
        own = bool(self.instance.pk and reservation.pk == self.instance.reservation_id)
        taken = PerformedService.objects.filter(reservation=reservation)
        if self.instance.pk:
            taken = taken.exclude(pk=self.instance.pk)
        if taken.exists():
            self.add_error("reservation", RESERVATION_TAKEN)
        elif reservation.status != StatusChoices.CONFIRMED and not own:
            self.add_error("reservation", NOT_CONFIRMED)
        if "reservation" not in self.errors:
            cleaned["client"] = reservation.client
        return cleaned

    def save(self, commit=True):
        instance = super().save(commit=False)
        reservation = self.cleaned_data.get("reservation")
        if reservation is not None:
            instance.reservation = reservation
            instance.client = reservation.client
        else:
            instance.reservation = None
            instance.client = self.cleaned_data["client"]
        professional = self.cleaned_data.get("professional")
        if professional is not None:
            instance.professional = professional
        if commit:
            instance.save()
        return instance


class PerformedServiceItemForm(TablerModelForm):
    class Meta:
        model = PerformedServiceItem
        fields = ("service", "unit_price_gs", "quantity")
        widgets = {
            "service": forms.HiddenInput(),
            "unit_price_gs": forms.NumberInput(
                attrs={
                    "min": 0,
                    "step": 1,
                    "inputmode": "numeric",
                    "readonly": True,
                    "data-unit-price": "true",
                }
            ),
            "quantity": forms.NumberInput(
                attrs={"min": 1, "step": 1, "inputmode": "numeric", "data-quantity": "true"}
            ),
        }
        error_messages = {
            "service": {
                "required": SERVICE_REQUIRED,
                "invalid_choice": "Elegí un servicio válido.",
            },
            "unit_price_gs": {
                "invalid": "Indicá un precio válido.",
                "min_value": PRICE_MESSAGE,
            },
            "quantity": {
                "required": "Indicá la cantidad.",
                "invalid": "Indicá una cantidad válida.",
                "min_value": QUANTITY_MESSAGE,
            },
        }
        help_texts = {
            "unit_price_gs": "Queda guardado aunque después cambie el catálogo.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        services = Service.objects.filter(is_active=True)
        kept_id = self._kept_service_id()
        if kept_id:
            services = Service.objects.filter(Q(is_active=True) | Q(pk=kept_id))
        self.fields["service"].queryset = services
        self.fields["quantity"].initial = 1
        self.fields["unit_price_gs"].required = False
        self.selected_service = self._selected_service()
        self._errors = None

    def _kept_service_id(self):
        if self.instance.pk and self.instance.service_id:
            return self.instance.service_id
        if self.is_bound:
            raw = self.data.get(self.add_prefix("service"))
        else:
            raw = self.initial.get("service")
        if raw not in (None, "") and str(raw).isdigit():
            return int(raw)
        return None

    def _selected_service(self):
        raw = self["service"].value()
        if raw in (None, ""):
            return None
        return self.fields["service"].queryset.filter(pk=raw).first()

    def clean(self):
        cleaned = super().clean()
        service = cleaned.get("service")
        if service is None:
            return cleaned
        if not service.is_active and (
            not self.instance.pk or self.instance.service_id != service.pk
        ):
            self.add_error("service", INACTIVE_SERVICE)
        price = cleaned.get("unit_price_gs")
        same_service = self.instance.pk and self.instance.service_id == service.pk
        service_changed = self.instance.pk and self.instance.service_id != service.pk
        if service_changed and price == self.instance.unit_price_gs:
            price = service.price_gs
        elif price is None and not same_service:
            price = service.price_gs
        elif price is None and same_service:
            price = self.instance.unit_price_gs
        if price is None:
            self.add_error("unit_price_gs", "Indicá el precio unitario.")
        else:
            cleaned["unit_price_gs"] = price
        return cleaned


class BasePerformedServiceItemFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(form.errors for form in self.forms):
            return
        kept = 0
        for form in self.forms:
            data = getattr(form, "cleaned_data", None)
            if not data or data.get("DELETE"):
                continue
            kept += 1
        if kept < 1:
            raise forms.ValidationError(ITEMS_REQUIRED)


def expected_item_initial(reservation):
    if reservation is None:
        return []
    return [
        {
            "service": item.service_id,
            "quantity": item.quantity,
            "unit_price_gs": item.service.price_gs,
        }
        for item in reservation.expected_services.select_related("service")
    ]


def build_item_formset(data=None, instance=None, extra=None, initial=None):
    initial = initial or None
    if extra is None:
        if data is not None or (instance and instance.pk):
            extra = 0
        elif initial:
            extra = len(initial)
        else:
            extra = 1
    formset_class = inlineformset_factory(
        PerformedService,
        PerformedServiceItem,
        form=PerformedServiceItemForm,
        formset=BasePerformedServiceItemFormSet,
        extra=extra,
        can_delete=True,
        max_num=30,
        validate_max=True,
    )
    return formset_class(data, instance=instance, initial=initial)
