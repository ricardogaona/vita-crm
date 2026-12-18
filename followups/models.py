from django.conf import settings
from django.db import models


class Contacto(models.Model):
    performed_service = models.OneToOneField(
        "performed_services.PerformedService",
        verbose_name="atención",
        on_delete=models.CASCADE,
        related_name="contacto",
    )
    contacted_at = models.DateTimeField("fecha del contacto")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="usuario",
        on_delete=models.PROTECT,
        related_name="contactos",
    )

    class Meta:
        verbose_name = "contacto"
        verbose_name_plural = "contactos"

    def __str__(self):
        return f"{self.performed_service} — {self.user}"
