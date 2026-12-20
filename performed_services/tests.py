import time
from datetime import datetime, timedelta
from threading import Event, Thread
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models.deletion import ProtectedError
from django.test import Client as HttpClient
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from clients.models import Client
from clients.tests import form_html, input_values, option_values, selected_options
from professionals.models import Professional
from reservations.models import Reservation, StatusChoices
from services.models import Service

from .forms import ITEMS_REQUIRED, PerformedServiceForm, build_item_formset
from .models import CLIENT_MISMATCH, PerformedService, PerformedServiceItem

User = get_user_model()


def aware(year, month, day, hour, minute):
    return timezone.make_aware(datetime(year, month, day, hour, minute))


def make_client(**overrides):
    data = {"first_name": "Ana", "last_name": "Gomez"}
    data.update(overrides)
    return Client.objects.create(**data)


def make_professional(**overrides):
    data = {
        "first_name": "Lucia",
        "last_name": "Benitez",
        "identification_number": "4455667",
        "phone": "+595981100",
        "email": "lucia@example.com",
    }
    data.update(overrides)
    return Professional.objects.create(**data)


def make_service(**overrides):
    data = {
        "code": "GEL-001",
        "name": "Manicura",
        "price_gs": 70000,
        "duration_minutes": 60,
    }
    data.update(overrides)
    return Service.objects.create(**data)


def make_reservation(client, **overrides):
    data = {"client": client, "scheduled_at": aware(2026, 3, 15, 15, 0)}
    data.update(overrides)
    return Reservation.objects.create(**data)


def management(total, initial=0):
    return {
        "items-TOTAL_FORMS": str(total),
        "items-INITIAL_FORMS": str(initial),
        "items-MIN_NUM_FORMS": "0",
        "items-MAX_NUM_FORMS": "30",
    }


def item_data(index, service, price, quantity=1, item_id=""):
    prefix = f"items-{index}"
    return {
        f"{prefix}-id": str(item_id),
        f"{prefix}-service": str(service.pk),
        f"{prefix}-unit_price_gs": str(price),
        f"{prefix}-quantity": str(quantity),
    }


