from django import forms
from django.db.models import Q
from django.forms.models import BaseInlineFormSet, inlineformset_factory

from services.models import Service
from ui.forms import TablerModelForm

from .models import DEPOSIT_MESSAGE, QUANTITY_MESSAGE, ExpectedService, Reservation

INACTIVE_SERVICE = "Ese servicio no está activo."
SERVICE_REQUIRED = "Elegí un servicio."


class ReservationDateTimeInput(forms.DateTimeInput):
    input_type = "datetime-local"


DATETIME_FORMAT = "%Y-%m-%dT%H:%M"
DATETIME_INPUT_FORMATS = [DATETIME_FORMAT, "%Y-%m-%dT%H:%M:%S"]


class ReservationForm(TablerModelForm):
    deposit_gs = forms.IntegerField(
        label="Seña",
        required=False,
        min_value=0,
        error_messages={
            "invalid": "Indicá un importe válido.",
            "min_value": DEPOSIT_MESSAGE,
        },
        widget=forms.NumberInput(
            attrs={"min": 0, "step": 1, "inputmode": "numeric"},
        ),
        help_text="Opcional. Lo que la clienta ya dejó. Vacío equivale a cero.",
    )

    class Meta:
        model = Reservation
        fields = [
            "client",
            "scheduled_at",
            "status",
            "attended_at",
            "notes",
            "deposit_gs",
        ]
        widgets = {
            "client": forms.HiddenInput(),
            "notes": forms.Textarea(attrs={"rows": 4}),
            "scheduled_at": ReservationDateTimeInput(format=DATETIME_FORMAT),
            "attended_at": ReservationDateTimeInput(format=DATETIME_FORMAT),
        }
        error_messages = {
            "client": {
                "required": "Indicá la clienta.",
                "invalid_choice": "Elegí una clienta válida.",
            },
            "scheduled_at": {
                "required": "Indicá la fecha y hora.",
                "invalid": "Indicá una fecha y hora válidas.",
            },
            "status": {"invalid_choice": "Elegí un estado válido."},
            "attended_at": {"invalid": "Indicá una fecha y hora válidas."},
        }
        help_texts = {
            "attended_at": "Opcional. Cuándo se atendió a la clienta.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("scheduled_at", "attended_at"):
            field = self.fields[name]
            field.input_formats = DATETIME_INPUT_FORMATS
            field.widget.format = DATETIME_FORMAT
        if not self.is_bound and not self.instance.deposit_gs:
            self.initial["deposit_gs"] = None
            self.fields["deposit_gs"].initial = None

    def clean_deposit_gs(self):
        value = self.cleaned_data.get("deposit_gs")
        if value in (None, ""):
            return 0
        return value


class ExpectedServiceForm(TablerModelForm):
    class Meta:
        model = ExpectedService
        fields = ("service", "quantity")
        widgets = {
            "service": forms.HiddenInput(),
            "quantity": forms.NumberInput(
                attrs={"min": 1, "step": 1, "inputmode": "numeric"}
            ),
        }
        error_messages = {
            "service": {
                "required": SERVICE_REQUIRED,
                "invalid_choice": "Elegí un servicio válido.",
            },
            "quantity": {
                "required": "Indicá la cantidad.",
                "invalid": "Indicá una cantidad válida.",
                "min_value": QUANTITY_MESSAGE,
            },
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        services = Service.objects.filter(is_active=True)
        allowed = Q(is_active=True)
        if self.instance.pk and self.instance.service_id:
            allowed |= Q(pk=self.instance.service_id)
        posted = None
        if self.is_bound:
            posted = self.data.get(self.add_prefix("service"))
        elif self.initial.get("service"):
            posted = self.initial.get("service")
        if posted not in (None, "") and str(posted).isdigit():
            allowed |= Q(pk=int(posted))
        if allowed != Q(is_active=True):
            services = Service.objects.filter(allowed)
        self.fields["service"].queryset = services
        self.fields["service"].required = False
        self.fields["quantity"].required = False
        self.fields["quantity"].widget.attrs.pop("required", None)
        self.fields["quantity"].initial = 1
        if hasattr(self.fields["quantity"], "min_value"):
            self.fields["quantity"].min_value = 1
        self.selected_service = self._selected_service()
        self._errors = None

    def has_changed(self):
        if self.data.get(self.add_prefix("DELETE")):
            return True
        if not self.data.get(self.add_prefix("service")):
            return bool(self.instance.pk)
        return super().has_changed()

    def _selected_service(self):
        raw = self["service"].value()
        if raw in (None, ""):
            return None
        return self.fields["service"].queryset.filter(pk=raw).first()

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("DELETE"):
            return cleaned
        service = cleaned.get("service")
        quantity = cleaned.get("quantity")
        if service is None:
            if self.instance.pk:
                self.add_error("service", SERVICE_REQUIRED)
            return cleaned
        if quantity in (None, ""):
            cleaned["quantity"] = 1
            quantity = 1
        if quantity < 1:
            self.add_error("quantity", QUANTITY_MESSAGE)
        if not service.is_active and (
            not self.instance.pk or self.instance.service_id != service.pk
        ):
            self.add_error("service", INACTIVE_SERVICE)
        return cleaned


def build_expected_formset(data=None, instance=None, extra=None):
    if extra is None:
        extra = 0
    formset_class = inlineformset_factory(
        Reservation,
        ExpectedService,
        form=ExpectedServiceForm,
        formset=BaseInlineFormSet,
        extra=extra,
        can_delete=True,
        max_num=30,
        validate_max=True,
    )
    return formset_class(data, instance=instance, prefix="expected")
