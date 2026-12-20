from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import formats, timezone


DEPOSIT_MESSAGE = "La seña no puede ser negativa."
QUANTITY_MESSAGE = "La cantidad tiene que ser mayor que cero."


class StatusChoices(models.TextChoices):
    CONFIRMED = "confirmed", "Confirmada"
    ATTENDED = "attended", "Atendida"
    CANCELLED = "cancelled", "Cancelada"
    NO_SHOW = "no_show", "Ausente"


class ReservationQuerySet(models.QuerySet):
    def for_client_search(self, query):
        from clients.models import Client

        text = (query or "").strip()
        if not text:
            return self
        return self.filter(client__in=Client.objects.search(text))

    def by_status(self, status):
        if status in StatusChoices.values:
            return self.filter(status=status)
        return self

    def on_date(self, day):
        if day is None:
            return self
        return self.filter(scheduled_at__date=day)


class Reservation(models.Model):
    client = models.ForeignKey(
        "clients.Client",
        verbose_name="clienta",
        on_delete=models.PROTECT,
        related_name="reservations",
    )
    scheduled_at = models.DateTimeField("fecha programada")
    status = models.CharField(
        "estado",
        max_length=20,
        choices=StatusChoices,
        default=StatusChoices.CONFIRMED,
    )
    attended_at = models.DateTimeField("atendida el", null=True, blank=True)
    notes = models.TextField("observaciones", blank=True, default="")
    deposit_gs = models.PositiveBigIntegerField(
        "seña",
        default=0,
        blank=True,
        validators=[MinValueValidator(0, DEPOSIT_MESSAGE)],
    )
    created_at = models.DateTimeField("creada", auto_now_add=True)
    updated_at = models.DateTimeField("actualizada", auto_now=True)

    objects = ReservationQuerySet.as_manager()

    class Meta:
        verbose_name = "reserva"
        verbose_name_plural = "reservas"
        ordering = ["-scheduled_at", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status__in=StatusChoices.values),
                name="reservation_status_valid",
            ),
            models.CheckConstraint(
                condition=Q(deposit_gs__gte=0),
                name="reservation_deposit_non_negative",
                violation_error_message=DEPOSIT_MESSAGE,
            ),
        ]

    def __str__(self):
        if self.scheduled_at is None:
            return f"{self.client} — sin fecha"
        when = timezone.localtime(self.scheduled_at)
        return f"{self.client} — {formats.date_format(when, 'j/n/Y H:i')}"

    def save(self, *args, **kwargs):
        self.notes = (self.notes or "").strip()
        if self.deposit_gs in (None, ""):
            self.deposit_gs = 0
        super().save(*args, **kwargs)

    def has_performed_services(self):
        """True si esta reserva ya originó una atención."""
        if self.pk is None:
            return False
        from performed_services.models import PerformedService

        return PerformedService.objects.filter(reservation_id=self.pk).exists()

    def can_originate_attention(self):
        """True si la ficha puede abrir el alta de la atención de esta reserva."""
        if self.status != StatusChoices.CONFIRMED:
            return False
        if self.has_performed_services():
            return False
        day = timezone.localtime(self.scheduled_at).date()
        return day <= timezone.localdate()


class ExpectedService(models.Model):
    reservation = models.ForeignKey(
        Reservation,
        verbose_name="reserva",
        on_delete=models.CASCADE,
        related_name="expected_services",
    )
    service = models.ForeignKey(
        "services.Service",
        verbose_name="servicio",
        on_delete=models.PROTECT,
        related_name="reservation_expected_services",
    )
    quantity = models.PositiveIntegerField(
        "cantidad",
        default=1,
        validators=[MinValueValidator(1, QUANTITY_MESSAGE)],
    )

    class Meta:
        verbose_name = "servicio previsto"
        verbose_name_plural = "servicios previstos"
        ordering = ["pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gte=1),
                name="reservation_expected_service_quantity_at_least_one",
                violation_error_message=QUANTITY_MESSAGE,
            ),
        ]

    def __str__(self):
        return f"{self.service} × {self.quantity}"
