import re

from django import forms
from django.core.exceptions import ValidationError

from ui.forms import TablerModelForm

from .models import Client, SourceChoices

PHONE_FORMAT = "El teléfono tiene que tener el formato 09xxxxxxxx."
PHONE_DIGITS_RE = re.compile(r"^09\d{8}$")


def client_phone_digits(value):
    digits = re.sub(r"\D", "", value or "")
    if digits.startswith("595") and len(digits) == 12 and digits[3] == "9":
        digits = "0" + digits[3:]
    if PHONE_DIGITS_RE.fullmatch(digits):
        return digits
    return None


class ClientPhoneField(forms.CharField):
    def widget_attrs(self, widget):
        attrs = super().widget_attrs(widget)
        attrs["maxlength"] = "10"
        return attrs

    def prepare_value(self, value):
        digits = client_phone_digits(value)
        if digits is not None:
            return digits
        return value


class ClientForm(TablerModelForm):
    phone = ClientPhoneField(
        label="Teléfono",
        required=False,
        strip=False,
        max_length=30,
        help_text="Formato 09xxxxxxxx.",
        widget=forms.TextInput(
            attrs={
                "placeholder": "09xxxxxxxx",
                "inputmode": "numeric",
                "autocomplete": "tel",
                "maxlength": "10",
                "pattern": "[0-9]*",
                "data-phone-digits": "true",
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
        value = self.cleaned_data.get("phone") or ""
        if value == "":
            return ""
        if PHONE_DIGITS_RE.fullmatch(value):
            return value
        raise ValidationError(PHONE_FORMAT)

    def clean_referred_by(self):
        referred_by = self.cleaned_data.get("referred_by")
        if referred_by and self.instance.pk and referred_by.pk == self.instance.pk:
            raise ValidationError("Una clienta no puede estar referida por sí misma.")
        return referred_by
