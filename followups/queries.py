from datetime import datetime, time, timedelta

from django.conf import settings
from django.db.models import Exists, OuterRef, Subquery
from django.db.models.functions import TruncDate
from django.utils import timezone

from clients.models import Client
from performed_services.models import PerformedService
from reservations.models import Reservation, StatusChoices

from .models import Contacto

PENDIENTE = "pendiente"
CONTACTADA = "contactada"


def elegibles():
    """Clientas activas, con consentimiento, cuya última atención ya cumplió el plazo
    y sin reserva futura."""
    today = timezone.localdate()
    cutoff = today - timedelta(days=settings.FOLLOW_UP_DAYS)
    zone = timezone.get_current_timezone()
    latest = PerformedService.objects.filter(client=OuterRef("pk")).order_by(
        "-performed_at",
        "-pk",
    )
    future = Reservation.objects.filter(
        client=OuterRef("pk"),
        status=StatusChoices.CONFIRMED,
        scheduled_at__gte=datetime.combine(today, time.min, tzinfo=zone),
    )
    return (
        Client.objects.filter(is_active=True, marketing_consent=True)
        .annotate(
            latest_performed_at=Subquery(latest.values("performed_at")[:1]),
            latest_id=Subquery(latest.values("pk")[:1]),
        )
        .annotate(latest_on=TruncDate("latest_performed_at", tzinfo=zone))
        .filter(latest_on__lte=cutoff)
        .exclude(Exists(future))
        .annotate(
            contacto_at=Subquery(
                Contacto.objects.filter(performed_service_id=OuterRef("latest_id")).values(
                    "contacted_at"
                )[:1]
            ),
            contacto_username=Subquery(
                Contacto.objects.filter(performed_service_id=OuterRef("latest_id")).values(
                    "user__username"
                )[:1]
            ),
        )
        .order_by("latest_on", "last_name", "first_name", "pk")
    )


def por_estado(estado):
    """Elegibles del filtro: contactadas si el estado es ese, si no pendientes."""
    rows = elegibles()
    if estado == CONTACTADA:
        return rows.filter(contacto_at__isnull=False)
    return rows.filter(contacto_at__isnull=True)
