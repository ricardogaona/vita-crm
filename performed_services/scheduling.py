from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone

from reservations.models import Reservation, StatusChoices

BUENOS_AIRES = ZoneInfo("America/Argentina/Buenos_Aires")
PERFORMED_AT_FORMATS = ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S")


def attention_day(value):
    if value is None:
        return None
    if timezone.is_naive(value):
        value = timezone.make_aware(value, BUENOS_AIRES)
    return value.astimezone(BUENOS_AIRES).date()


def parse_performed_at(raw):
    text = (raw or "").strip()
    if not text:
        return None
    for fmt in PERFORMED_AT_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return timezone.make_aware(parsed, BUENOS_AIRES)
    return None


def eligible_reservations(client, day, attention=None):
    if client is None or day is None:
        return Reservation.objects.none()
    start = datetime.combine(day, time.min, tzinfo=BUENOS_AIRES)
    end = start + timedelta(days=1)
    confirmed = Reservation.objects.filter(
        client=client,
        status=StatusChoices.CONFIRMED,
        scheduled_at__gte=start,
        scheduled_at__lt=end,
        performed_service__isnull=True,
    )
    if attention is not None and attention.pk and attention.reservation_id:
        own = Reservation.objects.filter(
            pk=attention.reservation_id,
            client_id=client.pk,
            scheduled_at__gte=start,
            scheduled_at__lt=end,
        )
        return (confirmed | own).distinct().order_by("scheduled_at", "pk")
    return confirmed.order_by("scheduled_at", "pk")