class PerformedServiceModelTests(TestCase):
    def setUp(self):
        self.client_record = make_client()
        self.other_client = make_client(first_name="Beatriz", last_name="Diaz")
        self.professional = make_professional()
        self.service = make_service()
        self.reservation = make_reservation(self.client_record)

    def test_client_comes_from_the_reservation(self):
        attention = PerformedService(
            client=self.other_client,
            reservation=self.reservation,
            professional=self.professional,
            performed_at=aware(2026, 3, 15, 16, 0),
        )
        with self.assertRaises(ValidationError) as caught:
            attention.full_clean()
        self.assertEqual(caught.exception.message_dict["client"], [CLIENT_MISMATCH])

        attention.client = self.client_record
        attention.full_clean()
        attention.save()
        attention.refresh_from_db()

        self.assertEqual(attention.client, self.client_record)
        self.assertEqual(attention.additional_charge_gs, 0)
        self.assertEqual(attention.total_price_gs, 0)
        self.assertTrue(self.reservation.has_performed_services())
        self.assertTrue(self.client_record.has_service_history())
        self.assertTrue(self.professional.has_service_history())

    def test_attention_without_reservation_keeps_the_chosen_client(self):
        attention = PerformedService(
            client=self.client_record,
            professional=self.professional,
            performed_at=aware(2026, 3, 20, 11, 0),
            notes="  mostrador  ",
        )
        attention.full_clean()
        attention.save()
        attention.refresh_from_db()

        self.assertIsNone(attention.reservation)
        self.assertEqual(attention.notes, "mostrador")
        self.assertTrue(self.client_record.has_service_history())

    def test_the_same_reservation_cannot_be_used_twice(self):
        PerformedService.objects.create(
            client=self.client_record,
            reservation=self.reservation,
            professional=self.professional,
            performed_at=aware(2026, 3, 15, 16, 0),
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PerformedService.objects.create(
                    client=self.client_record,
                    reservation=self.reservation,
                    professional=self.professional,
                    performed_at=aware(2026, 3, 15, 17, 0),
                )

    def test_total_uses_historical_prices_and_the_extra_charge(self):
        pedicure = make_service(code="PED-001", name="Pedicura", price_gs=90000)
        attention = PerformedService.objects.create(
            client=self.client_record,
            professional=self.professional,
            performed_at=aware(2026, 3, 15, 16, 0),
            additional_charge_gs=15000,
            additional_charge_description="Diseño personalizado",
        )
        PerformedServiceItem.objects.create(
            performed_service=attention,
            service=self.service,
            unit_price_gs=70000,
            quantity=1,
        )
        PerformedServiceItem.objects.create(
            performed_service=attention,
            service=pedicure,
            unit_price_gs=90000,
            quantity=1,
        )
        attention.refresh_from_db()

        self.service.price_gs = 120000
        self.service.save()
        attention.refresh_from_db()
        self.assertEqual(attention.items.get(service=self.service).unit_price_gs, 70000)
        self.assertEqual(attention.total_price_gs, 175000)
        self.assertTrue(self.service.has_performed_services())

    def test_changing_items_refreshes_the_total_in_the_same_transaction(self):
        attention = PerformedService.objects.create(
            client=self.client_record,
            professional=self.professional,
            performed_at=aware(2026, 3, 15, 16, 0),
        )
        item = PerformedServiceItem.objects.create(
            performed_service=attention,
            service=self.service,
            unit_price_gs=70000,
            quantity=2,
        )
        attention.refresh_from_db()
        self.assertEqual(attention.total_price_gs, 140000)

        item.quantity = 1
        item.save()
        attention.refresh_from_db()
        self.assertEqual(attention.total_price_gs, 70000)

        item.delete()
        attention.refresh_from_db()
        self.assertEqual(attention.total_price_gs, 0)

    def test_quantity_must_be_positive(self):
        attention = PerformedService.objects.create(
            client=self.client_record,
            professional=self.professional,
            performed_at=aware(2026, 3, 15, 16, 0),
        )
        item = PerformedServiceItem(
            performed_service=attention,
            service=self.service,
            unit_price_gs=70000,
            quantity=0,
        )
        with self.assertRaises(ValidationError):
            item.full_clean()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                PerformedServiceItem.objects.create(
                    performed_service=attention,
                    service=self.service,
                    unit_price_gs=70000,
                    quantity=0,
                )

    def test_deleting_an_attention_removes_items_and_keeps_masters(self):
        attention = PerformedService.objects.create(
            client=self.client_record,
            reservation=self.reservation,
            professional=self.professional,
            performed_at=aware(2026, 3, 15, 16, 0),
        )
        item = PerformedServiceItem.objects.create(
            performed_service=attention,
            service=self.service,
            unit_price_gs=70000,
            quantity=1,
        )
        attention.delete()

        self.assertFalse(PerformedServiceItem.objects.filter(pk=item.pk).exists())
        self.assertTrue(Client.objects.filter(pk=self.client_record.pk).exists())
        self.assertTrue(Reservation.objects.filter(pk=self.reservation.pk).exists())
        self.assertTrue(Professional.objects.filter(pk=self.professional.pk).exists())
        self.assertTrue(Service.objects.filter(pk=self.service.pk).exists())
        self.assertFalse(self.reservation.has_performed_services())

    def test_masters_with_history_cannot_be_deleted(self):
        attention = PerformedService.objects.create(
            client=self.other_client,
            professional=self.professional,
            performed_at=aware(2026, 3, 15, 16, 0),
        )
        PerformedServiceItem.objects.create(
            performed_service=attention,
            service=self.service,
            unit_price_gs=70000,
            quantity=1,
        )

        for record in (self.other_client, self.professional, self.service):
            with self.assertRaises(ProtectedError):
                record.delete()


class PerformedServiceFormTests(TestCase):
    def setUp(self):
        self.client_record = make_client()
        self.professional = make_professional()
        self.inactive_professional = make_professional(
            first_name="Ines",
            last_name="Ruiz",
            identification_number="7788990",
            email="ines@example.com",
            is_active=False,
        )
        self.service = make_service()
        self.inactive_service = make_service(
            code="OFF-001",
            name="Retirado",
            price_gs=10000,
            is_active=False,
        )
        self.reservation = make_reservation(
            self.client_record,
            status=StatusChoices.CONFIRMED,
        )

    def test_new_rows_hide_inactive_services_and_keep_historical_prices(self):
        formset = build_item_formset(instance=PerformedService())
        choices = [choice[0] for choice in formset.forms[0].fields["service"].choices]
        self.assertIn(self.service.pk, choices)
        self.assertNotIn(self.inactive_service.pk, choices)
        self.assertIsNone(formset.forms[0].selected_service)

        attention = PerformedService.objects.create(
            client=self.client_record,
            professional=self.professional,
            performed_at=aware(2026, 3, 20, 11, 0),
        )
        item = PerformedServiceItem.objects.create(
            performed_service=attention,
            service=self.inactive_service,
            unit_price_gs=10000,
            quantity=1,
        )
        self.inactive_service.price_gs = 50000
        self.inactive_service.save()
        bound = build_item_formset(instance=attention)
        row = bound.forms[0]
        choices = [choice[0] for choice in row.fields["service"].choices]
        self.assertIn(self.inactive_service.pk, choices)
        self.assertEqual(row.selected_service, self.inactive_service)
        self.assertEqual(row["unit_price_gs"].value(), item.unit_price_gs)

    def test_empty_item_list_is_rejected(self):
        attention = PerformedService()
        form = PerformedServiceForm(
            {
                "reservation": str(self.reservation.pk),
                "client": str(self.client_record.pk),
                "professional": str(self.professional.pk),
                "performed_at": "2026-03-15T16:00",
                "additional_charge_gs": "0",
                "additional_charge_description": "",
                "notes": "",
                **management(1),
            },
            instance=attention,
        )
        formset = build_item_formset(
            {
                **management(1),
                "items-0-id": "",
                "items-0-service": "",
                "items-0-unit_price_gs": "",
                "items-0-quantity": "1",
            },
            instance=attention,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(formset.is_valid())
        self.assertIn(ITEMS_REQUIRED, formset.non_form_errors())


class PerformedServiceViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("visitante", password="clave-segura")
        self.client.force_login(self.user)
        self.client_record = make_client(phone="+595981555", identification_number="1234567")
        self.other_client = make_client(first_name="Beatriz", last_name="Diaz")
        self.professional = make_professional()
        self.other_professional = make_professional(
            first_name="Marta",
            last_name="Ortiz",
            identification_number="1010101",
            email="marta@example.com",
        )
        self.manicure = make_service()
        self.pedicure = make_service(code="PED-001", name="Pedicura", price_gs=90000)
        self.reservation = make_reservation(self.client_record)

    def _confirm(self, reservation=None):
        reservation = reservation or self.reservation
        reservation.status = StatusChoices.CONFIRMED
        reservation.save(update_fields=["status", "updated_at"])
        return reservation

    def _payload(self, **overrides):
        data = {
            "reservation": str(self.reservation.pk),
            "client": str(self.client_record.pk),
            "professional": str(self.professional.pk),
            "performed_at": "2026-03-15T16:30",
            "notes": "Ventana",
            "additional_charge_gs": "15000",
            "additional_charge_description": "Diseño personalizado",
            **management(2),
            **item_data(0, self.manicure, 70000),
            **item_data(1, self.pedicure, 90000),
        }
        data.update(overrides)
        return data

    def test_create_with_reservation_saves_her_client_and_marks_it_attended(self):
        self._confirm()
        response = self.client.post(reverse("atenciones:nueva"), self._payload())
        attention = PerformedService.objects.get()
        self.reservation.refresh_from_db()

        self.assertRedirects(response, reverse("atenciones:detalle", kwargs={"pk": attention.pk}))
        self.assertEqual(attention.client, self.client_record)
        self.assertEqual(attention.reservation, self.reservation)
        self.assertEqual(attention.professional, self.professional)
        self.assertEqual(attention.notes, "Ventana")
        self.assertEqual(attention.additional_charge_gs, 15000)
        self.assertEqual(attention.additional_charge_description, "Diseño personalizado")
        self.assertEqual(attention.items.get(service=self.manicure).unit_price_gs, 70000)
        self.assertEqual(attention.total_price_gs, 175000)
        self.assertEqual(attention.items.count(), 2)
        self.assertEqual(self.reservation.status, StatusChoices.ATTENDED)
        self.assertEqual(
            timezone.localtime(self.reservation.attended_at),
            aware(2026, 3, 15, 16, 30),
        )
        detail = self.client.get(reverse("atenciones:detalle", kwargs={"pk": attention.pk}))
        self.assertContains(detail, "Reserva #")
        self.assertContains(detail, "Gs. 175.000")
        self.assertContains(detail, "Diseño personalizado")

    def test_create_without_reservation_uses_the_selected_client(self):
        response = self.client.post(
            reverse("atenciones:nueva"),
            self._payload(
                reservation="",
                client=str(self.other_client.pk),
                additional_charge_gs="0",
                additional_charge_description="",
            ),
        )
        attention = PerformedService.objects.get()

        self.assertRedirects(response, reverse("atenciones:detalle", kwargs={"pk": attention.pk}))
        self.assertIsNone(attention.reservation)
        self.assertEqual(attention.client, self.other_client)
        self.assertEqual(attention.total_price_gs, 160000)
        detail = self.client.get(reverse("atenciones:detalle", kwargs={"pk": attention.pk}))
        self.assertContains(detail, "Sin reserva")

    def test_create_page_starts_from_the_client_and_the_current_moment(self):
        frozen = aware(2026, 6, 1, 9, 5)
        with patch("performed_services.forms.timezone.now", return_value=frozen):
            response = self.client.get(reverse("atenciones:nueva"))
        html = response.content.decode()

        self.assertContains(response, "Elegí la clienta, la profesional y los servicios.")
        self.assertNotContains(response, "¿Tiene reserva?")
        self.assertNotContains(response, "+ Nueva clienta")
        idle_picker = html.split('id="attention-client-picker"', 1)[1]
        idle_picker = idle_picker.split('<template id="client-search-failure">', 1)[0]
        self.assertNotIn("+ Crear nueva clienta", idle_picker)
        self.assertNotContains(response, "Buscar reserva")
        self.assertNotContains(response, 'id="id_reservation_search"')
        self.assertContains(response, "2026-06-01T09:05")
        self.assertNotContains(response, 'name="reservation"')
        self.assertContains(response, '<select name="professional"')
        self.assertLess(html.index('id="id_client_search"'), html.index('id="id_performed_at"'))
        self.assertLess(html.index('id="id_performed_at"'), html.index('id="attention-reservation-slot"'))
        self.assertLess(html.index('id="attention-reservation-slot"'), html.index('name="professional"'))
        self.assertLess(html.index('name="professional"'), html.index('id="id_notes"'))
        self.assertLess(html.index('id="id_notes"'), html.index("Servicios realizados"))

    def test_edit_page_reflects_a_walk_in_and_keeps_the_historical_price(self):
        attention = PerformedService.objects.create(
            client=self.client_record,
            professional=self.professional,
            performed_at=aware(2026, 3, 20, 11, 0),
        )
        PerformedServiceItem.objects.create(
            performed_service=attention,
            service=self.manicure,
            unit_price_gs=70000,
            quantity=1,
        )
        self.manicure.price_gs = 120000
        self.manicure.save()

        response = self.client.get(reverse("atenciones:editar", kwargs={"pk": attention.pk}))

        self.assertContains(response, "Los cambios quedan en la atención y en sus servicios.")
        self.assertNotContains(response, "¿Tiene reserva?")
        self.assertNotContains(response, "+ Nueva clienta")
        self.assertNotContains(response, "Buscar reserva")
        self.assertContains(response, "2026-03-20T11:00")
        self.assertNotContains(response, 'name="reservation"')
        self.assertContains(response, 'value="70000"')
        self.assertNotContains(response, "120000")

    def test_a_reservation_cannot_be_saved_twice(self):
        self._confirm()
        self.client.post(reverse("atenciones:nueva"), self._payload())
        response = self.client.post(reverse("atenciones:nueva"), self._payload())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Esa reserva ya tiene una atención.")
        self.assertNotContains(response, "Esa reserva no está confirmada.")
        self.assertEqual(PerformedService.objects.count(), 1)

    def test_an_ineligible_reservation_is_not_replaced_on_save(self):
        self._confirm()
        remaining = self._confirm(
            make_reservation(
                self.client_record,
                scheduled_at=aware(2026, 3, 15, 9, 0),
                status=StatusChoices.CONFIRMED,
            )
        )
        self.reservation.status = StatusChoices.CANCELLED
        self.reservation.save(update_fields=["status", "updated_at"])

        response = self.client.post(reverse("atenciones:nueva"), self._payload())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Esa reserva no está confirmada.")
        self.assertContains(response, "Gomez, Ana")
        self.assertContains(response, "2026-03-15T16:30")
        self.assertContains(response, f'value="{self.professional.pk}" selected')
        self.assertContains(response, "Ventana")
        self.assertContains(response, "Diseño personalizado")
        self.assertContains(response, "GEL-001 — Manicura")
        self.assertContains(response, "PED-001 — Pedicura")
        self.assertContains(response, 'value="70000"')
        self.assertContains(response, 'value="90000"')
        self.assertContains(response, f"09:00 · RES-{remaining.pk:04d}")
        self.assertContains(response, 'value="" selected')
        self.assertNotContains(response, f'value="{remaining.pk}" selected')
        self.assertNotContains(response, f"RES-{self.reservation.pk:04d}")
        self.assertFalse(PerformedService.objects.exists())
        self.reservation.refresh_from_db()
        remaining.refresh_from_db()
        self.assertEqual(self.reservation.status, StatusChoices.CANCELLED)
        self.assertEqual(remaining.status, StatusChoices.CONFIRMED)

    def test_when_no_eligible_reservation_remains_the_next_save_omits_it(self):
        self._confirm()
        self.reservation.status = StatusChoices.CANCELLED
        self.reservation.save(update_fields=["status", "updated_at"])

        failed = self.client.post(reverse("atenciones:nueva"), self._payload())

        self.assertEqual(failed.status_code, 200)
        self.assertContains(failed, "Esa reserva no está confirmada.")
        self.assertNotContains(failed, 'name="reservation"')
        self.assertContains(failed, "Gomez, Ana")
        self.assertContains(failed, "Ventana")
        self.assertContains(failed, "GEL-001 — Manicura")
        self.assertFalse(PerformedService.objects.exists())

        saved = self.client.post(
            reverse("atenciones:nueva"),
            self._payload(reservation=""),
        )
        attention = PerformedService.objects.get()

        self.assertRedirects(saved, reverse("atenciones:detalle", kwargs={"pk": attention.pk}))
        self.assertIsNone(attention.reservation)
        self.assertEqual(attention.client, self.client_record)
        self.assertEqual(attention.notes, "Ventana")
        self.assertEqual(attention.professional, self.professional)
        self.assertEqual(attention.items.count(), 2)
        self.reservation.refresh_from_db()
        self.assertEqual(self.reservation.status, StatusChoices.CANCELLED)

    def test_invalid_items_do_not_leave_an_attention(self):
        self._confirm()
        response = self.client.post(
            reverse("atenciones:nueva"),
            self._payload(**item_data(0, self.manicure, 70000, quantity=0)),
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(PerformedService.objects.exists())
        self.assertFalse(PerformedServiceItem.objects.exists())

    def test_editing_items_updates_the_total(self):
        self.reservation.status = StatusChoices.CANCELLED
        self.reservation.save(update_fields=["status", "updated_at"])
        attention = PerformedService.objects.create(
            client=self.client_record,
            professional=self.professional,
            performed_at=aware(2026, 3, 15, 16, 30),
            additional_charge_gs=15000,
        )
        first = PerformedServiceItem.objects.create(
            performed_service=attention,
            service=self.manicure,
            unit_price_gs=70000,
            quantity=1,
        )
        second = PerformedServiceItem.objects.create(
            performed_service=attention,
            service=self.pedicure,
            unit_price_gs=90000,
            quantity=1,
        )
        response = self.client.post(
            reverse("atenciones:editar", kwargs={"pk": attention.pk}),
            {
                "reservation": "",
                "client": str(self.client_record.pk),
                "professional": str(self.professional.pk),
                "performed_at": "2026-03-15T16:30",
                "notes": "",
                "additional_charge_gs": "15000",
                "additional_charge_description": "",
                **management(2, initial=2),
                **item_data(0, self.manicure, 70000, item_id=first.pk),
                **item_data(1, self.pedicure, 90000, item_id=second.pk),
                "items-1-DELETE": "on",
            },
        )
        attention.refresh_from_db()

        self.assertRedirects(response, reverse("atenciones:detalle", kwargs={"pk": attention.pk}))
        self.assertFalse(PerformedServiceItem.objects.filter(pk=second.pk).exists())
        self.assertEqual(attention.total_price_gs, 85000)

    def test_list_filters_by_period_client_and_professional(self):
        PerformedService.objects.create(
            client=self.client_record,
            professional=self.professional,
            performed_at=aware(2026, 3, 15, 16, 0),
        )
        PerformedService.objects.create(
            client=self.other_client,
            professional=self.other_professional,
            performed_at=aware(2026, 4, 2, 10, 0),
        )

        by_period = self.client.get(
            reverse("atenciones:lista"),
            {"desde": "2026-03-01", "hasta": "2026-03-31"},
            follow=True,
        )
        self.assertContains(by_period, "Gomez, Ana")
        self.assertNotContains(by_period, "Diaz, Beatriz")

        by_client = self.client.get(
            reverse("atenciones:lista"),
            {"q": "981555"},
            follow=True,
        )
        self.assertContains(by_client, "Gomez, Ana")
        self.assertNotContains(by_client, "Diaz, Beatriz")

        by_professional = self.client.get(
            reverse("atenciones:lista"),
            {"profesional": str(self.other_professional.pk)},
            follow=True,
        )
        self.assertContains(by_professional, "Diaz, Beatriz")
        self.assertNotContains(by_professional, "Gomez, Ana")

    def test_delete_removes_the_attention_and_keeps_the_reservation(self):
        attention = PerformedService.objects.create(
            client=self.client_record,
            reservation=self.reservation,
            professional=self.professional,
            performed_at=aware(2026, 3, 15, 16, 0),
        )
        PerformedServiceItem.objects.create(
            performed_service=attention,
            service=self.manicure,
            unit_price_gs=70000,
            quantity=1,
        )
        response = self.client.post(
            reverse("atenciones:eliminar", kwargs={"pk": attention.pk})
        )

        self.assertRedirects(response, f"{reverse('atenciones:lista')}?page_size=10")
        self.assertFalse(PerformedService.objects.exists())
        self.assertFalse(PerformedServiceItem.objects.exists())
        self.assertTrue(Reservation.objects.filter(pk=self.reservation.pk).exists())
        self.reservation.refresh_from_db()
        self.assertEqual(self.reservation.status, StatusChoices.CONFIRMED)
        self.assertIsNone(self.reservation.attended_at)
        reservation_page = self.client.get(
            reverse("reservas:detalle", kwargs={"pk": self.reservation.pk})
        )
        self.assertContains(reservation_page, "Esta reserva todavía no tiene atención.")
        self.assertContains(reservation_page, "Crear atención")

    def test_deleting_the_attention_reopens_the_reservation_it_marked_attended(self):
        self._confirm()
        self.client.post(reverse("atenciones:nueva"), self._payload())
        attention = PerformedService.objects.get()
        self.reservation.refresh_from_db()
        self.assertEqual(self.reservation.status, StatusChoices.ATTENDED)

        response = self.client.post(
            reverse("atenciones:eliminar", kwargs={"pk": attention.pk})
        )
        self.reservation.refresh_from_db()

        self.assertRedirects(response, f"{reverse('atenciones:lista')}?page_size=10")
        self.assertFalse(PerformedService.objects.exists())
        self.assertEqual(self.reservation.status, StatusChoices.CONFIRMED)
        self.assertIsNone(self.reservation.attended_at)
        detail = self.client.get(
            reverse("reservas:detalle", kwargs={"pk": self.reservation.pk})
        )
        self.assertContains(detail, "Confirmada")
        self.assertNotContains(detail, "16:30")

    def test_deleting_the_attention_keeps_a_reservation_marked_attended_by_hand(self):
        self.reservation.status = StatusChoices.ATTENDED
        self.reservation.attended_at = aware(2026, 3, 15, 10, 0)
        self.reservation.save(update_fields=["status", "attended_at", "updated_at"])
        attention = PerformedService.objects.create(
            client=self.client_record,
            reservation=self.reservation,
            professional=self.professional,
            performed_at=aware(2026, 3, 15, 16, 0),
        )

        response = self.client.post(
            reverse("atenciones:eliminar", kwargs={"pk": attention.pk})
        )
        self.reservation.refresh_from_db()

        self.assertRedirects(response, f"{reverse('atenciones:lista')}?page_size=10")
        self.assertFalse(PerformedService.objects.exists())
        self.assertEqual(self.reservation.status, StatusChoices.ATTENDED)
        self.assertEqual(
            timezone.localtime(self.reservation.attended_at),
            aware(2026, 3, 15, 10, 0),
        )

    def test_reservation_detail_links_the_attention(self):
        attention = PerformedService.objects.create(
            client=self.client_record,
            reservation=self.reservation,
            professional=self.professional,
            performed_at=aware(2026, 3, 15, 16, 0),
        )
        response = self.client.get(
            reverse("reservas:detalle", kwargs={"pk": self.reservation.pk})
        )

        self.assertContains(response, reverse("atenciones:detalle", kwargs={"pk": attention.pk}))
        self.assertNotContains(response, "Eliminar")

    def test_price_endpoint_copies_the_catalog_price(self):
        response = self.client.get(
            reverse("atenciones:precio_item"),
            {"prefix": "items-0", "items-0-service": str(self.manicure.pk)},
        )

        self.assertContains(response, 'name="items-0-unit_price_gs"')
        self.assertContains(response, 'value="70000"')
        self.assertNotContains(response, "<!DOCTYPE html>")

    def test_client_search_lists_each_client_once_and_can_create_another(self):
        self.client_record.email = "ana@example.com"
        self.client_record.save()
        make_reservation(self.client_record, scheduled_at=aware(2026, 3, 16, 9, 0))
        make_client(first_name="Carla", last_name="Lopez")

        for query in ("Ana", "Gomez", "Ana Gomez", "981555", "1234567", "ana@example.com"):
            response = self.client.get(
                reverse("atenciones:clientas_buscar"),
                {"client_q": query},
            )
            self.assertContains(response, "Gomez, Ana", count=1)
            self.assertContains(response, "1234567")
            self.assertContains(response, "+595981555")
            self.assertNotContains(response, "Lopez, Carla")
            self.assertNotContains(response, f"RES-{self.reservation.pk:04d}")
            self.assertNotContains(response, "<!DOCTYPE html>")
            html = response.content.decode()
            self.assertLess(html.index("Gomez, Ana"), html.index("+ Crear nueva clienta"))

        empty = self.client.get(reverse("atenciones:clientas_buscar"), {"client_q": ""})
        self.assertNotContains(empty, "+ Crear nueva clienta")
        self.assertNotContains(empty, "Gomez, Ana")

        no_match = self.client.get(
            reverse("atenciones:clientas_buscar"),
            {"client_q": "no-existe"},
        )
        self.assertContains(no_match, "+ Crear nueva clienta")
        self.assertNotContains(no_match, "Gomez, Ana")

    def test_new_client_form_opens_empty_and_selects_her_only_after_save(self):
        opened = self.client.get(reverse("atenciones:clienta_nueva"))
        self.assertContains(opened, 'name="first_name"')
        self.assertContains(opened, "Cancelar")
        self.assertContains(opened, 'data-bs-dismiss="modal"')
        self.assertNotContains(opened, 'value="Gomez"')
        self.assertContains(opened, reverse("atenciones:clienta_nueva"))

        failed = self.client.post(
            reverse("atenciones:clienta_nueva"),
            {"first_name": "   ", "last_name": "Lopez", "phone": "+595981"},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(failed.status_code, 200)
        self.assertNotIn("HX-Trigger-After-Settle", failed.headers)
        self.assertNotContains(failed, "hx-swap-oob")
        self.assertContains(failed, 'id="id_first_name-error"')
        self.assertContains(failed, 'id="id_phone-error"')
        self.assertNotContains(failed, 'id="attention-form"')
        self.assertNotContains(failed, "Servicios realizados")
        self.assertFalse(Client.objects.filter(last_name="Lopez").exists())

        created = self.client.post(
            reverse("atenciones:clienta_nueva"),
            {
                "first_name": "Carla",
                "last_name": "Lopez",
                "phone": "0981123456",
            },
            HTTP_HX_REQUEST="true",
        )
        client = Client.objects.get(first_name="Carla", last_name="Lopez")
        self.assertEqual(created.headers["HX-Trigger-After-Settle"], "closeNewClientModal")
        self.assertEqual(created.headers["HX-Reswap"], "none")
        self.assertContains(created, 'id="attention-client-picker"')
        self.assertContains(created, 'value="Lopez, Carla"')
        self.assertContains(created, f'value="{client.pk}"')
        self.assertContains(created, 'id="attention-reservation-slot"')
        self.assertNotContains(created, 'name="reservation"')
        self.assertNotContains(created, 'name="notes"')
        self.assertNotContains(created, "+ Nueva clienta")
        self.assertFalse(Reservation.objects.filter(client=client).exists())

    def test_one_eligible_reservation_comes_selected(self):
        only = make_reservation(
            self.other_client,
            scheduled_at=aware(2026, 3, 15, 9, 30),
            status=StatusChoices.CONFIRMED,
        )
        response = self.client.get(
            reverse("atenciones:clienta_seleccionar", kwargs={"pk": self.other_client.pk}),
            {"performed_at": "2026-03-15T16:30"},
        )
        code = f"09:30 · RES-{only.pk:04d}"

        self.assertContains(response, f'value="{only.pk}" selected')
        self.assertContains(response, code)
        self.assertNotContains(response, 'value=""')
        self.assertNotContains(response, "Buscar reserva")
        self.assertNotContains(response, "Sin reserva")
        self.assertNotContains(response, 'name="notes"')
        self.assertNotContains(response, "<!DOCTYPE html>")

    def test_several_eligible_reservations_start_unselected_and_ordered(self):
        early = make_reservation(
            self.other_client,
            scheduled_at=aware(2026, 3, 15, 9, 0),
            status=StatusChoices.CONFIRMED,
        )
        late = make_reservation(
            self.other_client,
            scheduled_at=aware(2026, 3, 15, 18, 0),
            status=StatusChoices.CONFIRMED,
        )
        response = self.client.get(
            reverse("atenciones:clienta_seleccionar", kwargs={"pk": self.other_client.pk}),
            {"performed_at": "2026-03-15T16:30"},
        )
        html = response.content.decode()

        self.assertContains(response, 'value="" selected')
        self.assertContains(response, "Elegí una reserva")
        self.assertContains(response, f"09:00 · RES-{early.pk:04d}")
        self.assertContains(response, f"18:00 · RES-{late.pk:04d}")
        self.assertLess(html.index("09:00 · RES-"), html.index("18:00 · RES-"))
        self.assertNotContains(response, "Sin reserva")
        self.assertNotContains(response, 'id="id_reservation_search"')

    def test_a_day_without_eligible_reservations_hides_the_field(self):
        self._confirm()
        response = self.client.get(
            reverse("atenciones:clienta_seleccionar", kwargs={"pk": self.client_record.pk}),
            {"performed_at": "2026-03-16T11:00"},
        )

        self.assertContains(response, "Gomez, Ana")
        self.assertNotContains(response, 'name="reservation"')
        self.assertNotContains(response, f"RES-{self.reservation.pk:04d}")

    def test_changing_the_day_drops_the_reservation_and_the_hour_keeps_it(self):
        early = self._confirm(
            make_reservation(
                self.client_record,
                scheduled_at=aware(2026, 3, 15, 9, 0),
                status=StatusChoices.CONFIRMED,
            )
        )
        self._confirm()
        next_day = self._confirm(
            make_reservation(
                self.client_record,
                scheduled_at=aware(2026, 3, 16, 11, 0),
                status=StatusChoices.CONFIRMED,
            )
        )
        kept = self.client.get(
            reverse("atenciones:reservas_opciones"),
            {
                "client": str(self.client_record.pk),
                "performed_at": "2026-03-15T18:45",
                "reservation": str(early.pk),
                "conservar": "1",
            },
        )
        self.assertContains(kept, f'value="{early.pk}" selected')

        moved = self.client.get(
            reverse("atenciones:reservas_opciones"),
            {
                "client": str(self.client_record.pk),
                "performed_at": "2026-03-16T18:45",
                "reservation": str(early.pk),
            },
        )
        self.assertContains(moved, f'value="{next_day.pk}" selected')
        self.assertNotContains(moved, f"RES-{early.pk:04d}")

    def test_changing_the_client_queries_her_reservations_only(self):
        self._confirm()
        morning = make_reservation(
            self.other_client,
            scheduled_at=aware(2026, 3, 15, 9, 0),
            status=StatusChoices.CONFIRMED,
        )
        afternoon = make_reservation(
            self.other_client,
            scheduled_at=aware(2026, 3, 15, 18, 0),
            status=StatusChoices.CONFIRMED,
        )
        response = self.client.get(
            reverse("atenciones:clienta_seleccionar", kwargs={"pk": self.other_client.pk}),
            {"performed_at": "2026-03-15T16:30"},
        )

        self.assertContains(response, "Diaz, Beatriz")
        self.assertContains(response, f'value="{self.other_client.pk}"')
        self.assertContains(response, f"09:00 · RES-{morning.pk:04d}")
        self.assertContains(response, f"18:00 · RES-{afternoon.pk:04d}")
        self.assertNotContains(response, f"RES-{self.reservation.pk:04d}")
        self.assertNotContains(response, 'name="notes"')
        self.assertNotContains(response, 'name="professional"')
        self.assertNotContains(response, 'name="items-0-service"')

    def test_edit_keeps_this_attention_reservation_even_when_attended(self):
        self._confirm()
        self.client.post(reverse("atenciones:nueva"), self._payload())
        attention = PerformedService.objects.get()
        other = make_reservation(
            self.client_record,
            scheduled_at=aware(2026, 3, 15, 9, 0),
            status=StatusChoices.CONFIRMED,
        )
        self.reservation.refresh_from_db()
        self.assertEqual(self.reservation.status, StatusChoices.ATTENDED)

        page = self.client.get(reverse("atenciones:editar", kwargs={"pk": attention.pk}))
        self.assertContains(page, f'value="{self.reservation.pk}" selected')
        self.assertContains(page, f"RES-{other.pk:04d}")

        updated = self.client.post(
            reverse("atenciones:editar", kwargs={"pk": attention.pk}),
            self._payload(
                notes="Cambio",
                **management(2, initial=2),
                **item_data(0, self.manicure, 70000, item_id=attention.items.get(service=self.manicure).pk),
                **item_data(1, self.pedicure, 90000, item_id=attention.items.get(service=self.pedicure).pk),
            ),
        )
        attention.refresh_from_db()
        self.reservation.refresh_from_db()
        self.assertRedirects(updated, reverse("atenciones:detalle", kwargs={"pk": attention.pk}))
        self.assertEqual(attention.notes, "Cambio")
        self.assertEqual(attention.reservation, self.reservation)
        self.assertEqual(self.reservation.status, StatusChoices.ATTENDED)

    def test_choosing_another_reservation_reopens_the_previous_one(self):
        self._confirm()
        self.client.post(reverse("atenciones:nueva"), self._payload())
        attention = PerformedService.objects.get()
        other = make_reservation(
            self.client_record,
            scheduled_at=aware(2026, 3, 15, 9, 0),
            status=StatusChoices.CONFIRMED,
        )
        items = list(attention.items.order_by("pk"))

        response = self.client.post(
            reverse("atenciones:editar", kwargs={"pk": attention.pk}),
            self._payload(
                reservation=str(other.pk),
                **management(2, initial=2),
                **item_data(0, self.manicure, 70000, item_id=items[0].pk),
                **item_data(1, self.pedicure, 90000, item_id=items[1].pk),
            ),
        )
        attention.refresh_from_db()
        self.reservation.refresh_from_db()
        other.refresh_from_db()

        self.assertRedirects(response, reverse("atenciones:detalle", kwargs={"pk": attention.pk}))
        self.assertEqual(attention.reservation, other)
        self.assertEqual(self.reservation.status, StatusChoices.CONFIRMED)
        self.assertIsNone(self.reservation.attended_at)
        self.assertEqual(other.status, StatusChoices.ATTENDED)
        self.assertEqual(timezone.localtime(other.attended_at), aware(2026, 3, 15, 16, 30))

    def test_unlinking_the_reservation_reopens_it(self):
        self._confirm()
        self.client.post(reverse("atenciones:nueva"), self._payload())
        attention = PerformedService.objects.get()
        items = list(attention.items.order_by("pk"))

        response = self.client.post(
            reverse("atenciones:editar", kwargs={"pk": attention.pk}),
            self._payload(
                reservation="",
                performed_at="2026-03-10T11:00",
                **management(2, initial=2),
                **item_data(0, self.manicure, 70000, item_id=items[0].pk),
                **item_data(1, self.pedicure, 90000, item_id=items[1].pk),
            ),
        )
        attention.refresh_from_db()
        self.reservation.refresh_from_db()

        self.assertRedirects(response, reverse("atenciones:detalle", kwargs={"pk": attention.pk}))
        self.assertIsNone(attention.reservation)
        self.assertEqual(attention.client, self.client_record)
        self.assertEqual(self.reservation.status, StatusChoices.CONFIRMED)
        self.assertIsNone(self.reservation.attended_at)
        detail = self.client.get(reverse("atenciones:detalle", kwargs={"pk": attention.pk}))
        self.assertContains(detail, "Sin reserva")

    def test_a_failed_save_leaves_the_previous_reservation_attended(self):
        self._confirm()
        self.client.post(reverse("atenciones:nueva"), self._payload())
        attention = PerformedService.objects.get()
        self.reservation.refresh_from_db()
        attended_at = self.reservation.attended_at
        other = make_reservation(
            self.client_record,
            scheduled_at=aware(2026, 3, 15, 9, 0),
            status=StatusChoices.CONFIRMED,
        )
        items = list(attention.items.order_by("pk"))

        response = self.client.post(
            reverse("atenciones:editar", kwargs={"pk": attention.pk}),
            self._payload(
                reservation=str(other.pk),
                **management(2, initial=2),
                **item_data(0, self.manicure, 70000, quantity=0, item_id=items[0].pk),
                **item_data(1, self.pedicure, 90000, item_id=items[1].pk),
            ),
        )
        attention.refresh_from_db()
        self.reservation.refresh_from_db()
        other.refresh_from_db()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(attention.reservation, self.reservation)
        self.assertEqual(self.reservation.status, StatusChoices.ATTENDED)
        self.assertEqual(self.reservation.attended_at, attended_at)
        self.assertEqual(other.status, StatusChoices.CONFIRMED)
        self.assertIsNone(other.attended_at)

    def test_a_future_date_is_rejected(self):
        tomorrow = timezone.localdate() + timedelta(days=1)
        response = self.client.post(
            reverse("atenciones:nueva"),
            self._payload(
                reservation="",
                client=str(self.other_client.pk),
                performed_at=f"{tomorrow.isoformat()}T10:00",
            ),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "La fecha no puede ser posterior a hoy.")
        self.assertFalse(PerformedService.objects.exists())

    def test_the_server_rejects_an_invalid_save(self):
        self._confirm()
        invalid_client = self.client.post(
            reverse("atenciones:nueva"),
            self._payload(client="999999", reservation=""),
        )
        self.assertEqual(invalid_client.status_code, 200)
        self.assertContains(invalid_client, "Elegí una clienta válida.")
        self.assertFalse(PerformedService.objects.exists())

        other_client = self.client.post(
            reverse("atenciones:nueva"),
            self._payload(client=str(self.other_client.pk)),
        )
        self.assertContains(other_client, "Esa reserva es de otra clienta.")
        self.assertFalse(PerformedService.objects.exists())

        other_day = self.client.post(
            reverse("atenciones:nueva"),
            self._payload(performed_at="2026-03-16T16:30"),
        )
        self.assertContains(other_day, "Esa reserva es de otro día.")
        self.assertFalse(PerformedService.objects.exists())

        self.reservation.status = StatusChoices.CANCELLED
        self.reservation.save(update_fields=["status", "updated_at"])
        pending = self.client.post(reverse("atenciones:nueva"), self._payload())
        self.assertContains(pending, "Esa reserva no está confirmada.")
        self.assertFalse(PerformedService.objects.exists())

        self._confirm()
        missing = self.client.post(
            reverse("atenciones:nueva"),
            self._payload(reservation=""),
        )
        self.assertContains(missing, "Indicá la reserva.")
        self.assertFalse(PerformedService.objects.exists())

    def test_one_active_professional_is_assigned_without_asking(self):
        self.other_professional.is_active = False
        self.other_professional.save()
        page = self.client.get(reverse("atenciones:nueva"))
        self.assertContains(page, 'type="hidden" name="professional"')
        self.assertContains(page, f'value="{self.professional.pk}"')
        self.assertNotContains(page, '<select name="professional"')

        data = self._payload(reservation="", client=str(self.other_client.pk))
        data.pop("professional")
        response = self.client.post(reverse("atenciones:nueva"), data)
        attention = PerformedService.objects.get()
        self.assertRedirects(response, reverse("atenciones:detalle", kwargs={"pk": attention.pk}))
        self.assertEqual(attention.professional, self.professional)

    def test_no_active_professional_shows_the_field_and_rejects_the_save(self):
        self.professional.is_active = False
        self.professional.save()
        self.other_professional.is_active = False
        self.other_professional.save()
        page = self.client.get(reverse("atenciones:nueva"))
        self.assertContains(page, '<select name="professional"')

        response = self.client.post(
            reverse("atenciones:nueva"),
            self._payload(reservation="", client=str(self.other_client.pk)),
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(PerformedService.objects.exists())

    def test_edit_hides_the_professional_only_when_she_is_the_only_active_one(self):
        self.other_professional.is_active = False
        self.other_professional.save()
        attention = PerformedService.objects.create(
            client=self.client_record,
            professional=self.professional,
            performed_at=aware(2026, 3, 20, 11, 0),
        )
        hidden = self.client.get(reverse("atenciones:editar", kwargs={"pk": attention.pk}))
        self.assertContains(hidden, 'type="hidden" name="professional"')
        self.assertNotContains(hidden, '<select name="professional"')

        self.professional.is_active = False
        self.professional.save()
        self.other_professional.is_active = True
        self.other_professional.save()
        shown = self.client.get(reverse("atenciones:editar", kwargs={"pk": attention.pk}))
        self.assertContains(shown, '<select name="professional"')
        self.assertContains(shown, "Benitez, Lucia")
        self.assertContains(shown, "Ortiz, Marta")

    def test_edit_without_an_active_professional_shows_the_field_and_rejects_the_save(self):
        self.professional.is_active = False
        self.professional.save()
        self.other_professional.is_active = False
        self.other_professional.save()
        attention = PerformedService.objects.create(
            client=self.other_client,
            professional=self.professional,
            performed_at=aware(2026, 3, 20, 11, 0),
        )
        item = PerformedServiceItem.objects.create(
            performed_service=attention,
            service=self.manicure,
            unit_price_gs=70000,
            quantity=1,
        )
        page = self.client.get(reverse("atenciones:editar", kwargs={"pk": attention.pk}))
        self.assertContains(page, '<select name="professional"')

        response = self.client.post(
            reverse("atenciones:editar", kwargs={"pk": attention.pk}),
            {
                "reservation": "",
                "client": str(self.other_client.pk),
                "professional": str(self.professional.pk),
                "performed_at": "2026-03-20T11:00",
                "notes": "Cambio",
                "additional_charge_gs": "0",
                "additional_charge_description": "",
                **management(1, initial=1),
                **item_data(0, self.manicure, 70000, item_id=item.pk),
            },
        )
        attention.refresh_from_db()

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Elegí una profesional activa.")
        self.assertEqual(attention.notes, "")

    def test_the_list_filter_still_includes_inactive_professionals(self):
        inactive = make_professional(
            first_name="Nora",
            last_name="Silva",
            identification_number="2020202",
            email="nora@example.com",
            is_active=False,
        )
        response = self.client.get(reverse("atenciones:lista"), follow=True)
        self.assertContains(response, str(inactive))

    def test_page_size_keeps_the_filters_and_drops_the_page(self):
        PerformedService.objects.create(
            client=self.client_record,
            professional=self.professional,
            performed_at=aware(2026, 3, 15, 16, 0),
        )

        response = self.client.get(
            reverse("atenciones:lista"),
            {
                "q": "Gomez",
                "profesional": str(self.professional.pk),
                "desde": "2026-03-01",
                "hasta": "2026-03-31",
                "page": "4",
                "page_size": "15",
            },
        )
        mostrar = form_html(response.content, 'aria-label="Mostrar"')
        search = form_html(response.content, 'role="search"')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            input_values(mostrar),
            {
                "q": ["Gomez"],
                "profesional": [str(self.professional.pk)],
                "desde": ["2026-03-01"],
                "hasta": ["2026-03-31"],
            },
        )
        self.assertEqual(option_values(mostrar), ["10", "15", "20"])
        self.assertEqual(selected_options(mostrar), ["15"])
        self.assertNotIn("page", input_values(mostrar))
        self.assertEqual(input_values(search)["page_size"], ["15"])
        self.assertEqual(input_values(search)["q"], ["Gomez"])
        self.assertEqual(input_values(search)["desde"], ["2026-03-01"])
        self.assertEqual(input_values(search)["hasta"], ["2026-03-31"])
        self.assertIn(f'value="{self.professional.pk}" selected', search)
        self.assertNotIn("page", input_values(search))

    def test_opening_and_leaving_an_attention_uses_ten_rows(self):
        list_href = f'href="{reverse("atenciones:lista")}?page_size=10"'
        created = self.client.get(reverse("atenciones:nueva"))
        self.assertContains(created, f"{list_href}>Atenciones</a>")
        self.assertContains(created, f"{list_href}>Volver</a>")

        attention = PerformedService.objects.create(
            client=self.client_record,
            professional=self.professional,
            performed_at=aware(2026, 3, 15, 16, 0),
        )
        detail_url = reverse("atenciones:detalle", kwargs={"pk": attention.pk})
        detail = self.client.get(detail_url)
        self.assertContains(detail, f"{list_href}>Atenciones</a>")

        edited = self.client.get(reverse("atenciones:editar", kwargs={"pk": attention.pk}))
        self.assertContains(edited, f"{list_href}>Atenciones</a>")
        self.assertContains(edited, f'href="{detail_url}">Volver</a>')
        self.assertNotContains(edited, f'href="{detail_url}?page_size=')

    def test_create_form_searches_for_a_service(self):
        response = self.client.get(reverse("atenciones:nueva"))

        self.assertContains(response, 'id="id_items-0-service_search"')
        self.assertContains(response, 'placeholder="Código o nombre"')
        self.assertContains(response, "Buscar servicio")
        self.assertContains(response, reverse("atenciones:servicios_buscar"))
        self.assertNotContains(response, 'name="items-0-service" class="form-select"')

    def test_new_item_row_includes_an_empty_service_picker(self):
        response = self.client.get(reverse("atenciones:item_fila"), {"index": "1"})

        self.assertContains(response, 'id="id_items-1-service_search"')
        self.assertContains(response, 'name="items-1-service"')
        self.assertContains(response, 'id="items-1-service-picker"')
        self.assertContains(response, 'name="items-1-DELETE"')
        self.assertContains(response, 'name="items-1-id"')
        self.assertNotContains(response, "<!DOCTYPE html>")

    def test_removing_a_service_row_marks_delete_instead_of_dropping_the_fields(self):
        page = self.client.get(reverse("atenciones:nueva"))
        html = page.content.decode()
        remove_handler = html.split(
            'var button = event.target.closest("[data-remove-item]");',
            1,
        )[1].split("refreshTotals();", 1)[0]

        self.assertIn('input[name$=-DELETE]', remove_handler)
        self.assertIn("deleter.checked = true", remove_handler)
        self.assertIn("row.hidden = true", remove_handler)
        self.assertNotIn("row.remove()", remove_handler)
        self.assertNotIn('data-existing") === "true"', remove_handler)

    def test_saving_ignores_an_added_service_row_that_was_removed(self):
        self._confirm()
        payload = self._payload()
        payload["items-1-DELETE"] = "on"
        payload["items-1-service"] = ""
        payload["items-1-unit_price_gs"] = ""
        payload["items-1-quantity"] = "1"

        response = self.client.post(reverse("atenciones:nueva"), payload)
        attention = PerformedService.objects.get()

        self.assertRedirects(response, reverse("atenciones:detalle", kwargs={"pk": attention.pk}))
        self.assertEqual(attention.items.count(), 1)
        self.assertEqual(attention.items.get().service, self.manicure)

    def test_service_search_matches_code_or_name_and_skips_inactive(self):
        inactive = make_service(
            code="OLD-001",
            name="Antiguo",
            price_gs=10000,
            is_active=False,
        )
        by_name = self.client.get(
            reverse("atenciones:servicios_buscar"),
            {"prefix": "items-0", "servicio_q": "mani"},
        )
        self.assertContains(by_name, "GEL-001 — Manicura")
        self.assertContains(
            by_name,
            reverse("atenciones:servicio_seleccionar", kwargs={"pk": self.manicure.pk}),
        )
        self.assertNotContains(by_name, "PED-001")
        self.assertNotContains(by_name, "OLD-001")

        by_code = self.client.get(
            reverse("atenciones:servicios_buscar"),
            {"prefix": "items-0", "servicio_q": "ped-001"},
        )
        self.assertContains(by_code, "PED-001 — Pedicura")
        self.assertNotContains(by_code, "GEL-001")
        self.assertNotContains(by_code, str(inactive))

        empty = self.client.get(
            reverse("atenciones:servicios_buscar"),
            {"prefix": "items-0", "servicio_q": ""},
        )
        self.assertNotContains(empty, "GEL-001")
        missing = self.client.get(
            reverse("atenciones:servicios_buscar"),
            {"prefix": "items-0", "servicio_q": "no-existe"},
        )
        self.assertContains(missing, "No hay servicios que coincidan.")
        invalid = self.client.get(
            reverse("atenciones:servicios_buscar"),
            {"prefix": "servicio", "servicio_q": "mani"},
        )
        self.assertEqual(invalid.status_code, 400)

    def test_service_select_locks_the_field_and_copies_the_price(self):
        response = self.client.get(
            reverse("atenciones:servicio_seleccionar", kwargs={"pk": self.manicure.pk}),
            {"prefix": "items-0"},
        )
        label = "GEL-001 — Manicura"

        self.assertContains(response, 'id="items-0-service-picker"')
        self.assertContains(response, f'value="{label}"')
        self.assertContains(response, "readonly")
        self.assertContains(response, "Quitar servicio")
        self.assertContains(response, f'value="{self.manicure.pk}"')
        self.assertContains(response, 'name="items-0-service"')
        self.assertContains(response, 'id="items-0-price"')
        self.assertContains(response, 'hx-swap-oob="innerHTML"')
        self.assertContains(response, 'name="items-0-unit_price_gs"')
        self.assertContains(response, 'value="70000"')
        self.assertNotContains(response, "<!DOCTYPE html>")

        inactive = make_service(
            code="OLD-001",
            name="Antiguo",
            price_gs=10000,
            is_active=False,
        )
        rejected = self.client.get(
            reverse("atenciones:servicio_seleccionar", kwargs={"pk": inactive.pk}),
            {"prefix": "items-0"},
        )
        self.assertEqual(rejected.status_code, 404)
        missing_prefix = self.client.get(
            reverse("atenciones:servicio_seleccionar", kwargs={"pk": self.manicure.pk}),
        )
        self.assertEqual(missing_prefix.status_code, 400)

    def test_edit_shows_the_saved_service_inside_the_field(self):
        inactive = make_service(
            code="OLD-001",
            name="Antiguo",
            price_gs=10000,
            is_active=False,
        )
        attention = PerformedService.objects.create(
            client=self.client_record,
            professional=self.professional,
            performed_at=aware(2026, 3, 20, 11, 0),
        )
        PerformedServiceItem.objects.create(
            performed_service=attention,
            service=inactive,
            unit_price_gs=10000,
            quantity=1,
        )
        response = self.client.get(
            reverse("atenciones:editar", kwargs={"pk": attention.pk})
        )

        self.assertContains(response, 'value="OLD-001 — Antiguo"')
        self.assertContains(response, "Quitar servicio")
        self.assertContains(response, f'value="{inactive.pk}"')

    def test_save_stays_disabled_until_the_reservation_lookup_finishes(self):
        page = self.client.get(reverse("atenciones:nueva"))
        html = page.content.decode()
        failure = html.split('id="reservation-lookup-failure"', 1)[1].split("</template>", 1)[0]

        self.assertContains(
            page,
            '<button type="submit" class="btn btn-primary" id="attention-save">Guardar</button>',
        )
        self.assertContains(page, 'hx-disabled-elt="#attention-save"')
        self.assertContains(page, 'hx-sync="#attention-reservation-slot:replace"')
        self.assertIn("No se pudieron consultar las reservas.", failure)
        self.assertIn("Reintentar", failure)
        self.assertNotIn('name="reservation"', failure)
        self.assertNotIn("no hay reservas", failure.lower())
        self.assertIn("shouldSwap", html)
        self.assertIn("data-reservation-lookup", html)

        self._confirm()
        options = self.client.get(
            reverse("atenciones:reservas_opciones"),
            {
                "client": str(self.client_record.pk),
                "performed_at": "2026-03-15T16:30",
            },
        )
        self.assertContains(options, "data-reservation-lookup")
        self.assertContains(options, f'data-client="{self.client_record.pk}"')
        self.assertContains(options, 'data-day="2026-03-15"')
        self.assertContains(options, f'value="{self.reservation.pk}" selected')

        other_day = self.client.get(
            reverse("atenciones:reservas_opciones"),
            {
                "client": str(self.other_client.pk),
                "performed_at": "2026-03-16T11:00",
            },
        )
        self.assertContains(other_day, f'data-client="{self.other_client.pk}"')
        self.assertContains(other_day, 'data-day="2026-03-16"')
        self.assertNotContains(other_day, f"RES-{self.reservation.pk:04d}")
        self.assertNotContains(other_day, 'name="reservation"')

    def test_a_failed_client_search_can_be_retried_without_looking_empty(self):
        page = self.client.get(reverse("atenciones:nueva"))
        html = page.content.decode()
        failure = html.split('id="client-search-failure"', 1)[1].split("</template>", 1)[0]

        self.assertIn("No se pudieron buscar las clientas.", failure)
        self.assertIn("Reintentar", failure)
        self.assertIn(
            f'hx-get="{reverse("atenciones:clientas_buscar")}"',
            failure,
        )
        self.assertIn('hx-target="#client-search-results"', failure)
        self.assertIn("+ Crear nueva clienta", failure)
        self.assertIn(f'hx-get="{reverse("atenciones:clienta_nueva")}"', failure)
        self.assertIn("htmx.process", html)
        self.assertNotIn("No hay clientas que coincidan.", failure)

        no_match = self.client.get(
            reverse("atenciones:clientas_buscar"),
            {"client_q": "nadie"},
        )
        self.assertContains(no_match, "No hay clientas que coincidan.")
        self.assertContains(no_match, "+ Crear nueva clienta")
        self.assertNotContains(no_match, "No se pudieron buscar las clientas.")

        found = self.client.get(
            reverse("atenciones:clientas_buscar"),
            {"client_q": "Ana"},
        )
        self.assertContains(found, 'hx-disabled-elt="#attention-save"')
        self.assertContains(found, 'hx-sync="#attention-reservation-slot:replace"')


class CreateAttentionFromReservationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("visitante", password="clave-segura")
        self.client.force_login(self.user)
        self.client_record = make_client(phone="+595981555", identification_number="1234567")
        self.other_client = make_client(first_name="Beatriz", last_name="Diaz")
        self.professional = make_professional()
        self.other_professional = make_professional(
            first_name="Marta",
            last_name="Ortiz",
            identification_number="1010101",
            email="marta@example.com",
        )
        self.manicure = make_service()
        self.pedicure = make_service(code="PED-001", name="Pedicura", price_gs=90000)
        self.reservation = make_reservation(self.client_record)
        self.create_url = reverse(
            "atenciones:nueva_desde_reserva",
            kwargs={"pk": self.reservation.pk},
        )
        self.detail_url = reverse("reservas:detalle", kwargs={"pk": self.reservation.pk})

    def _payload(self, **overrides):
        data = {
            "reservation": str(self.reservation.pk),
            "client": str(self.client_record.pk),
            "professional": str(self.professional.pk),
            "performed_at": "2026-03-15T16:30",
            "notes": "Ventana",
            "additional_charge_gs": "15000",
            "additional_charge_description": "Diseño personalizado",
            **management(2),
            **item_data(0, self.manicure, 70000),
            **item_data(1, self.pedicure, 90000),
        }
        data.update(overrides)
        return data

    def _crumbs(self, response):
        html = response.content.decode()
        return html.split('aria-label="Migas de pan"', 1)[1].split("</nav>", 1)[0]

    def test_anonymous_user_goes_to_login(self):
        self.client.logout()
        response = self.client.get(self.create_url)

        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response.url)

    def test_form_opens_locked_to_the_reservation(self):
        frozen = aware(2026, 3, 15, 10, 0)
        with patch("django.utils.timezone.now", return_value=frozen):
            response = self.client.get(self.create_url)
        html = response.content.decode()
        crumbs = self._crumbs(response)

        self.assertContains(response, "2026-03-15T15:00")
        self.assertContains(response, "Gomez, Ana")
        self.assertContains(response, f'name="client"')
        self.assertContains(response, f'value="{self.client_record.pk}"')
        self.assertContains(response, f'name="reservation"')
        self.assertContains(response, f'value="{self.reservation.pk}"')
        self.assertNotContains(response, 'id="id_client_search"')
        self.assertNotContains(response, "Elegí una reserva")
        self.assertNotContains(response, "Elegí la clienta, la profesional y los servicios.")
        self.assertContains(response, "Registrá la atención de esta reserva.")
        self.assertIn(f'href="{reverse("reservas:calendario")}"', crumbs)
        self.assertIn(f'href="{self.detail_url}"', crumbs)
        self.assertIn("Nueva atención", crumbs)
        self.assertContains(response, f'href="{self.detail_url}">Volver</a>')
        form_html = html.split('id="attention-form"', 1)[1]
        self.assertLess(form_html.index('id="id_performed_at"'), form_html.index("Gomez, Ana"))
        self.assertContains(response, "Servicios realizados")
        self.assertContains(response, '<select name="professional"')

    def test_past_reservation_keeps_its_scheduled_moment(self):
        self.reservation.scheduled_at = aware(2026, 3, 10, 9, 15)
        self.reservation.save(update_fields=["scheduled_at", "updated_at"])
        frozen = aware(2026, 3, 15, 10, 0)
        with patch("django.utils.timezone.now", return_value=frozen):
            response = self.client.get(self.create_url)

        self.assertContains(response, "2026-03-10T09:15")

    def test_hours_are_read_in_buenos_aires(self):
        self.reservation.scheduled_at = aware(2026, 3, 15, 23, 30)
        self.reservation.save(update_fields=["scheduled_at", "updated_at"])
        frozen = aware(2026, 3, 15, 10, 0)
        with patch("django.utils.timezone.now", return_value=frozen):
            response = self.client.get(self.create_url)

        self.assertContains(response, "2026-03-15T23:30")

    def test_inactive_client_can_still_open_the_form(self):
        self.client_record.is_active = False
        self.client_record.save(update_fields=["is_active", "updated_at"])
        frozen = aware(2026, 3, 15, 10, 0)
        with patch("django.utils.timezone.now", return_value=frozen):
            response = self.client.get(self.create_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Gomez, Ana")
        self.assertContains(response, "2026-03-15T15:00")

    def test_volver_and_the_reservation_crumb_keep_the_calendar_return(self):
        calendar = "/reservas/calendario/?vista=mes&fecha=2026-03-15"
        opened = self.client.get(self.create_url, {"volver": calendar})
        crumbs = self._crumbs(opened)
        detail_with_return = f"{self.detail_url}?volver="

        self.assertIn(detail_with_return, crumbs)
        self.assertContains(opened, f"{self.detail_url}?volver=")
        volver = opened.content.decode().split(f'href="{self.detail_url}?volver=', 1)[1]
        volver = volver.split('"', 1)[0].replace("&amp;", "&")
        ficha = self.client.get(f"{self.detail_url}?volver={volver}")
        self.assertIn(f'href="{calendar}"'.replace("&", "&amp;"), self._crumbs(ficha))

    def test_saving_marks_the_reservation_attended_and_opens_the_attention(self):
        frozen = aware(2026, 3, 15, 18, 0)
        with patch("django.utils.timezone.now", return_value=frozen):
            response = self.client.post(self.create_url, self._payload(), follow=True)
        attention = PerformedService.objects.get()
        self.reservation.refresh_from_db()

        self.assertContains(response, f"Se registró la atención de {self.client_record}.")
        self.assertContains(response, "Reserva #")
        self.assertContains(response, "Gs. 175.000")
        self.assertEqual(attention.client, self.client_record)
        self.assertEqual(attention.reservation, self.reservation)
        self.assertEqual(
            timezone.localtime(attention.performed_at),
            aware(2026, 3, 15, 16, 30),
        )
        self.assertEqual(self.reservation.status, StatusChoices.ATTENDED)
        self.assertEqual(
            timezone.localtime(self.reservation.attended_at),
            aware(2026, 3, 15, 16, 30),
        )
        ficha = self.client.get(self.detail_url)
        self.assertContains(ficha, "16:30")
        self.assertContains(
            ficha,
            reverse("atenciones:detalle", kwargs={"pk": attention.pk}),
        )

    def test_posted_client_and_reservation_cannot_change_the_visit(self):
        other_reservation = make_reservation(
            self.other_client,
            scheduled_at=aware(2026, 3, 15, 11, 0),
        )
        frozen = aware(2026, 3, 15, 18, 0)
        with patch("django.utils.timezone.now", return_value=frozen):
            self.client.post(
                self.create_url,
                self._payload(
                    client=str(self.other_client.pk),
                    reservation=str(other_reservation.pk),
                ),
            )
        attention = PerformedService.objects.get()
        other_reservation.refresh_from_db()
        self.reservation.refresh_from_db()

        self.assertEqual(attention.client, self.client_record)
        self.assertEqual(attention.reservation, self.reservation)
        self.assertEqual(self.reservation.status, StatusChoices.ATTENDED)
        self.assertEqual(other_reservation.status, StatusChoices.CONFIRMED)
        self.assertFalse(
            PerformedService.objects.filter(reservation=other_reservation).exists()
        )

    def test_another_day_is_rejected_on_the_form(self):
        frozen = aware(2026, 3, 16, 10, 0)
        with patch("django.utils.timezone.now", return_value=frozen):
            response = self.client.post(
                self.create_url,
                self._payload(performed_at="2026-03-16T10:00"),
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Esa reserva es de otro día.")
        self.assertContains(response, "Ventana")
        self.assertContains(response, "GEL-001 — Manicura")
        self.assertFalse(PerformedService.objects.exists())
        self.reservation.refresh_from_db()
        self.assertEqual(self.reservation.status, StatusChoices.CONFIRMED)

    def test_form_errors_stay_on_the_form_when_the_reservation_is_still_eligible(self):
        frozen = aware(2026, 3, 15, 18, 0)
        with patch("django.utils.timezone.now", return_value=frozen):
            response = self.client.post(
                self.create_url,
                self._payload(**item_data(0, self.manicure, 70000, quantity=0)),
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ventana")
        self.assertContains(response, "Gomez, Ana")
        self.assertContains(response, "2026-03-15T16:30")
        self.assertFalse(PerformedService.objects.exists())

    def test_opening_an_ineligible_reservation_returns_to_the_ficha(self):
        frozen = aware(2026, 3, 15, 10, 0)
        self.reservation.status = StatusChoices.CANCELLED
        self.reservation.save(update_fields=["status", "updated_at"])
        with patch("django.utils.timezone.now", return_value=frozen):
            response = self.client.get(self.create_url, follow=True)

        self.assertContains(response, "Esta reserva no puede originar una atención.")
        self.assertNotContains(response, 'name="performed_at"')
        self.assertContains(response, "Esta reserva no tiene atención.")

    def test_saving_an_ineligible_reservation_returns_to_the_ficha(self):
        frozen = aware(2026, 3, 15, 18, 0)
        self.reservation.status = StatusChoices.CANCELLED
        self.reservation.save(update_fields=["status", "updated_at"])
        with patch("django.utils.timezone.now", return_value=frozen):
            response = self.client.post(self.create_url, self._payload(), follow=True)

        self.assertContains(response, "Esta reserva no puede originar una atención.")
        self.assertFalse(PerformedService.objects.exists())
        self.assertNotContains(response, 'name="performed_at"')

    def test_saving_when_the_attention_already_exists_shows_that_attention(self):
        attention = PerformedService.objects.create(
            client=self.client_record,
            reservation=self.reservation,
            professional=self.professional,
            performed_at=aware(2026, 3, 15, 16, 0),
        )
        frozen = aware(2026, 3, 15, 18, 0)
        with patch("django.utils.timezone.now", return_value=frozen):
            response = self.client.post(self.create_url, self._payload(), follow=True)

        self.assertEqual(PerformedService.objects.count(), 1)
        self.assertContains(
            response,
            reverse("atenciones:detalle", kwargs={"pk": attention.pk}),
        )
        self.assertNotContains(response, 'name="performed_at"')

    def test_opening_when_the_attention_already_exists_shows_that_attention(self):
        attention = PerformedService.objects.create(
            client=self.client_record,
            reservation=self.reservation,
            professional=self.professional,
            performed_at=aware(2026, 3, 15, 16, 0),
        )
        response = self.client.get(self.create_url, follow=True)

        self.assertContains(
            response,
            reverse("atenciones:detalle", kwargs={"pk": attention.pk}),
        )
        self.assertNotContains(response, "Crear atención")
        self.assertNotContains(response, 'name="performed_at"')

    def test_deleting_the_attention_offers_create_again_when_the_reservation_reopens(self):
        frozen = aware(2026, 3, 15, 18, 0)
        with patch("django.utils.timezone.now", return_value=frozen):
            self.client.post(self.create_url, self._payload())
            attention = PerformedService.objects.get()
            self.client.post(reverse("atenciones:eliminar", kwargs={"pk": attention.pk}))
            ficha = self.client.get(self.detail_url)

        self.reservation.refresh_from_db()
        self.assertEqual(self.reservation.status, StatusChoices.CONFIRMED)
        self.assertContains(ficha, "Esta reserva todavía no tiene atención.")
        self.assertContains(ficha, "Crear atención")

    def test_deleting_the_attention_keeps_create_hidden_when_marked_attended_by_hand(self):
        self.reservation.status = StatusChoices.ATTENDED
        self.reservation.attended_at = aware(2026, 3, 15, 10, 0)
        self.reservation.save(update_fields=["status", "attended_at", "updated_at"])
        attention = PerformedService.objects.create(
            client=self.client_record,
            reservation=self.reservation,
            professional=self.professional,
            performed_at=aware(2026, 3, 15, 16, 0),
        )
        self.client.post(reverse("atenciones:eliminar", kwargs={"pk": attention.pk}))
        ficha = self.client.get(self.detail_url)

        self.reservation.refresh_from_db()
        self.assertEqual(self.reservation.status, StatusChoices.ATTENDED)
        self.assertContains(ficha, "Esta reserva no tiene atención.")
        self.assertNotContains(ficha, "Crear atención")

    def test_menu_create_still_starts_from_the_client_and_allows_no_reservation(self):
        frozen = aware(2026, 6, 1, 9, 5)
        with patch("performed_services.forms.timezone.now", return_value=frozen):
            opened = self.client.get(reverse("atenciones:nueva"))
        self.assertContains(opened, "Elegí la clienta, la profesional y los servicios.")
        self.assertContains(opened, 'id="id_client_search"')
        self.assertContains(opened, "2026-06-01T09:05")

        saved = self.client.post(
            reverse("atenciones:nueva"),
            self._payload(reservation="", client=str(self.other_client.pk)),
        )
        attention = PerformedService.objects.get()
        self.assertRedirects(
            saved,
            reverse("atenciones:detalle", kwargs={"pk": attention.pk}),
        )
        self.assertIsNone(attention.reservation)
        self.assertEqual(attention.client, self.other_client)


class OverlappingClientOperationTests(TransactionTestCase):
    def setUp(self):
        self.user = User.objects.create_user("visitante", password="clave-segura")
        self.client_record = make_client(phone="+595981555", identification_number="1234567")
        self.professional = make_professional()
        self.manicure = make_service()
        self.reservation = make_reservation(self.client_record)

    def _http(self):
        http = HttpClient()
        http.force_login(self.user)
        return http

    def _payload(self, **overrides):
        data = {
            "reservation": "",
            "client": str(self.client_record.pk),
            "professional": str(self.professional.pk),
            "performed_at": "2026-03-15T16:30",
            "notes": "Ventana",
            "additional_charge_gs": "0",
            "additional_charge_description": "",
            **management(1),
            **item_data(0, self.manicure, 70000),
        }
        data.update(overrides)
        return data

    def _hold_client(self, started, release, confirm=False):
        try:
            with transaction.atomic():
                Client.objects.lock_for_update(self.client_record.pk)
                if confirm:
                    reservation = Reservation.objects.get(pk=self.reservation.pk)
                    reservation.status = StatusChoices.CONFIRMED
                    reservation.save(update_fields=["status", "updated_at"])
                started.set()
                if not release.wait(timeout=10):
                    raise TimeoutError("no se soltó el bloqueo de la clienta")
        finally:
            connection.close()

    def _wait_for_a_blocked_lock(self):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with connection.cursor() as cursor:
                cursor.execute("SELECT COUNT(*) FROM pg_locks WHERE NOT granted")
                if cursor.fetchone()[0]:
                    return True
            time.sleep(0.05)
        return False

    def test_a_confirmation_that_lands_first_forces_the_attention_to_choose_it(self):
        started = Event()
        release = Event()
        holder = Thread(target=self._hold_client, args=(started, release), kwargs={"confirm": True})
        holder.start()
        self.assertTrue(started.wait(5))

        box = {}

        def save():
            try:
                box["response"] = self._http().post(reverse("atenciones:nueva"), self._payload())
            finally:
                connection.close()

        worker = Thread(target=save)
        worker.start()
        self.assertTrue(self._wait_for_a_blocked_lock())
        release.set()
        worker.join(10)
        holder.join(5)

        self.assertFalse(worker.is_alive())
        response = box["response"]
        self.assertContains(response, "Indicá la reserva.")
        self.assertContains(response, 'value="" selected')
        self.assertNotContains(response, f'value="{self.reservation.pk}" selected')
        self.assertContains(response, "Ventana")
        self.assertFalse(PerformedService.objects.exists())
        self.reservation.refresh_from_db()
        self.assertEqual(self.reservation.status, StatusChoices.CONFIRMED)
        self.assertIsNone(self.reservation.attended_at)

    def test_confirming_a_reservation_waits_for_the_same_client(self):
        started = Event()
        release = Event()
        holder = Thread(target=self._hold_client, args=(started, release))
        holder.start()
        self.assertTrue(started.wait(5))

        finished = Event()
        box = {}

        def confirm():
            try:
                box["response"] = self._http().post(
                    reverse("reservas:editar", kwargs={"pk": self.reservation.pk}),
                    {
                        "client": self.client_record.pk,
                        "scheduled_at": "2026-03-15T15:00",
                        "status": StatusChoices.CONFIRMED,
                        "attended_at": "",
                        "notes": "Ventana",
                    },
                )
            finally:
                connection.close()
                finished.set()

        worker = Thread(target=confirm)
        worker.start()
        self.assertTrue(self._wait_for_a_blocked_lock())
        self.assertFalse(finished.is_set())
        release.set()
        self.assertTrue(finished.wait(10))
        holder.join(5)

        self.reservation.refresh_from_db()
        self.assertEqual(box["response"].status_code, 302)
        self.assertEqual(self.reservation.status, StatusChoices.CONFIRMED)
        self.assertEqual(self.reservation.notes, "Ventana")

    def test_creating_a_reservation_waits_for_the_same_client(self):
        started = Event()
        release = Event()
        holder = Thread(target=self._hold_client, args=(started, release))
        holder.start()
        self.assertTrue(started.wait(5))

        finished = Event()

        def create():
            try:
                self._http().post(
                    reverse("reservas:nueva"),
                    {
                        "client": self.client_record.pk,
                        "scheduled_at": "2026-03-15T18:00",
                        "status": StatusChoices.CONFIRMED,
                        "attended_at": "",
                        "notes": "",
                    },
                )
            finally:
                connection.close()
                finished.set()

        worker = Thread(target=create)
        worker.start()
        self.assertTrue(self._wait_for_a_blocked_lock())
        self.assertFalse(finished.is_set())
        release.set()
        self.assertTrue(finished.wait(10))
        holder.join(5)

        created = Reservation.objects.exclude(pk=self.reservation.pk).get()
        self.assertEqual(created.client, self.client_record)
        self.assertEqual(created.status, StatusChoices.CONFIRMED)


class PreloadExpectedServicesTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("visitante", password="clave-segura")
        self.client.force_login(self.user)
        self.client_record = make_client(phone="+595981555", identification_number="1234567")
        self.professional = make_professional()
        self.manicure = make_service()
        self.pedicure = make_service(code="PED-001", name="Pedicura", price_gs=90000)
        self.reservation = make_reservation(self.client_record)
        self.create_from_reservation = reverse(
            "atenciones:nueva_desde_reserva",
            kwargs={"pk": self.reservation.pk},
        )
        self.preload_url = reverse("atenciones:items_previstos")

    def _expect(self, reservation, service, quantity=1):
        return reservation.expected_services.create(service=service, quantity=quantity)

    def _items_html(self, response):
        html = response.content.decode()
        if 'id="attention-items"' in html:
            return html.split('id="attention-items"', 1)[1].split("</tbody>", 1)[0]
        return html

    def _preload(self, reservation="", attention=""):
        params = {"reservation": reservation}
        if attention:
            params["atencion"] = attention
        return self.client.get(self.preload_url, params)

    def test_creating_from_the_reservation_ficha_preloads_expected_services(self):
        self._expect(self.reservation, self.manicure, quantity=2)
        self._expect(self.reservation, self.pedicure, quantity=1)
        self.manicure.price_gs = 80000
        self.manicure.save(update_fields=["price_gs", "updated_at"])
        frozen = aware(2026, 3, 15, 10, 0)

        with patch("django.utils.timezone.now", return_value=frozen):
            response = self.client.get(self.create_from_reservation)
        items = self._items_html(response)

        self.assertContains(response, "GEL-001 — Manicura")
        self.assertContains(response, "PED-001 — Pedicura")
        self.assertIn('name="items-0-quantity"', items)
        self.assertIn('value="2"', items)
        self.assertIn('value="80000"', items)
        self.assertIn('value="90000"', items)
        self.assertNotIn('value="70000"', items)
        self.assertIn('name="items-1-service"', items)
        self.assertNotIn('name="items-2-service"', items)

    def test_linking_the_reservation_on_nueva_atencion_preloads_the_same_rows(self):
        self._expect(self.reservation, self.manicure, quantity=2)
        self._expect(self.reservation, self.manicure, quantity=1)
        opened = self.client.get(reverse("atenciones:nueva"))
        linked = self._preload(str(self.reservation.pk))
        items = self._items_html(linked)

        self.assertContains(opened, self.preload_url)
        self.assertContains(linked, "GEL-001 — Manicura")
        self.assertEqual(items.count("GEL-001 — Manicura"), 2)
        self.assertIn('value="2"', items)
        self.assertIn('value="70000"', items)
        self.assertIn('name="items-1-service"', items)
        self.assertNotContains(linked, "<!DOCTYPE html>")

    def test_a_reservation_without_expected_services_starts_the_attention_empty(self):
        frozen = aware(2026, 3, 15, 10, 0)
        with patch("django.utils.timezone.now", return_value=frozen):
            from_ficha = self.client.get(self.create_from_reservation)
        linked = self._preload(str(self.reservation.pk))

        self.assertContains(from_ficha, 'id="id_items-0-service_search"')
        self.assertNotContains(from_ficha, "GEL-001 — Manicura")
        self.assertNotContains(from_ficha, 'name="items-1-service"')
        self.assertContains(linked, 'id="id_items-0-service_search"')
        self.assertNotContains(linked, "GEL-001 — Manicura")
        self.assertNotContains(linked, 'name="items-1-service"')

    def test_preloaded_services_can_be_changed_added_or_removed_before_saving(self):
        self._expect(self.reservation, self.manicure, quantity=2)
        frozen = aware(2026, 3, 15, 18, 0)
        payload = {
            "reservation": str(self.reservation.pk),
            "client": str(self.client_record.pk),
            "professional": str(self.professional.pk),
            "performed_at": "2026-03-15T16:30",
            "notes": "Ventana",
            "additional_charge_gs": "0",
            "additional_charge_description": "",
            **management(3),
            **item_data(0, self.pedicure, 90000, quantity=3),
            **item_data(1, self.manicure, 70000, quantity=1),
            "items-2-id": "",
            "items-2-service": "",
            "items-2-unit_price_gs": "",
            "items-2-quantity": "1",
            "items-2-DELETE": "on",
        }

        with patch("django.utils.timezone.now", return_value=frozen):
            opened = self.client.get(self.create_from_reservation)
            saved = self.client.post(self.create_from_reservation, payload)
        attention = PerformedService.objects.get()
        items = list(attention.items.order_by("pk"))

        self.assertContains(opened, "GEL-001 — Manicura")
        self.assertRedirects(
            saved,
            reverse("atenciones:detalle", kwargs={"pk": attention.pk}),
        )
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].service, self.pedicure)
        self.assertEqual(items[0].quantity, 3)
        self.assertEqual(items[1].service, self.manicure)
        self.assertEqual(items[1].quantity, 1)
        self.assertEqual(attention.total_price_gs, 340000)

    def test_linking_or_changing_the_reservation_replaces_the_loaded_services(self):
        other = make_reservation(
            self.client_record,
            scheduled_at=aware(2026, 3, 15, 18, 0),
        )
        self._expect(self.reservation, self.manicure, quantity=2)
        self._expect(other, self.pedicure, quantity=4)

        first = self._preload(str(self.reservation.pk))
        changed = self._preload(str(other.pk))

        self.assertContains(first, "GEL-001 — Manicura")
        self.assertNotContains(first, "PED-001 — Pedicura")
        self.assertContains(changed, "PED-001 — Pedicura")
        self.assertContains(changed, 'value="4"')
        self.assertNotContains(changed, "GEL-001 — Manicura")

    def test_unlinking_the_reservation_clears_the_attention_services(self):
        self._expect(self.reservation, self.manicure, quantity=2)
        linked = self._preload(str(self.reservation.pk))
        cleared = self._preload("")

        self.assertContains(linked, "GEL-001 — Manicura")
        self.assertContains(cleared, 'id="id_items-0-service_search"')
        self.assertNotContains(cleared, "GEL-001 — Manicura")
        self.assertNotContains(cleared, 'name="items-1-service"')

    def test_an_expected_service_deactivated_after_booking_still_preloads(self):
        self._expect(self.reservation, self.manicure, quantity=2)
        self.manicure.is_active = False
        self.manicure.save(update_fields=["is_active", "updated_at"])
        frozen = aware(2026, 3, 15, 10, 0)

        with patch("django.utils.timezone.now", return_value=frozen):
            from_ficha = self.client.get(self.create_from_reservation)
        linked = self._preload(str(self.reservation.pk))

        self.assertContains(from_ficha, "GEL-001 — Manicura")
        self.assertContains(from_ficha, f'value="{self.manicure.pk}"')
        self.assertContains(from_ficha, 'value="2"')
        self.assertContains(linked, "GEL-001 — Manicura")
        self.assertContains(linked, f'value="{self.manicure.pk}"')

    def test_a_new_attention_cannot_be_saved_while_an_inactive_service_remains(self):
        self._expect(self.reservation, self.manicure, quantity=1)
        self.manicure.is_active = False
        self.manicure.save(update_fields=["is_active", "updated_at"])
        frozen = aware(2026, 3, 15, 18, 0)
        payload = {
            "reservation": str(self.reservation.pk),
            "client": str(self.client_record.pk),
            "professional": str(self.professional.pk),
            "performed_at": "2026-03-15T16:30",
            "notes": "",
            "additional_charge_gs": "0",
            "additional_charge_description": "",
            **management(1),
            **item_data(0, self.manicure, 70000),
        }

        with patch("django.utils.timezone.now", return_value=frozen):
            rejected = self.client.post(self.create_from_reservation, payload)
        self.assertEqual(rejected.status_code, 200)
        self.assertContains(rejected, "Ese servicio no está activo.")
        self.assertFalse(PerformedService.objects.exists())

        payload.update(item_data(0, self.pedicure, 90000))
        with patch("django.utils.timezone.now", return_value=frozen):
            saved = self.client.post(self.create_from_reservation, payload)
        attention = PerformedService.objects.get()
        self.assertRedirects(
            saved,
            reverse("atenciones:detalle", kwargs={"pk": attention.pk}),
        )
        self.assertEqual(attention.items.get().service, self.pedicure)

    def test_editing_an_attention_keeps_the_saved_services(self):
        self._expect(self.reservation, self.pedicure, quantity=4)
        attention = PerformedService.objects.create(
            client=self.client_record,
            reservation=self.reservation,
            professional=self.professional,
            performed_at=aware(2026, 3, 15, 16, 0),
        )
        PerformedServiceItem.objects.create(
            performed_service=attention,
            service=self.manicure,
            unit_price_gs=70000,
            quantity=1,
        )
        self.reservation.status = StatusChoices.ATTENDED
        self.reservation.attended_at = attention.performed_at
        self.reservation.save(update_fields=["status", "attended_at", "updated_at"])

        response = self.client.get(
            reverse("atenciones:editar", kwargs={"pk": attention.pk})
        )

        self.assertContains(response, "GEL-001 — Manicura")
        self.assertNotContains(response, "PED-001 — Pedicura")
        self.assertContains(response, 'value="70000"')
        self.assertNotContains(response, 'value="4"')

    def test_changing_the_reservation_while_editing_does_not_replace_saved_services(self):
        other = make_reservation(
            self.client_record,
            scheduled_at=aware(2026, 3, 15, 18, 0),
        )
        self._expect(other, self.pedicure, quantity=4)
        attention = PerformedService.objects.create(
            client=self.client_record,
            reservation=self.reservation,
            professional=self.professional,
            performed_at=aware(2026, 3, 15, 16, 0),
        )
        PerformedServiceItem.objects.create(
            performed_service=attention,
            service=self.manicure,
            unit_price_gs=70000,
            quantity=1,
        )
        self.reservation.status = StatusChoices.ATTENDED
        self.reservation.attended_at = attention.performed_at
        self.reservation.save(update_fields=["status", "attended_at", "updated_at"])

        page = self.client.get(reverse("atenciones:editar", kwargs={"pk": attention.pk}))
        skipped = self._preload(str(other.pk), attention=str(attention.pk))

        self.assertContains(page, "GEL-001 — Manicura")
        self.assertNotContains(page, self.preload_url)
        self.assertEqual(skipped.status_code, 204)
        self.assertEqual(skipped.content, b"")

        items = list(attention.items.order_by("pk"))
        saved = self.client.post(
            reverse("atenciones:editar", kwargs={"pk": attention.pk}),
            {
                "reservation": str(other.pk),
                "client": str(self.client_record.pk),
                "professional": str(self.professional.pk),
                "performed_at": "2026-03-15T16:30",
                "notes": "",
                "additional_charge_gs": "0",
                "additional_charge_description": "",
                "atencion": str(attention.pk),
                **management(1, initial=1),
                **item_data(0, self.manicure, 70000, item_id=items[0].pk),
            },
        )
        attention.refresh_from_db()
        self.assertRedirects(
            saved,
            reverse("atenciones:detalle", kwargs={"pk": attention.pk}),
        )
        self.assertEqual(attention.reservation, other)
        self.assertEqual(attention.items.get().service, self.manicure)
        self.assertEqual(attention.items.get().quantity, 1)

    def test_a_failed_create_keeps_the_posted_services(self):
        self._expect(self.reservation, self.manicure, quantity=2)
        frozen = aware(2026, 3, 15, 18, 0)
        payload = {
            "reservation": str(self.reservation.pk),
            "client": str(self.client_record.pk),
            "professional": str(self.professional.pk),
            "performed_at": "2026-03-15T16:30",
            "notes": "Ventana",
            "additional_charge_gs": "0",
            "additional_charge_description": "",
            **management(1),
            **item_data(0, self.pedicure, 90000, quantity=0),
        }

        with patch("django.utils.timezone.now", return_value=frozen):
            response = self.client.post(self.create_from_reservation, payload)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "PED-001 — Pedicura")
        self.assertContains(response, "Ventana")
        self.assertFalse(PerformedService.objects.exists())

    def test_anonymous_user_goes_to_login(self):
        self.client.logout()
        pages = (
            self.client.get(self.create_from_reservation),
            self.client.get(reverse("atenciones:nueva")),
            self._preload(str(self.reservation.pk)),
        )
        for response in pages:
            self.assertEqual(response.status_code, 302)
            self.assertIn("/admin/login/", response.url)


class DepositAndBalanceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("visitante", password="clave-segura")
        self.client.force_login(self.user)
        self.client_record = make_client(phone="+595981555", identification_number="1234567")
        self.professional = make_professional()
        self.manicure = make_service()
        self.reservation = make_reservation(self.client_record, deposit_gs=25000)
        self.create_from_reservation = reverse(
            "atenciones:nueva_desde_reserva",
            kwargs={"pk": self.reservation.pk},
        )

    def _expect(self, quantity=1):
        return self.reservation.expected_services.create(
            service=self.manicure,
            quantity=quantity,
        )

    def _payload(self, **overrides):
        data = {
            "reservation": str(self.reservation.pk),
            "client": str(self.client_record.pk),
            "professional": str(self.professional.pk),
            "performed_at": "2026-03-15T16:30",
            "notes": "",
            "additional_charge_gs": "0",
            "additional_charge_description": "",
            **management(1),
            **item_data(0, self.manicure, 70000),
        }
        data.update(overrides)
        return data

    def _save_attention(self, walk_in=False, **overrides):
        frozen = aware(2026, 3, 20, 18, 0) if walk_in else aware(2026, 3, 15, 18, 0)
        payload = self._payload(**overrides)
        with patch("django.utils.timezone.now", return_value=frozen):
            if walk_in:
                payload["reservation"] = ""
                payload["performed_at"] = "2026-03-20T11:00"
                response = self.client.post(reverse("atenciones:nueva"), payload)
            else:
                payload["reservation"] = str(self.reservation.pk)
                response = self.client.post(self.create_from_reservation, payload)
        attention = PerformedService.objects.get()
        self.assertEqual(response.status_code, 302)
        return attention

    def test_the_form_shows_the_linked_deposit_the_total_and_the_balance(self):
        self._expect()
        frozen = aware(2026, 3, 15, 10, 0)

        with patch("django.utils.timezone.now", return_value=frozen):
            response = self.client.get(self.create_from_reservation)

        self.assertContains(response, "Seña")
        self.assertContains(response, "Gs. 25.000")
        self.assertContains(response, "Total")
        self.assertContains(response, "Gs. 70.000")
        self.assertContains(response, "Saldo a cobrar")
        self.assertContains(response, "Gs. 45.000")

    def test_the_balance_preview_follows_services_and_charges(self):
        self._expect()
        frozen = aware(2026, 3, 15, 18, 0)
        payload = self._payload(additional_charge_gs="10000")
        payload.update(item_data(0, self.manicure, 70000, quantity=2))
        payload["notes"] = ""
        payload["items-0-service"] = ""

        with patch("django.utils.timezone.now", return_value=frozen):
            opened = self.client.get(self.create_from_reservation)
            preview = self.client.post(self.create_from_reservation, payload)

        self.assertContains(opened, "Gs. 45.000")
        self.assertEqual(preview.status_code, 200)
        self.assertContains(preview, "Gs. 150.000")
        self.assertContains(preview, "Saldo a cobrar")
        html = preview.content.decode()
        balance = html.split("Saldo a cobrar", 1)[1]
        self.assertIn("Gs. 125.000", balance[:200])

    def test_the_balance_is_the_total_minus_the_deposit_and_never_negative(self):
        self._expect()
        frozen = aware(2026, 3, 15, 10, 0)

        with patch("django.utils.timezone.now", return_value=frozen):
            response = self.client.get(self.create_from_reservation)
        html = response.content.decode()
        balance = html.split("Saldo a cobrar", 1)[1]

        self.assertIn("Gs. 45.000", balance[:200])
        self.assertNotIn("Gs. -", html)

    def test_a_deposit_that_covers_or_exceeds_the_total_leaves_a_zero_balance(self):
        self._expect()
        frozen = aware(2026, 3, 15, 10, 0)
        self.reservation.deposit_gs = 70000
        self.reservation.save(update_fields=["deposit_gs", "updated_at"])

        with patch("django.utils.timezone.now", return_value=frozen):
            covered = self.client.get(self.create_from_reservation)
        covered_balance = covered.content.decode().split("Saldo a cobrar", 1)[1]
        self.assertIn("Gs. 0", covered_balance[:200])
        self.assertContains(covered, "Gs. 70.000")

        self.reservation.deposit_gs = 90000
        self.reservation.save(update_fields=["deposit_gs", "updated_at"])
        with patch("django.utils.timezone.now", return_value=frozen):
            exceeded = self.client.get(self.create_from_reservation)
        exceeded_balance = exceeded.content.decode().split("Saldo a cobrar", 1)[1]
        self.assertContains(exceeded, "Gs. 90.000")
        self.assertIn("Gs. 0", exceeded_balance[:200])
        self.assertNotContains(exceeded, "Gs. -20.000")

    def test_without_a_deposit_the_balance_equals_the_total(self):
        self._expect()
        self.reservation.deposit_gs = 0
        self.reservation.save(update_fields=["deposit_gs", "updated_at"])
        frozen = aware(2026, 3, 15, 10, 0)

        with patch("django.utils.timezone.now", return_value=frozen):
            linked = self.client.get(self.create_from_reservation)
        walk_in = self.client.get(reverse("atenciones:nueva"))

        linked_balance = linked.content.decode().split("Saldo a cobrar", 1)[1]
        self.assertContains(linked, "Gs. 70.000")
        self.assertIn("Gs. 70.000", linked_balance[:200])
        self.assertContains(walk_in, "Saldo a cobrar")
        walk_in_balance = walk_in.content.decode().split("Saldo a cobrar", 1)[1]
        self.assertIn("Gs. 0", walk_in_balance[:200])

    def test_an_attention_without_a_reservation_does_not_show_a_deposit(self):
        walk_in = self.client.get(reverse("atenciones:nueva"))
        attention = self._save_attention(walk_in=True)
        detail = self.client.get(reverse("atenciones:detalle", kwargs={"pk": attention.pk}))

        walk_in_totals = walk_in.content.decode().split("Cargos adicionales y total", 1)[1]
        walk_in_totals = walk_in_totals.split("<script>", 1)[0]
        self.assertNotIn("Seña", walk_in_totals)
        self.assertNotContains(detail, "Seña")
        self.assertContains(detail, "Saldo a cobrar")
        self.assertContains(detail, "Gs. 70.000")

    def test_saving_keeps_the_total_not_the_balance(self):
        attention = self._save_attention()
        attention.refresh_from_db()

        self.assertEqual(attention.total_price_gs, 70000)

    def test_the_detail_shows_the_total_the_deposit_and_the_balance(self):
        attention = self._save_attention()
        detail = self.client.get(reverse("atenciones:detalle", kwargs={"pk": attention.pk}))
        html = detail.content.decode()

        self.assertContains(detail, "Total")
        self.assertContains(detail, "Gs. 70.000")
        self.assertContains(detail, "Seña")
        self.assertContains(detail, "Gs. 25.000")
        self.assertContains(detail, "Saldo a cobrar")
        self.assertIn("Gs. 45.000", html.split("Saldo a cobrar", 1)[1][:200])

    def test_the_list_still_shows_the_total(self):
        self._save_attention()
        listing = self.client.get(reverse("atenciones:lista"), follow=True)

        self.assertContains(listing, "Gs. 70.000")
        self.assertNotContains(listing, "Gs. 45.000")
        self.assertNotContains(listing, "Saldo a cobrar")

    def test_anonymous_user_goes_to_login(self):
        attention = self._save_attention()
        self.client.logout()
        pages = (
            self.client.get(self.create_from_reservation),
            self.client.get(reverse("atenciones:nueva")),
            self.client.get(reverse("atenciones:detalle", kwargs={"pk": attention.pk})),
            self.client.get(reverse("atenciones:lista")),
            self.client.get(reverse("atenciones:editar", kwargs={"pk": attention.pk})),
        )
        for response in pages:
            self.assertEqual(response.status_code, 302)
            self.assertIn("/admin/login/", response.url)
