import re

from django import forms
from django.core.exceptions import ValidationError

from ui.forms import TablerModelForm

from .models import Client, SourceChoices

PHONE_REQUIRED = "Indicá el teléfono."
PHONE_FORMAT = "El teléfono tiene que tener el formato (09XX) XXX-XXX."
PHONE_MASK_RE = re.compile(r"^\(09\d{2}\) \d{3}-\d{3}$")
PHONE_DIGITS_RE = re.compile(r"^09\d{8}$")


def client_phone_digits(value):
    digits = re.sub(r"\D", "", value or "")
    if digits.startswith("595") and len(digits) == 12 and digits[3] == "9":
        digits = "0" + digits[3:]
    if PHONE_DIGITS_RE.fullmatch(digits):
        return digits
    return None


def format_masked_phone(value):
    digits = client_phone_digits(value)
    if digits is None:
        return None
    return f"({digits[:4]}) {digits[4:7]}-{digits[7:]}"


class ClientPhoneField(forms.CharField):
    def prepare_value(self, value):
        formatted = format_masked_phone(value)
        if formatted is not None:
            return formatted
        return value


class ClientForm(TablerModelForm):
    phone = ClientPhoneField(
        label="Teléfono",
        required=True,
        max_length=30,
        error_messages={"required": PHONE_REQUIRED},
        help_text="Formato (09XX) XXX-XXX.",
        widget=forms.TextInput(
            attrs={
                "placeholder": "(09XX) XXX-XXX",
                "inputmode": "numeric",
                "autocomplete": "tel",
                "data-phone-mask": "true",
            }
        ),
    )

    class Meta:
        model = Client
        fields = [
            "first_name",
            "last_name",
            "phone",
            "source",
            "referred_by",
            "marketing_consent",
            "notes",
            "is_active",
        ]
        widgets = {
            "notes": forms.Textarea(attrs={"rows": 4}),
        }
        help_texts = {
            "referred_by": "Opcional. No puede ser ella misma.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        referred_by = self.fields["referred_by"]
        referred_by.queryset = Client.objects.all()
        if self.instance.pk:
            referred_by.queryset = referred_by.queryset.exclude(pk=self.instance.pk)
        referred_by.empty_label = "Sin referente"

        self.fields["source"].choices = [("", "Sin origen"), *SourceChoices.choices]

    def clean_phone(self):
        value = (self.cleaned_data.get("phone") or "").strip()
        if PHONE_MASK_RE.fullmatch(value) or PHONE_DIGITS_RE.fullmatch(value):
            return re.sub(r"\D", "", value)
        raise ValidationError(PHONE_FORMAT)

    def clean_referred_by(self):
        referred_by = self.cleaned_data.get("referred_by")
        if referred_by and self.instance.pk and referred_by.pk == self.instance.pk:
            raise ValidationError("Una clienta no puede estar referida por sí misma.")
        return referred_by
