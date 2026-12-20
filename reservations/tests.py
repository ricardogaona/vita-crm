from datetime import date, datetime
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from clients.models import Client
from clients.tests import form_html, input_values, option_values, selected_options
from performed_services.models import PerformedService
from professionals.models import Professional
from services.models import Service
from ui.lists import default_list_url

from .models import Reservation, StatusChoices

User = get_user_model()


def aware(year, month, day, hour, minute):
    return timezone.make_aware(datetime(year, month, day, hour, minute))


class ReservationModelTests(TestCase):
    def setUp(self):
        self.client_record = Client.objects.create(first_name="Ana", last_name="Gomez")

    def test_defaults_leave_attended_at_empty(self):
        reservation = Reservation(
            client=self.client_record,
            scheduled_at=aware(2026, 3, 15, 15, 0),
        )
        reservation.full_clean()
        reservation.save()

        self.assertEqual(reservation.status, StatusChoices.CONFIRMED)
        self.assertIsNone(reservation.attended_at)
        self.assertEqual(reservation.notes, "")
        self.assertFalse(reservation.has_performed_services())

    def test_attended_status_does_not_fill_attended_at(self):
        reservation = Reservation.objects.create(
            client=self.client_record,
            scheduled_at=aware(2026, 3, 15, 15, 0),
            status=StatusChoices.ATTENDED,
        )

        self.assertEqual(reservation.status, StatusChoices.ATTENDED)
        self.assertIsNone(reservation.attended_at)

    def test_past_appointment_is_valid(self):
        reservation = Reservation(
            client=self.client_record,
            scheduled_at=aware(2020, 1, 2, 8, 0),
            status=StatusChoices.ATTENDED,
            notes="  Vino sin turno  ",
        )
        reservation.full_clean()
        reservation.save()
        reservation.refresh_from_db()

        self.assertEqual(reservation.notes, "Vino sin turno")
        self.assertLess(reservation.scheduled_at, timezone.now())

    def test_status_outside_choices_is_rejected(self):
        reservation = Reservation(
            client=self.client_record,
            scheduled_at=aware(2026, 3, 15, 15, 0),
            status="pagada",
        )
        with self.assertRaises(ValidationError):
            reservation.full_clean()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Reservation.objects.create(
                    client=self.client_record,
                    scheduled_at=aware(2026, 3, 15, 15, 0),
                    status="pagada",
                )

    def test_client_with_reservations_cannot_be_deleted(self):
        Reservation.objects.create(
            client=self.client_record,
            scheduled_at=aware(2026, 3, 15, 15, 0),
        )

        self.assertTrue(self.client_record.has_service_history())
        with self.assertRaises(ProtectedError):
            self.client_record.delete()


class ReservationViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("visitante", password="clave-segura")
        self.client.force_login(self.user)
        self.client_record = Client.objects.create(
            first_name="Ana",
            last_name="Gomez",
            identification_number="1234567",
            phone="+595981555",
        )

    def _reservation(self, **kwargs):
        values = {
            "client": self.client_record,
            "scheduled_at": aware(2026, 3, 15, 15, 0),
            "status": StatusChoices.CONFIRMED,
        }
        values.update(kwargs)
        return Reservation.objects.create(**values)

    def test_anonymous_user_goes_to_login(self):
        self.client.logout()
        response = self.client.get(reverse("reservas:lista"))

        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response.url)

    def test_create_requires_client_and_datetime(self):
        response = self.client.post(
            reverse("reservas:nueva"),
            {"status": StatusChoices.CONFIRMED, "notes": ""},
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("client", response.context["form"].errors)
        self.assertIn("scheduled_at", response.context["form"].errors)
        self.assertContains(response, "Indicá la clienta.")
        self.assertContains(response, "Indicá la fecha y hora.")
        self.assertFalse(Reservation.objects.exists())

    def test_create_rejects_an_unknown_status(self):
        response = self.client.post(
            reverse("reservas:nueva"),
            {
                "client": self.client_record.pk,
                "scheduled_at": "2026-03-15T15:00",
                "status": "pagada",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("status", response.context["form"].errors)
        self.assertFalse(Reservation.objects.exists())

    def test_create_attended_in_the_past_leaves_attended_at_empty(self):
        response = self.client.post(
            reverse("reservas:nueva"),
            {
                "client": self.client_record.pk,
                "scheduled_at": "2020-01-02T08:00",
                "status": StatusChoices.ATTENDED,
                "attended_at": "",
                "notes": "  Vino sin turno  ",
            },
        )
        reservation = Reservation.objects.get()

        self.assertRedirects(
            response,
            f"{reverse('reservas:calendario')}?vista=mes&fecha=2020-01-02",
        )
        self.assertEqual(reservation.status, StatusChoices.ATTENDED)
        self.assertIsNone(reservation.attended_at)
        self.assertEqual(reservation.notes, "Vino sin turno")
        self.assertEqual(
            timezone.localtime(reservation.scheduled_at),
            aware(2020, 1, 2, 8, 0),
        )

    def test_create_opens_the_month_of_the_reservation(self):
        response = self.client.post(
            reverse("reservas:nueva"),
            {
                "client": self.client_record.pk,
                "scheduled_at": "2026-03-15T15:00",
                "status": StatusChoices.CONFIRMED,
                "attended_at": "",
                "notes": "",
            },
        )

        self.assertRedirects(
            response,
            f"{reverse('reservas:calendario')}?vista=mes&fecha=2026-03-15",
        )
        calendar = self.client.get(response.url)
        self.assertContains(calendar, "Marzo 2026")
        self.assertContains(calendar, "Gomez, Ana")

    def test_create_and_edit_pages_offer_a_new_client(self):
        created = self.client.get(reverse("reservas:nueva"))
        created_html = created.content.decode()
        idle_picker = created_html.split('id="reservation-client-picker"', 1)[1]
        idle_picker = idle_picker.split('<template id="client-search-failure">', 1)[0]
        self.assertNotIn("+ Nueva clienta", idle_picker)
        self.assertNotIn("+ Crear nueva clienta", idle_picker)
        self.assertEqual(created.context["form"]["status"].value(), StatusChoices.CONFIRMED)
        self.assertContains(created, 'id="new-client-modal"')

        reservation = self._reservation()
        edited = self.client.get(reverse("reservas:editar", kwargs={"pk": reservation.pk}))
        edited_html = edited.content.decode()
        edited_picker = edited_html.split('id="reservation-client-picker"', 1)[1]
        edited_picker = edited_picker.split('<template id="client-search-failure">', 1)[0]
        self.assertNotIn("+ Nueva clienta", edited_picker)
        self.assertNotIn("+ Crear nueva clienta", edited_picker)
        self.assertNotContains(edited, "Seleccionada:")
        self.assertContains(edited, 'value="Gomez, Ana"')
        self.assertContains(edited, "Quitar clienta")
        self.assertContains(edited, "2026-03-15T15:00")

    def _attention(self, reservation):
        professional = Professional.objects.create(
            first_name="Lucia",
            last_name="Benitez",
            identification_number="4455667",
            phone="+595981100",
            email="lucia@example.com",
        )
        return PerformedService.objects.create(
            client=reservation.client,
            reservation=reservation,
            professional=professional,
            performed_at=aware(2026, 3, 15, 16, 0),
        )

    def test_a_reservation_with_an_attention_cannot_be_opened_or_saved(self):
        reservation = self._reservation(notes="Ventana")
        self._attention(reservation)
        edit_url = reverse("reservas:editar", kwargs={"pk": reservation.pk})

        detail = self.client.get(reverse("reservas:detalle", kwargs={"pk": reservation.pk}))
        self.assertNotContains(detail, edit_url)

        opened = self.client.get(edit_url, follow=True)
        self.assertContains(
            opened,
            "No se puede editar esta reserva porque ya tiene una atención.",
        )
        self.assertNotContains(opened, 'name="scheduled_at"')

        saved = self.client.post(
            edit_url,
            {
                "client": self.client_record.pk,
                "scheduled_at": "2026-03-15T18:00",
                "status": StatusChoices.CANCELLED,
                "attended_at": "",
                "notes": "Cambio",
            },
            follow=True,
        )
        reservation.refresh_from_db()

        self.assertContains(
            saved,
            "No se puede editar esta reserva porque ya tiene una atención.",
        )
        self.assertEqual(reservation.notes, "Ventana")
        self.assertEqual(reservation.status, StatusChoices.CONFIRMED)
        self.assertEqual(
            timezone.localtime(reservation.scheduled_at),
            aware(2026, 3, 15, 15, 0),
        )

    def test_an_attended_reservation_without_an_attention_can_be_edited(self):
        reservation = self._reservation(status=StatusChoices.ATTENDED)
        edit_url = reverse("reservas:editar", kwargs={"pk": reservation.pk})

        detail = self.client.get(reverse("reservas:detalle", kwargs={"pk": reservation.pk}))
        self.assertContains(detail, edit_url)

        opened = self.client.get(edit_url)
        self.assertEqual(opened.status_code, 200)
        self.assertContains(opened, 'name="scheduled_at"')

        saved = self.client.post(
            edit_url,
            {
                "client": self.client_record.pk,
                "scheduled_at": "2026-03-15T15:00",
                "status": StatusChoices.ATTENDED,
                "attended_at": "",
                "notes": "A mano",
            },
        )
        reservation.refresh_from_db()

        self.assertRedirects(saved, reverse("reservas:detalle", kwargs={"pk": reservation.pk}))
        self.assertEqual(reservation.status, StatusChoices.ATTENDED)
        self.assertIsNone(reservation.attended_at)
        self.assertEqual(reservation.notes, "A mano")

    def test_delete_stays_blocked_when_the_reservation_has_an_attention(self):
        reservation = self._reservation()
        self._attention(reservation)
        response = self.client.post(
            reverse("reservas:eliminar", kwargs={"pk": reservation.pk}),
            follow=True,
        )

        self.assertContains(
            response,
            "No se puede eliminar esta reserva porque ya tiene una atención.",
        )
        self.assertTrue(Reservation.objects.filter(pk=reservation.pk).exists())
        self.assertNotContains(
            response,
            reverse("reservas:editar", kwargs={"pk": reservation.pk}),
        )

    def test_detail_shows_the_reservation_without_performed_services(self):
        reservation = self._reservation(notes="Ventana")
        response = self.client.get(reverse("reservas:detalle", kwargs={"pk": reservation.pk}))
        html = response.content.decode()
        actions = html.split('class="btn-list"', 1)[1].split('id="contenido"', 1)[0]

        self.assertContains(response, "Gomez, Ana")
        self.assertContains(response, "Confirmada")
        self.assertContains(response, "Ventana")
        self.assertContains(response, "Atención")
        self.assertNotContains(response, "Servicios realizados")
        self.assertContains(response, "Esta reserva todavía no tiene atención.")
        self.assertContains(response, "Crear atención")
        self.assertContains(response, "Eliminar")
        self.assertLess(
            html.index("Esta reserva todavía no tiene atención."),
            html.index("Crear atención"),
        )
        self.assertNotIn("Crear atención", actions)
        self.assertIn("Editar", actions)

    def test_detail_links_the_attention_and_hides_create(self):
        reservation = self._reservation()
        attention = self._attention(reservation)
        response = self.client.get(reverse("reservas:detalle", kwargs={"pk": reservation.pk}))
        attention_url = reverse("atenciones:detalle", kwargs={"pk": attention.pk})

        self.assertContains(response, "Atención")
        self.assertContains(response, attention_url)
        self.assertContains(response, "Gomez, Ana")
        self.assertContains(response, "15/3/2026 16:00")
        self.assertNotContains(response, "Crear atención")
        self.assertNotContains(response, "Editar")
        self.assertNotContains(response, "Eliminar")
        self.assertNotContains(response, "Esta reserva todavía no tiene atención.")

    def test_create_attention_appears_for_today_even_before_the_hour(self):
        reservation = self._reservation(scheduled_at=aware(2026, 3, 15, 18, 0))
        frozen = aware(2026, 3, 15, 10, 0)
        with patch("django.utils.timezone.now", return_value=frozen):
            response = self.client.get(
                reverse("reservas:detalle", kwargs={"pk": reservation.pk})
            )

        self.assertContains(response, "Esta reserva todavía no tiene atención.")
        self.assertContains(response, "Crear atención")

    def test_create_attention_appears_for_a_past_confirmed_reservation(self):
        reservation = self._reservation(scheduled_at=aware(2026, 3, 14, 15, 0))
        frozen = aware(2026, 3, 15, 10, 0)
        with patch("django.utils.timezone.now", return_value=frozen):
            response = self.client.get(
                reverse("reservas:detalle", kwargs={"pk": reservation.pk})
            )

        self.assertContains(response, "Esta reserva todavía no tiene atención.")
        self.assertContains(response, "Crear atención")

    def test_create_attention_is_hidden_when_the_reservation_cannot_originate_it(self):
        frozen = aware(2026, 3, 15, 10, 0)
        cases = (
            self._reservation(scheduled_at=aware(2026, 3, 16, 15, 0)),
            self._reservation(status=StatusChoices.CANCELLED),
            self._reservation(status=StatusChoices.NO_SHOW),
            self._reservation(status=StatusChoices.ATTENDED),
        )
        with patch("django.utils.timezone.now", return_value=frozen):
            for reservation in cases:
                with self.subTest(status=reservation.status, when=reservation.scheduled_at):
                    response = self.client.get(
                        reverse("reservas:detalle", kwargs={"pk": reservation.pk})
                    )
                    self.assertContains(response, "Esta reserva no tiene atención.")
                    self.assertNotContains(response, "Esta reserva todavía no tiene atención.")
                    self.assertNotContains(response, "Crear atención")

    def test_inactive_client_does_not_hide_create_attention(self):
        self.client_record.is_active = False
        self.client_record.save(update_fields=["is_active", "updated_at"])
        reservation = self._reservation()
        frozen = aware(2026, 3, 15, 10, 0)
        with patch("django.utils.timezone.now", return_value=frozen):
            response = self.client.get(
                reverse("reservas:detalle", kwargs={"pk": reservation.pk})
            )

        self.assertContains(response, "Esta reserva todavía no tiene atención.")
        self.assertContains(response, "Crear atención")

    def test_list_filters_by_client_date_and_status(self):
        other = Client.objects.create(first_name="Beatriz", last_name="Diaz", phone="+595981000")
        self._reservation()
        self._reservation(
            client=other,
            scheduled_at=aware(2026, 3, 16, 0, 30),
            status=StatusChoices.CANCELLED,
        )
        self._reservation(
            scheduled_at=aware(2026, 3, 15, 23, 30),
            status=StatusChoices.CONFIRMED,
        )

        by_client = self.client.get(
            reverse("reservas:lista"),
            {"q": "981555"},
            follow=True,
        )
        self.assertContains(by_client, "Gomez, Ana")
        self.assertNotContains(by_client, "Diaz, Beatriz")

        by_document = self.client.get(
            reverse("reservas:lista"),
            {"q": "1234567"},
            follow=True,
        )
        self.assertContains(by_document, "Gomez, Ana")
        self.assertNotContains(by_document, "Diaz, Beatriz")

        by_date = self.client.get(
            reverse("reservas:lista"),
            {"fecha": "2026-03-15"},
            follow=True,
        )
        self.assertContains(by_date, "Gomez, Ana")
        self.assertNotContains(by_date, "Diaz, Beatriz")

        by_status = self.client.get(
            reverse("reservas:lista"),
            {"estado": StatusChoices.CANCELLED},
            follow=True,
        )
        self.assertContains(by_status, "Diaz, Beatriz")
        self.assertNotContains(by_status, "Gomez, Ana")

    def test_list_pagination_keeps_the_query(self):
        listed = Client.objects.create(first_name="Nombre", last_name="Lista")
        for index in range(26):
            Reservation.objects.create(
                client=listed,
                scheduled_at=aware(2026, 4, 1, 9, 0),
                status=StatusChoices.CONFIRMED,
            )

        page = self.client.get(
            reverse("reservas:lista"),
            {"q": "Lista", "page": 2},
            follow=True,
        )
        self.assertEqual(page.context["page_obj"].number, 2)
        self.assertEqual(page.context["page_obj"].paginator.per_page, 10)
        self.assertContains(page, "q=Lista")
        self.assertContains(page, "page=1")

    def test_page_size_keeps_the_filters_and_drops_the_page(self):
        self._reservation(status=StatusChoices.CONFIRMED)

        response = self.client.get(
            reverse("reservas:lista"),
            {
                "q": "Gomez",
                "fecha": "2026-03-15",
                "estado": StatusChoices.CONFIRMED,
                "page": "3",
                "page_size": "20",
            },
        )
        mostrar = form_html(response.content, 'aria-label="Mostrar"')
        search = form_html(response.content, 'role="search"')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            input_values(mostrar),
            {"q": ["Gomez"], "fecha": ["2026-03-15"], "estado": ["confirmed"]},
        )
        self.assertEqual(option_values(mostrar), ["10", "15", "20"])
        self.assertEqual(selected_options(mostrar), ["20"])
        self.assertNotIn("page", input_values(mostrar))
        self.assertEqual(input_values(search)["page_size"], ["20"])
        self.assertEqual(input_values(search)["q"], ["Gomez"])
        self.assertEqual(input_values(search)["fecha"], ["2026-03-15"])
        self.assertIn('value="confirmed" selected', search)
        self.assertNotIn("page", input_values(search))

    def test_opening_and_leaving_a_reservation_uses_ten_rows(self):
        calendar_href = f'href="{reverse("reservas:calendario")}"'
        created = self.client.get(reverse("reservas:nueva"))
        self.assertContains(created, f"{calendar_href}>Reservas</a>")
        self.assertContains(created, f"{calendar_href}>Volver</a>")

        reservation = self._reservation()
        detail_url = reverse("reservas:detalle", kwargs={"pk": reservation.pk})
        detail = self.client.get(detail_url)
        self.assertContains(detail, f"{calendar_href}>Reservas</a>")

        listed = self.client.get(reverse("reservas:lista"), follow=True)
        list_path = f'{reverse("reservas:lista")}?page_size=10'
        list_href = f'href="{list_path}"'
        self.assertContains(listed, f'href="{detail_url}?volver=')
        from_list = self.client.get(detail_url, {"volver": list_path})
        self.assertContains(from_list, f"{list_href}>Reservas</a>")

        edited = self.client.get(reverse("reservas:editar", kwargs={"pk": reservation.pk}))
        self.assertContains(edited, f"{calendar_href}>Reservas</a>")
        self.assertContains(edited, f'href="{detail_url}">Volver</a>')
        self.assertNotContains(edited, f'href="{detail_url}?page_size=')

    def test_delete_removes_a_reservation_without_performed_services(self):
        reservation = self._reservation()
        response = self.client.post(
            reverse("reservas:eliminar", kwargs={"pk": reservation.pk})
        )

        self.assertRedirects(response, reverse("reservas:calendario"))
        self.assertFalse(Reservation.objects.filter(pk=reservation.pk).exists())

    def test_delete_is_blocked_when_there_are_performed_services(self):
        reservation = self._reservation()
        with patch.object(Reservation, "has_performed_services", return_value=True):
            response = self.client.post(
                reverse("reservas:eliminar", kwargs={"pk": reservation.pk}),
                follow=True,
            )

        self.assertContains(
            response,
            "No se puede eliminar esta reserva porque ya tiene una atención.",
        )
        self.assertTrue(Reservation.objects.filter(pk=reservation.pk).exists())

    def test_delete_rejects_get(self):
        reservation = self._reservation()
        response = self.client.get(reverse("reservas:eliminar", kwargs={"pk": reservation.pk}))
        self.assertEqual(response.status_code, 405)

    def test_client_delete_is_blocked_by_a_reservation(self):
        self._reservation()
        response = self.client.post(
            reverse("clientes:eliminar", kwargs={"pk": self.client_record.pk}),
            follow=True,
        )

        self.assertContains(response, "Podés desactivarla")
        self.assertTrue(Client.objects.filter(pk=self.client_record.pk).exists())


class ClientPickerTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("visitante", password="clave-segura")
        self.client.force_login(self.user)
        self.client_record = Client.objects.create(
            first_name="Ana",
            last_name="Gomez",
            identification_number="1234567",
            phone="+595981555",
        )

    def test_search_matches_name_document_and_phone(self):
        Client.objects.create(first_name="Beatriz", last_name="Diaz", phone="+595981000")

        for query in ("Ana", "Gomez", "1234567", "981555"):
            response = self.client.get(
                reverse("reservas:clientas_buscar"),
                {"client_q": query},
                HTTP_HX_REQUEST="true",
            )
            self.assertContains(response, "Gomez, Ana", count=1)
            self.assertNotContains(response, "Diaz, Beatriz")
            self.assertNotContains(response, "<!DOCTYPE html>")
            html = response.content.decode()
            self.assertLess(html.index("Gomez, Ana"), html.index("+ Crear nueva clienta"))

        empty = self.client.get(
            reverse("reservas:clientas_buscar"),
            {"client_q": ""},
            HTTP_HX_REQUEST="true",
        )
        self.assertNotContains(empty, "+ Crear nueva clienta")
        self.assertNotContains(empty, "Gomez, Ana")

        no_match = self.client.get(
            reverse("reservas:clientas_buscar"),
            {"client_q": "no-existe"},
            HTTP_HX_REQUEST="true",
        )
        self.assertContains(no_match, "No hay clientas que coincidan.")
        self.assertContains(no_match, "+ Crear nueva clienta")
        self.assertNotContains(no_match, "Gomez, Ana")
        self.assertNotContains(no_match, "No se pudieron buscar las clientas.")

    def test_a_failed_client_search_can_be_retried_without_looking_empty(self):
        page = self.client.get(reverse("reservas:nueva"))
        html = page.content.decode()
        failure = html.split('id="client-search-failure"', 1)[1].split("</template>", 1)[0]

        self.assertIn("No se pudieron buscar las clientas.", failure)
        self.assertIn("Reintentar", failure)
        self.assertIn(
            f'hx-get="{reverse("reservas:clientas_buscar")}"',
            failure,
        )
        self.assertIn('hx-target="#client-search-results"', failure)
        self.assertIn("+ Crear nueva clienta", failure)
        self.assertIn(f'hx-get="{reverse("reservas:clienta_nueva")}"', failure)
        self.assertIn("htmx.process", html)
        self.assertNotIn("No hay clientas que coincidan.", failure)

    def test_select_replaces_the_picker_with_that_client(self):
        response = self.client.get(
            reverse("reservas:clienta_seleccionar", kwargs={"pk": self.client_record.pk}),
            HTTP_HX_REQUEST="true",
        )

        self.assertContains(response, 'id="reservation-client-picker"')
        self.assertNotContains(response, "Seleccionada:")
        self.assertContains(response, 'value="Gomez, Ana"')
        self.assertContains(response, "Quitar clienta")
        self.assertContains(response, f'value="{self.client_record.pk}"')

    def test_modal_creates_a_client_with_name_and_phone_and_selects_her(self):
        response = self.client.post(
            reverse("reservas:clienta_nueva"),
            {
                "first_name": "Carla",
                "last_name": "Lopez",
                "phone": "0981123456",
            },
            HTTP_HX_REQUEST="true",
        )
        created = Client.objects.get(first_name="Carla", last_name="Lopez")

        self.assertEqual(response.headers["HX-Trigger-After-Settle"], "closeNewClientModal")
        self.assertEqual(response.headers["HX-Reswap"], "none")
        self.assertNotIn("HX-Trigger", response.headers)
        self.assertContains(response, "hx-swap-oob")
        self.assertNotContains(response, "Seleccionada:")
        self.assertContains(response, 'value="Lopez, Carla"')
        self.assertContains(response, "Quitar clienta")
        self.assertContains(response, f'value="{created.pk}"')
        self.assertEqual(created.email, "")
        self.assertEqual(created.phone, "0981123456")
        self.assertFalse(created.marketing_consent)
        self.assertFalse(Reservation.objects.exists())

    def test_modal_validation_error_keeps_the_form_open(self):
        response = self.client.post(
            reverse("reservas:clienta_nueva"),
            {"first_name": "   ", "last_name": "Lopez", "phone": "+595981"},
            HTTP_HX_REQUEST="true",
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("HX-Trigger", response.headers)
        self.assertNotIn("HX-Trigger-After-Settle", response.headers)
        self.assertNotIn("HX-Reswap", response.headers)
        self.assertContains(response, 'id="id_first_name-error"')
        self.assertContains(response, 'id="id_phone-error"')
        self.assertContains(response, 'id="new-client-modal-body"', count=0)
        self.assertFalse(Client.objects.filter(last_name="Lopez").exists())
        self.assertFalse(Reservation.objects.exists())


class ReservationAdminTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser("admin", "admin@example.com", "password")
        self.client.force_login(self.user)
        self.client_record = Client.objects.create(first_name="Ana", last_name="Gomez")

    def test_admin_can_still_edit_a_reservation_that_has_an_attention(self):
        reservation = Reservation.objects.create(
            client=self.client_record,
            scheduled_at=aware(2026, 3, 15, 15, 0),
            status=StatusChoices.ATTENDED,
            attended_at=aware(2026, 3, 15, 16, 30),
            notes="Ventana",
        )
        professional = Professional.objects.create(
            first_name="Lucia",
            last_name="Benitez",
            identification_number="4455667",
            phone="+595981100",
            email="lucia@example.com",
        )
        PerformedService.objects.create(
            client=self.client_record,
            reservation=reservation,
            professional=professional,
            performed_at=aware(2026, 3, 15, 16, 30),
        )

        change_url = reverse("admin:reservations_reservation_change", args=[reservation.pk])
        edited = self.client.post(
            change_url,
            {
                "client": self.client_record.pk,
                "scheduled_at_0": "2026-03-15",
                "scheduled_at_1": "15:00:00",
                "status": StatusChoices.ATTENDED,
                "deposit_gs": "0",
                "notes": "Desde el admin",
            },
        )
        reservation.refresh_from_db()

        self.assertRedirects(edited, reverse("admin:reservations_reservation_changelist"))
        self.assertEqual(reservation.notes, "Desde el admin")
        self.assertEqual(reservation.status, StatusChoices.ATTENDED)
        self.assertEqual(timezone.localtime(reservation.attended_at), aware(2026, 3, 15, 16, 30))


class ReservationCalendarTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("visitante", password="clave-segura")
        self.client.force_login(self.user)
        self.client_record = Client.objects.create(first_name="Ana", last_name="Gomez")
        patcher = patch(
            "reservations.views.timezone.localdate",
            return_value=date(2026, 12, 18),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _client(self, first_name, last_name):
        return Client.objects.create(first_name=first_name, last_name=last_name)

    def _reservation(self, **kwargs):
        values = {
            "client": self.client_record,
            "scheduled_at": aware(2026, 12, 18, 9, 30),
            "status": StatusChoices.CONFIRMED,
        }
        values.update(kwargs)
        return Reservation.objects.create(**values)

    def _day_cell(self, response, iso):
        html = response.content.decode()
        marker = f'id="dia-{iso}"'
        self.assertIn(marker, html)
        fragment = html.split(marker, 1)[1]
        fragment = fragment.split('id="dia-', 1)[0]
        fragment = fragment.split("</main>", 1)[0]
        return fragment

    def _hour_row(self, response, hour):
        html = response.content.decode()
        marker = f'id="hora-{hour}"'
        self.assertIn(marker, html)
        return html.split(marker, 1)[1].split("</tr>", 1)[0]

    def _week_cells(self, response, hour):
        return self._hour_row(response, hour).split("<td")[1:]

    def _crumbs(self, response):
        html = response.content.decode()
        return html.split('aria-label="Migas de pan"', 1)[1].split("</nav>", 1)[0]

    def test_anonymous_user_goes_to_login(self):
        self.client.logout()
        response = self.client.get(reverse("reservas:calendario"))

        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response.url)

    def test_list_opens_todays_month_and_calendar_returns_to_the_list(self):
        self._reservation()
        self._reservation(
            client=self._client("Beatriz", "Diaz"),
            scheduled_at=aware(2026, 3, 15, 10, 0),
        )
        listed = self.client.get(reverse("reservas:lista"), follow=True)

        self.assertContains(listed, f'href="{reverse("reservas:calendario")}"')
        self.assertContains(listed, ">Calendario<")

        opened = self.client.get(reverse("reservas:calendario"))

        self.assertContains(opened, "Diciembre 2026")
        self.assertContains(opened, "Gomez, Ana")
        self.assertNotContains(opened, "Diaz, Beatriz")
        self.assertContains(opened, f'href="{reverse("reservas:lista")}"')
        self.assertContains(opened, ">Listado<")

    def test_menu_opens_the_calendar(self):
        response = self.client.get(reverse("reservas:calendario"))
        nav = response.content.decode().split('aria-label="Navegación principal"', 1)[1]
        nav = nav.split("</aside>", 1)[0]
        reservas = nav.split(">Reservas<", 1)[0]

        self.assertIn(f'href="{reverse("reservas:calendario")}"', reservas)
        self.assertIn("active", reservas)
        self.assertNotIn(default_list_url("reservas:lista"), reservas)

    def test_month_shows_confirmed_and_attended_without_notes(self):
        self._reservation(notes="Traer referencia de color")
        self._reservation(
            scheduled_at=aware(2026, 12, 18, 11, 0),
            status=StatusChoices.ATTENDED,
        )
        response = self.client.get(reverse("reservas:calendario"))
        cell = self._day_cell(response, "2026-12-18")

        self.assertIn("09:30", cell)
        self.assertIn("11:00", cell)
        self.assertIn("Gomez, Ana", cell)
        self.assertIn("Confirmada", cell)
        self.assertIn("Atendida", cell)
        self.assertIn("bg-blue-lt", cell)
        self.assertIn("bg-success-lt", cell)
        self.assertNotContains(response, "Traer referencia de color")

    def test_cancelled_and_missed_stay_off_the_calendar(self):
        self._reservation()
        self._reservation(
            client=self._client("Carla", "Ruiz"),
            scheduled_at=aware(2026, 12, 18, 12, 0),
            status=StatusChoices.CANCELLED,
        )
        self._reservation(
            client=self._client("Dora", "Silva"),
            scheduled_at=aware(2026, 12, 18, 13, 0),
            status=StatusChoices.NO_SHOW,
        )
        response = self.client.get(reverse("reservas:calendario"))

        self.assertContains(response, "Gomez, Ana")
        self.assertNotContains(response, "Ruiz, Carla")
        self.assertNotContains(response, "Silva, Dora")

    def test_past_confirmed_reservation_stays_confirmed(self):
        self._reservation(scheduled_at=aware(2020, 1, 2, 8, 0))
        response = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "mes", "fecha": "2020-01-02"},
        )
        cell = self._day_cell(response, "2020-01-02")

        self.assertIn("08:00", cell)
        self.assertIn("Confirmada", cell)
        self.assertNotIn("Atendida", cell)

    def test_reservations_are_ordered_by_time_then_creation(self):
        first = self._client("Ada", "Primera")
        second = self._client("Bea", "Segunda")
        third = self._client("Cia", "Tarde")
        self._reservation(client=first, scheduled_at=aware(2026, 12, 2, 10, 0))
        self._reservation(client=second, scheduled_at=aware(2026, 12, 2, 10, 0))
        self._reservation(client=third, scheduled_at=aware(2026, 12, 2, 11, 0))
        for hour in range(8, 20):
            self._reservation(scheduled_at=aware(2026, 12, 18, hour, 0))

        response = self.client.get(reverse("reservas:calendario"))
        same_hour = self._day_cell(response, "2026-12-02")
        full_day = self._day_cell(response, "2026-12-18")

        self.assertLess(same_hour.index("Primera, Ada"), same_hour.index("Segunda, Bea"))
        self.assertLess(same_hour.index("Segunda, Bea"), same_hour.index("Tarde, Cia"))
        self.assertLess(same_hour.index("10:00"), same_hour.index("11:00"))
        self.assertEqual(full_day.count("Gomez, Ana"), 12)
        self.assertNotIn("más", full_day)

    def test_empty_day_shows_only_its_number(self):
        self._reservation()
        response = self.client.get(reverse("reservas:calendario"))
        cell = self._day_cell(response, "2026-12-19")

        self.assertIn(">19<", cell)
        self.assertIn('href="/reservas/calendario/?vista=dia&amp;fecha=2026-12-19"', cell)
        self.assertEqual(cell.count("<a"), 1)
        self.assertNotIn("Gomez, Ana", cell)

    def test_month_includes_neighbor_days_and_their_reservations(self):
        leading = self._client("Luna", "Borde")
        trailing = self._client("Domingo", "Borde")
        before = self._client("Antes", "Fuera")
        after = self._client("Despues", "Fuera")
        self._reservation(client=leading, scheduled_at=aware(2026, 11, 30, 16, 0))
        self._reservation(client=trailing, scheduled_at=aware(2027, 1, 3, 8, 15))
        self._reservation(client=before, scheduled_at=aware(2026, 11, 29, 10, 0))
        self._reservation(client=after, scheduled_at=aware(2027, 1, 4, 10, 0))

        response = self.client.get(reverse("reservas:calendario"))
        november = self._day_cell(response, "2026-11-30")
        january = self._day_cell(response, "2027-01-03")
        in_month = self._day_cell(response, "2026-12-01")

        self.assertIn("16:00", november)
        self.assertIn("Borde, Luna", november)
        self.assertIn("bg-gray-100", november)
        self.assertIn("text-secondary", november)
        self.assertIn("08:15", january)
        self.assertIn("Borde, Domingo", january)
        self.assertIn("bg-gray-100", january)
        self.assertNotIn("bg-gray-100", in_month)
        self.assertNotContains(response, "Fuera, Antes")
        self.assertNotContains(response, "Fuera, Despues")

    def test_today_is_marked(self):
        response = self.client.get(reverse("reservas:calendario"))

        self.assertIn('aria-current="date"', self._day_cell(response, "2026-12-18"))
        self.assertNotIn('aria-current="date"', self._day_cell(response, "2026-12-17"))

    def test_previous_and_next_move_a_month_and_clamp_the_day(self):
        self._reservation(scheduled_at=aware(2026, 2, 28, 9, 0))
        self._reservation(
            client=self._client("Bisiesta", "Febrero"),
            scheduled_at=aware(2024, 2, 29, 9, 0),
        )
        january = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "mes", "fecha": "2026-01-31"},
        )
        leap = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "mes", "fecha": "2024-01-31"},
        )

        self.assertContains(january, "fecha=2026-02-28")
        self.assertContains(january, "fecha=2025-12-31")
        self.assertContains(january, "Enero 2026")
        self.assertContains(leap, "fecha=2024-02-29")

        february = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "mes", "fecha": "2026-02-28"},
        )
        self.assertContains(february, "Febrero 2026")
        self.assertContains(february, "Gomez, Ana")
        self.assertContains(february, "09:00")

    def test_today_control_returns_to_today_and_stays_on_the_month(self):
        self._reservation()
        self._reservation(
            client=self._client("Beatriz", "Diaz"),
            scheduled_at=aware(2026, 3, 15, 10, 0),
        )
        march = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "mes", "fecha": "2026-03-15"},
        )

        self.assertContains(march, "vista=mes")
        self.assertContains(march, "fecha=2026-12-18")
        self.assertContains(march, ">Hoy<")

        today = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "mes", "fecha": "2026-12-18"},
        )
        self.assertContains(today, "Diciembre 2026")
        self.assertContains(today, "Gomez, Ana")
        self.assertNotContains(today, "Diaz, Beatriz")

    def test_missing_or_invalid_address_opens_todays_month(self):
        self._reservation()
        self._reservation(
            client=self._client("Beatriz", "Diaz"),
            scheduled_at=aware(2026, 3, 15, 10, 0),
        )

        for params in (
            {},
            {"fecha": "2026-02-31"},
            {"fecha": "ayer"},
            {"vista": "mes", "fecha": "2026-13-40"},
            {"vista": "agenda", "fecha": "no"},
            {"vista": "semana", "fecha": "2026-02-31"},
            {"vista": "semana"},
            {"vista": "dia", "fecha": "2026-02-31"},
            {"vista": "dia"},
        ):
            opened = self.client.get(reverse("reservas:calendario"), params)
            self.assertContains(opened, "Diciembre 2026")
            self.assertContains(opened, "Gomez, Ana")
            self.assertNotContains(opened, "Diaz, Beatriz")

    def test_unknown_view_opens_the_month_of_a_valid_date(self):
        self._reservation()
        self._reservation(
            client=self._client("Beatriz", "Diaz"),
            scheduled_at=aware(2026, 3, 15, 10, 0),
        )

        for params in (
            {"vista": "agenda", "fecha": "2026-03-15"},
            {"fecha": "2026-03-15"},
            {"vista": "mes", "fecha": "2026-03-15"},
        ):
            opened = self.client.get(reverse("reservas:calendario"), params)
            self.assertContains(opened, "Marzo 2026")
            self.assertContains(opened, "Diaz, Beatriz")
            self.assertNotContains(opened, "Gomez, Ana")
            self.assertContains(opened, "vista=mes")

    def test_opening_a_reservation_returns_to_that_month(self):
        reservation = self._reservation(
            scheduled_at=aware(2026, 3, 15, 15, 0),
            notes="Traer referencia de color",
        )
        calendar = "/reservas/calendario/?vista=mes&fecha=2026-03-15"
        opened = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "mes", "fecha": "2026-03-15"},
        )
        needle = f'{reverse("reservas:detalle", kwargs={"pk": reservation.pk})}?volver='
        html = opened.content.decode()
        self.assertIn(needle, html)
        href = html[html.index(needle):].split('"', 1)[0].replace("&amp;", "&")

        detail = self.client.get(href)
        crumbs = self._crumbs(detail)

        self.assertIn(f'href="{calendar}"'.replace("&", "&amp;"), crumbs)
        self.assertContains(detail, "Traer referencia de color")
        self.assertContains(detail, "Atendida el")
        self.assertContains(detail, "Eliminar")
        self.assertContains(detail, "Esta reserva todavía no tiene atención.")

    def test_detail_without_a_valid_return_goes_back_to_the_calendar(self):
        reservation = self._reservation()
        detail_url = reverse("reservas:detalle", kwargs={"pk": reservation.pk})
        listed = self.client.get(reverse("reservas:lista"), follow=True)
        list_href = default_list_url("reservas:lista")
        calendar_href = reverse("reservas:calendario")

        self.assertContains(listed, f'href="{detail_url}?volver=')
        self.assertContains(listed, "volver=")

        from_list = self.client.get(detail_url, {"volver": list_href})
        self.assertIn(f'href="{list_href}"', self._crumbs(from_list))

        plain = self.client.get(detail_url)
        self.assertIn(f'href="{calendar_href}"', self._crumbs(plain))

        for raw in (
            "https://evil.example/reservas/calendario/?vista=mes&fecha=2026-12-18",
            "//evil.example/reservas/calendario/",
            "/admin/",
            "/reservas/1/",
            "/reservas/calendario/?vista=mes&fecha=2026-12-18&next=https://evil.example",
            "/reservas/?page_size=10&next=https://evil.example",
        ):
            response = self.client.get(detail_url, {"volver": raw})
            crumbs = self._crumbs(response)
            self.assertNotIn("evil.example", response.content.decode())
            if "vista=mes" in raw and "next=" in raw:
                self.assertIn("fecha=2026-12-18", crumbs)
                self.assertIn("vista=mes", crumbs)
                self.assertNotIn("next=", crumbs)
            elif raw.startswith("/reservas/?page_size=10"):
                self.assertIn(f'href="{list_href}"', crumbs)
                self.assertNotIn("next=", crumbs)
            else:
                self.assertIn(f'href="{calendar_href}"', crumbs)

    def test_calendar_has_create_action_and_does_not_search(self):
        listed = self.client.get(reverse("reservas:lista"), follow=True)
        calendar = self.client.get(reverse("reservas:calendario"))

        self.assertContains(listed, "Nueva reserva")
        self.assertContains(listed, 'name="q"')
        self.assertContains(listed, 'name="estado"')
        self.assertContains(calendar, "Nueva reserva")
        self.assertContains(calendar, f'href="{reverse("reservas:nueva")}"')
        self.assertNotContains(calendar, 'name="q"')
        self.assertNotContains(calendar, 'name="estado"')
        self.assertNotContains(calendar, "Buscar")

    def test_hours_are_read_in_buenos_aires(self):
        self._reservation(scheduled_at=aware(2026, 12, 17, 23, 30))
        self._reservation(scheduled_at=aware(2026, 12, 18, 0, 30))
        response = self.client.get(reverse("reservas:calendario"))
        late = self._day_cell(response, "2026-12-17")
        early = self._day_cell(response, "2026-12-18")

        self.assertIn("23:30", late)
        self.assertNotIn("00:30", late)
        self.assertIn("00:30", early)
        self.assertNotIn("23:30", early)

    def test_week_runs_monday_to_sunday_around_the_reference_date(self):
        response = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "semana", "fecha": "2026-12-18"},
        )
        html = response.content.decode()

        for iso in (
            "2026-12-14",
            "2026-12-15",
            "2026-12-16",
            "2026-12-17",
            "2026-12-18",
            "2026-12-19",
            "2026-12-20",
        ):
            self.assertIn(f'id="dia-{iso}"', html)
        self.assertNotIn('id="dia-2026-12-13"', html)
        self.assertNotIn('id="dia-2026-12-21"', html)
        self.assertIn(">14<", self._day_cell(response, "2026-12-14"))
        self.assertIn(">20<", self._day_cell(response, "2026-12-20"))

        spanning = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "semana", "fecha": "2026-12-31"},
        )
        spanning_html = spanning.content.decode()
        self.assertIn('id="dia-2026-12-28"', spanning_html)
        self.assertIn('id="dia-2027-01-03"', spanning_html)
        self.assertNotIn('id="dia-2026-12-27"', spanning_html)
        self.assertNotIn('id="dia-2027-01-04"', spanning_html)

    def test_week_rows_follow_that_weeks_reservations(self):
        first = self._client("Ada", "Primera")
        second = self._client("Bea", "Segunda")
        third = self._client("Cia", "Casi")
        attended = self._client("Dora", "Tarde")
        outside = self._client("Eva", "Fuera")
        cancelled = self._client("Fina", "Cancelada")
        missed = self._client("Gala", "Ausente")
        self._reservation(
            client=first,
            scheduled_at=aware(2026, 12, 14, 9, 30),
            notes="Traer referencia de color",
        )
        self._reservation(client=second, scheduled_at=aware(2026, 12, 14, 9, 30))
        self._reservation(client=third, scheduled_at=aware(2026, 12, 14, 9, 45))
        self._reservation(
            client=attended,
            scheduled_at=aware(2026, 12, 16, 11, 15),
            status=StatusChoices.ATTENDED,
        )
        self._reservation(client=outside, scheduled_at=aware(2026, 12, 13, 7, 0))
        self._reservation(
            client=cancelled,
            scheduled_at=aware(2026, 12, 14, 8, 0),
            status=StatusChoices.CANCELLED,
        )
        self._reservation(
            client=missed,
            scheduled_at=aware(2026, 12, 16, 12, 0),
            status=StatusChoices.NO_SHOW,
        )

        response = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "semana", "fecha": "2026-12-18"},
        )
        html = response.content.decode()
        monday = self._week_cells(response, "09")[0]
        wednesday = self._week_cells(response, "11")[2]
        empty_hour = self._hour_row(response, "10")

        self.assertIn("09:00", self._hour_row(response, "09"))
        self.assertIn("09:30", monday)
        self.assertLess(monday.index("Primera, Ada"), monday.index("Segunda, Bea"))
        self.assertLess(monday.index("Segunda, Bea"), monday.index("Casi, Cia"))
        self.assertIn("Confirmada", monday)
        self.assertIn("bg-blue-lt", monday)
        self.assertIn("11:15", wednesday)
        self.assertIn("Tarde, Dora", wednesday)
        self.assertIn("Atendida", wednesday)
        self.assertIn("bg-success-lt", wednesday)
        self.assertNotIn("<a", empty_hour)
        self.assertNotIn('id="hora-08"', html)
        self.assertNotIn('id="hora-07"', html)
        self.assertNotIn('id="hora-12"', html)
        self.assertNotIn("Fuera, Eva", html)
        self.assertNotIn("Cancelada, Fina", html)
        self.assertNotIn("Ausente, Gala", html)
        self.assertNotContains(response, "Traer referencia de color")
        self.assertNotContains(response, "No hay reservas esta semana.")

    def test_empty_week_day_shows_its_number_and_an_empty_column(self):
        self._reservation(scheduled_at=aware(2026, 12, 14, 9, 30))
        response = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "semana", "fecha": "2026-12-18"},
        )
        tuesday = self._day_cell(response, "2026-12-15")
        column = self._week_cells(response, "09")[1]

        self.assertIn(">15<", tuesday)
        self.assertNotIn("<a", column)
        self.assertNotIn("Gomez, Ana", column)

    def test_empty_week_shows_seven_days_and_no_hour_rows(self):
        self._reservation(
            client=self._client("Beatriz", "Diaz"),
            scheduled_at=aware(2026, 12, 21, 9, 0),
        )
        self._reservation(
            client=self._client("Fina", "Cancelada"),
            scheduled_at=aware(2026, 12, 16, 8, 0),
            status=StatusChoices.CANCELLED,
        )
        response = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "semana", "fecha": "2026-12-18"},
        )
        html = response.content.decode()

        for iso, number in (
            ("2026-12-14", "14"),
            ("2026-12-15", "15"),
            ("2026-12-16", "16"),
            ("2026-12-17", "17"),
            ("2026-12-18", "18"),
            ("2026-12-19", "19"),
            ("2026-12-20", "20"),
        ):
            self.assertIn(f">{number}<", self._day_cell(response, iso))
        self.assertContains(response, "No hay reservas esta semana.")
        self.assertNotIn('id="hora-', html)
        self.assertNotContains(response, "Diaz, Beatriz")
        self.assertNotContains(response, "Cancelada, Fina")

    def test_today_is_marked_on_the_week(self):
        current = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "semana", "fecha": "2026-12-18"},
        )
        other = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "semana", "fecha": "2026-03-15"},
        )

        self.assertIn('aria-current="date"', self._day_cell(current, "2026-12-18"))
        self.assertNotIn('aria-current="date"', self._day_cell(current, "2026-12-17"))
        self.assertNotIn('aria-current="date"', other.content.decode())

    def test_switching_view_keeps_the_date_and_the_week_moves_by_one(self):
        self._reservation()
        self._reservation(
            client=self._client("Beatriz", "Diaz"),
            scheduled_at=aware(2026, 3, 15, 10, 0),
        )
        self._reservation(
            client=self._client("Carla", "Previa"),
            scheduled_at=aware(2026, 3, 8, 10, 0),
        )
        month = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "mes", "fecha": "2026-03-15"},
        )
        week = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "semana", "fecha": "2026-03-15"},
        )

        self.assertContains(
            month,
            'href="/reservas/calendario/?vista=semana&amp;fecha=2026-03-15"',
        )
        self.assertContains(month, ">Semana<")
        self.assertContains(
            week,
            'href="/reservas/calendario/?vista=mes&amp;fecha=2026-03-15"',
        )
        self.assertContains(week, ">Mes<")
        self.assertContains(week, "Diaz, Beatriz")
        self.assertNotContains(week, "Gomez, Ana")
        self.assertContains(week, "vista=semana&amp;fecha=2026-03-08")
        self.assertContains(week, "vista=semana&amp;fecha=2026-03-22")
        self.assertContains(week, "vista=semana&amp;fecha=2026-12-18")

        previous = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "semana", "fecha": "2026-03-08"},
        )
        today = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "semana", "fecha": "2026-12-18"},
        )

        self.assertContains(previous, "Previa, Carla")
        self.assertNotContains(previous, "Diaz, Beatriz")
        self.assertContains(previous, "vista=semana")
        self.assertContains(today, "Gomez, Ana")
        self.assertNotContains(today, "Diaz, Beatriz")

    def test_week_across_months_lists_both_sides(self):
        self._reservation(scheduled_at=aware(2026, 12, 28, 16, 0))
        self._reservation(
            client=self._client("Domingo", "Borde"),
            scheduled_at=aware(2027, 1, 3, 8, 15),
        )
        self._reservation(
            client=self._client("Antes", "Fuera"),
            scheduled_at=aware(2026, 12, 27, 10, 0),
        )
        response = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "semana", "fecha": "2026-12-31"},
        )
        monday = self._week_cells(response, "16")[0]
        sunday = self._week_cells(response, "08")[6]

        self.assertIn("16:00", monday)
        self.assertIn("Gomez, Ana", monday)
        self.assertIn("08:15", sunday)
        self.assertIn("Borde, Domingo", sunday)
        self.assertNotContains(response, "Fuera, Antes")

    def test_opening_a_reservation_returns_to_that_week(self):
        reservation = self._reservation(
            scheduled_at=aware(2026, 3, 15, 15, 0),
            notes="Traer referencia de color",
        )
        calendar = "/reservas/calendario/?vista=semana&fecha=2026-03-15"
        opened = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "semana", "fecha": "2026-03-15"},
        )
        needle = f'{reverse("reservas:detalle", kwargs={"pk": reservation.pk})}?volver='
        html = opened.content.decode()
        self.assertIn(needle, html)
        href = html[html.index(needle):].split('"', 1)[0].replace("&amp;", "&")

        detail = self.client.get(href)
        crumbs = self._crumbs(detail)

        self.assertIn(f'href="{calendar}"'.replace("&", "&amp;"), crumbs)
        self.assertContains(detail, "Traer referencia de color")
        self.assertContains(detail, "Eliminar")

    def test_week_hours_are_read_in_buenos_aires(self):
        self._reservation(scheduled_at=aware(2026, 12, 17, 23, 30))
        self._reservation(scheduled_at=aware(2026, 12, 18, 0, 30))
        response = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "semana", "fecha": "2026-12-18"},
        )
        thursday = self._week_cells(response, "23")[3]
        friday = self._week_cells(response, "00")[4]

        self.assertIn("23:30", thursday)
        self.assertNotIn("00:30", thursday)
        self.assertIn("00:30", friday)
        self.assertNotIn("23:30", friday)

    def test_week_scrolls_sideways_and_keeps_a_readable_day(self):
        self._reservation(scheduled_at=aware(2026, 12, 14, 9, 30))
        response = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "semana", "fecha": "2026-12-18"},
        )
        html = response.content.decode()
        monday = self._week_cells(response, "09")[0]

        self.assertLess(html.index("overflow-x-auto"), html.index('id="dia-2026-12-14"'))
        self.assertIn("flex-wrap", monday)
        self.assertIn("bg-blue-lt", monday)
        css = open("static/css/app.css", encoding="utf-8").read().split(".calendar-week {", 1)[1]
        self.assertIn("min-width: 9rem", css)

    def test_day_lists_confirmed_and_attended_with_notes_in_order(self):
        first = self._client("Ada", "Primera")
        second = self._client("Bea", "Segunda")
        later = self._client("Cia", "Tarde")
        cancelled = self._client("Fina", "Cancelada")
        missed = self._client("Gala", "Ausente")
        other_day = self._client("Eva", "Otro")
        self._reservation(
            client=first,
            scheduled_at=aware(2026, 12, 18, 9, 30),
            notes="Traer referencia de color",
        )
        self._reservation(client=second, scheduled_at=aware(2026, 12, 18, 9, 30))
        self._reservation(
            client=later,
            scheduled_at=aware(2026, 12, 18, 11, 0),
            status=StatusChoices.ATTENDED,
            notes="   ",
        )
        self._reservation(
            client=cancelled,
            scheduled_at=aware(2026, 12, 18, 8, 0),
            status=StatusChoices.CANCELLED,
            notes="No viene",
        )
        self._reservation(
            client=missed,
            scheduled_at=aware(2026, 12, 18, 12, 0),
            status=StatusChoices.NO_SHOW,
        )
        self._reservation(client=other_day, scheduled_at=aware(2026, 12, 19, 9, 0))

        response = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "dia", "fecha": "2026-12-18"},
        )
        html = response.content.decode()
        without_notes = html.split("Segunda, Bea", 1)[1].split("Tarde, Cia", 1)[0]
        blank_notes = html.split("Tarde, Cia", 1)[1].split("</main>", 1)[0]

        self.assertLess(html.index("09:30"), html.index("11:00"))
        self.assertLess(html.index("Primera, Ada"), html.index("Segunda, Bea"))
        self.assertLess(html.index("Segunda, Bea"), html.index("Tarde, Cia"))
        self.assertIn("Confirmada", html)
        self.assertIn("bg-blue-lt", html)
        self.assertIn("Atendida", html)
        self.assertIn("bg-success-lt", html)
        self.assertIn("Traer referencia de color", html)
        self.assertNotIn("calendar-reservation-notes", without_notes)
        self.assertNotIn("calendar-reservation-notes", blank_notes)
        self.assertEqual(html.count("calendar-reservation-notes"), 1)
        self.assertNotIn("Cancelada, Fina", html)
        self.assertNotIn("Ausente, Gala", html)
        self.assertNotIn("Otro, Eva", html)
        self.assertNotIn("No viene", html)

    def test_empty_day_says_there_are_no_reservations(self):
        self._reservation(scheduled_at=aware(2026, 12, 19, 9, 0))
        self._reservation(
            client=self._client("Fina", "Cancelada"),
            scheduled_at=aware(2026, 12, 18, 8, 0),
            status=StatusChoices.CANCELLED,
        )
        response = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "dia", "fecha": "2026-12-18"},
        )

        self.assertContains(response, "No hay reservas este día.")
        self.assertNotContains(response, "Gomez, Ana")
        self.assertNotContains(response, "Cancelada, Fina")

    def test_today_is_marked_on_the_day(self):
        current = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "dia", "fecha": "2026-12-18"},
        )
        other = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "dia", "fecha": "2026-03-15"},
        )

        self.assertIn('aria-current="date"', current.content.decode())
        self.assertNotIn('aria-current="date"', other.content.decode())

    def test_day_navigation_keeps_the_date_and_moves_one_day(self):
        self._reservation()
        self._reservation(
            client=self._client("Beatriz", "Diaz"),
            scheduled_at=aware(2026, 3, 15, 10, 0),
        )
        self._reservation(
            client=self._client("Carla", "Previa"),
            scheduled_at=aware(2026, 3, 14, 10, 0),
        )
        month = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "mes", "fecha": "2026-03-15"},
        )
        week = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "semana", "fecha": "2026-03-15"},
        )
        day = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "dia", "fecha": "2026-03-15"},
        )

        self.assertContains(
            month,
            'href="/reservas/calendario/?vista=dia&amp;fecha=2026-03-15"',
        )
        self.assertContains(month, ">Día<")
        self.assertContains(
            week,
            'href="/reservas/calendario/?vista=dia&amp;fecha=2026-03-15"',
        )
        self.assertContains(
            day,
            'href="/reservas/calendario/?vista=semana&amp;fecha=2026-03-15"',
        )
        self.assertContains(
            day,
            'href="/reservas/calendario/?vista=mes&amp;fecha=2026-03-15"',
        )
        self.assertContains(day, ">Mes<")
        self.assertContains(day, "Diaz, Beatriz")
        self.assertNotContains(day, "Gomez, Ana")
        self.assertContains(day, "vista=dia&amp;fecha=2026-03-14")
        self.assertContains(day, "vista=dia&amp;fecha=2026-03-16")
        self.assertContains(day, "vista=dia&amp;fecha=2026-12-18")
        controls = day.content.decode().split('class="btn-list me-3"', 1)[1].split("</div>", 1)[0]
        self.assertIn('aria-current="page"', controls.split(">Día<", 1)[0])
        self.assertNotIn('aria-current="page"', controls.split(">Mes<", 1)[0])

        previous = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "dia", "fecha": "2026-03-14"},
        )
        today = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "dia", "fecha": "2026-12-18"},
        )

        self.assertContains(previous, "Previa, Carla")
        self.assertNotContains(previous, "Diaz, Beatriz")
        self.assertContains(previous, "vista=dia")
        self.assertContains(today, "Gomez, Ana")
        self.assertNotContains(today, "Diaz, Beatriz")
        self.assertContains(today, "vista=dia&amp;fecha=2026-12-18")

    def test_day_number_opens_that_day_even_when_empty(self):
        self._reservation(
            client=self._client("Beatriz", "Diaz"),
            scheduled_at=aware(2026, 3, 15, 10, 0),
        )
        month = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "mes", "fecha": "2026-03-15"},
        )
        empty = self._day_cell(month, "2026-03-16")
        occupied = self._day_cell(month, "2026-03-15")
        neighbor = self._day_cell(month, "2026-02-23")
        week = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "semana", "fecha": "2026-03-15"},
        )

        self.assertIn('href="/reservas/calendario/?vista=dia&amp;fecha=2026-03-16"', empty)
        self.assertIn(">16<", empty)
        self.assertNotIn("Diaz, Beatriz", empty)
        self.assertIn('href="/reservas/calendario/?vista=dia&amp;fecha=2026-03-15"', occupied)
        self.assertIn('href="/reservas/calendario/?vista=dia&amp;fecha=2026-02-23"', neighbor)
        self.assertIn(
            'href="/reservas/calendario/?vista=dia&amp;fecha=2026-03-15"',
            self._day_cell(week, "2026-03-15"),
        )

        opened = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "dia", "fecha": "2026-03-16"},
        )
        self.assertContains(opened, "No hay reservas este día.")
        self.assertNotContains(opened, "Diaz, Beatriz")

    def test_opening_a_reservation_returns_to_that_day_and_keeps_the_ficha(self):
        reservation = self._reservation(
            scheduled_at=aware(2026, 3, 15, 15, 0),
            status=StatusChoices.ATTENDED,
            attended_at=aware(2026, 3, 15, 16, 30),
            notes="Traer referencia de color",
        )
        professional = Professional.objects.create(
            first_name="Lucia",
            last_name="Benitez",
            identification_number="7788990",
            phone="+595981101",
            email="lucia.dia@example.com",
        )
        attention = PerformedService.objects.create(
            client=self.client_record,
            reservation=reservation,
            professional=professional,
            performed_at=aware(2026, 3, 15, 16, 30),
        )
        calendar = "/reservas/calendario/?vista=dia&fecha=2026-03-15"
        opened = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "dia", "fecha": "2026-03-15"},
        )
        attention_url = reverse("atenciones:detalle", kwargs={"pk": attention.pk})

        self.assertContains(opened, "Traer referencia de color")
        self.assertNotContains(opened, "Atendida el")
        self.assertNotContains(opened, attention_url)

        needle = f'{reverse("reservas:detalle", kwargs={"pk": reservation.pk})}?volver='
        html = opened.content.decode()
        href = html[html.index(needle):].split('"', 1)[0].replace("&amp;", "&")
        detail = self.client.get(href)

        self.assertIn(f'href="{calendar}"'.replace("&", "&amp;"), self._crumbs(detail))
        self.assertContains(detail, "Atendida el")
        self.assertContains(detail, "16:30")
        self.assertContains(detail, attention_url)
        self.assertContains(detail, "Traer referencia de color")
        self.assertNotContains(detail, "Eliminar")

    def test_day_hours_are_read_in_buenos_aires(self):
        self._reservation(scheduled_at=aware(2026, 12, 17, 23, 30))
        self._reservation(scheduled_at=aware(2026, 12, 18, 0, 30))
        previous = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "dia", "fecha": "2026-12-17"},
        )
        current = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "dia", "fecha": "2026-12-18"},
        )

        self.assertContains(previous, "23:30")
        self.assertNotContains(previous, "00:30")
        self.assertContains(current, "00:30")
        self.assertNotContains(current, "23:30")

    def test_day_is_one_column(self):
        self._reservation(notes="Color")
        self._reservation(
            scheduled_at=aware(2026, 12, 18, 11, 0),
            status=StatusChoices.ATTENDED,
        )
        response = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "dia", "fecha": "2026-12-18"},
        )
        html = response.content.decode()
        agenda = html.split('class="list-group list-group-flush"', 1)[1].split("</main>", 1)[0]

        self.assertIn("09:30", agenda)
        self.assertIn("11:00", agenda)
        self.assertLess(agenda.index("09:30"), agenda.index("11:00"))
        self.assertNotIn("overflow-x-auto", html)
        self.assertNotIn("calendar-month", html)
        self.assertNotIn("calendar-week", html)

    def test_month_scrolls_sideways_and_the_badge_can_wrap(self):
        self._reservation()
        response = self.client.get(reverse("reservas:calendario"))
        html = response.content.decode()

        self.assertLess(html.index("overflow-x-auto"), html.index('id="dia-2026-12-01"'))
        cell = self._day_cell(response, "2026-12-18")
        self.assertIn("flex-wrap", cell)
        self.assertIn("bg-blue-lt", cell)


def expected_management(total, initial=0):
    return {
        "expected-TOTAL_FORMS": str(total),
        "expected-INITIAL_FORMS": str(initial),
        "expected-MIN_NUM_FORMS": "0",
        "expected-MAX_NUM_FORMS": "30",
    }


def expected_item(index, service, quantity=1, item_id=""):
    prefix = f"expected-{index}"
    return {
        f"{prefix}-id": str(item_id),
        f"{prefix}-service": str(service.pk),
        f"{prefix}-quantity": str(quantity),
    }


class ReservationDepositAndExpectedTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("visitante", password="clave-segura")
        self.client.force_login(self.user)
        self.client_record = Client.objects.create(first_name="Ana", last_name="Gomez")
        self.manicure = Service.objects.create(
            code="GEL-001",
            name="Manicura",
            price_gs=70000,
        )
        self.pedicure = Service.objects.create(
            code="PED-001",
            name="Pedicura",
            price_gs=90000,
        )

    def _payload(self, **overrides):
        data = {
            "client": self.client_record.pk,
            "scheduled_at": "2026-03-15T15:00",
            "status": StatusChoices.CONFIRMED,
            "attended_at": "",
            "notes": "",
            "deposit_gs": "",
        }
        data.update(expected_management(0))
        data.update(overrides)
        return data

    def _create(self, **overrides):
        return self.client.post(reverse("reservas:nueva"), self._payload(**overrides))

    def _reservation(self, **kwargs):
        values = {
            "client": self.client_record,
            "scheduled_at": aware(2026, 3, 15, 15, 0),
            "status": StatusChoices.CONFIRMED,
        }
        values.update(kwargs)
        return Reservation.objects.create(**values)

    def _attention(self, reservation):
        professional = Professional.objects.create(
            first_name="Lucia",
            last_name="Benitez",
            identification_number="4455667",
            phone="+595981100",
            email="lucia@example.com",
        )
        return PerformedService.objects.create(
            client=reservation.client,
            reservation=reservation,
            professional=professional,
            performed_at=aware(2026, 3, 15, 16, 0),
        )

    def _detail(self, reservation):
        return self.client.get(reverse("reservas:detalle", kwargs={"pk": reservation.pk}))

    def test_create_without_deposit_treats_blank_as_zero(self):
        omitted_payload = self._payload()
        omitted_payload.pop("deposit_gs")
        omitted_payload.pop("expected-TOTAL_FORMS")
        omitted = self.client.post(reverse("reservas:nueva"), omitted_payload)
        blank = self._create(deposit_gs="", scheduled_at="2026-03-16T15:00")
        zero = self._create(deposit_gs="0", scheduled_at="2026-03-17T15:00")

        self.assertEqual(omitted.status_code, 302)
        self.assertEqual(blank.status_code, 302)
        self.assertEqual(zero.status_code, 302)
        deposits = list(
            Reservation.objects.order_by("scheduled_at").values_list("deposit_gs", flat=True)
        )
        self.assertEqual(deposits, [0, 0, 0])
        for reservation in Reservation.objects.all():
            self.assertEqual(reservation.expected_services.count(), 0)
            detail = self._detail(reservation)
            self.assertContains(detail, "No hay seña.")
            self.assertContains(detail, "No hay servicios previstos.")

    def test_create_records_a_positive_deposit_without_comparing_it_to_services(self):
        response = self._create(
            deposit_gs="150000",
            **expected_management(1),
            **expected_item(0, self.manicure, quantity=1),
        )
        reservation = Reservation.objects.get()
        detail = self._detail(reservation)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(reservation.deposit_gs, 150000)
        self.assertContains(detail, "Gs. 150.000")
        self.assertNotContains(detail, "No hay seña.")

    def test_negative_deposit_is_rejected_and_the_reservation_is_not_saved(self):
        response = self._create(deposit_gs="-1")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "La seña no puede ser negativa.")
        self.assertFalse(Reservation.objects.exists())

    def test_create_without_expected_services_is_allowed(self):
        response = self._create(deposit_gs="20000")
        reservation = Reservation.objects.get()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(reservation.expected_services.count(), 0)
        self.assertContains(self._detail(reservation), "No hay servicios previstos.")

    def test_expected_services_need_an_active_catalog_item_and_quantity_of_at_least_one(self):
        too_small = self._create(
            **expected_management(1),
            **expected_item(0, self.manicure, quantity=0),
        )
        self.assertEqual(too_small.status_code, 200)
        self.assertContains(too_small, "La cantidad tiene que ser mayor que cero.")
        self.assertFalse(Reservation.objects.exists())

        saved = self._create(
            **expected_management(2),
            **expected_item(0, self.manicure, quantity=2),
            **expected_item(1, self.pedicure, quantity=1),
        )
        reservation = Reservation.objects.get()
        items = list(reservation.expected_services.order_by("pk"))

        self.assertEqual(saved.status_code, 302)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].service, self.manicure)
        self.assertEqual(items[0].quantity, 2)
        self.assertEqual(items[1].service, self.pedicure)
        self.assertEqual(items[1].quantity, 1)

    def test_the_same_expected_service_can_repeat_on_another_row(self):
        response = self._create(
            **expected_management(2),
            **expected_item(0, self.manicure, quantity=1),
            **expected_item(1, self.manicure, quantity=3),
        )
        reservation = Reservation.objects.get()
        quantities = list(
            reservation.expected_services.order_by("pk").values_list("quantity", flat=True)
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(quantities, [1, 3])
        self.assertEqual(
            list(reservation.expected_services.values_list("service_id", flat=True)),
            [self.manicure.pk, self.manicure.pk],
        )

    def test_an_expected_service_does_not_store_or_show_a_price(self):
        self._create(
            **expected_management(1),
            **expected_item(0, self.manicure, quantity=1),
        )
        reservation = Reservation.objects.get()
        item = reservation.expected_services.get()
        form = self.client.get(reverse("reservas:nueva"))
        detail = self._detail(reservation)

        self.assertFalse(hasattr(item, "unit_price_gs"))
        self.assertFalse(hasattr(item, "price_gs"))
        self.assertContains(form, "Servicios previstos")
        self.assertNotContains(form, "Precio unitario")
        self.assertContains(detail, "GEL-001 — Manicura")
        self.assertContains(detail, "1")
        self.assertNotContains(detail, "Gs. 70.000")
        self.assertNotContains(detail, "Precio")

    def test_an_inactive_service_cannot_be_added_to_the_reservation(self):
        inactive = Service.objects.create(
            code="OLD-001",
            name="Antiguo",
            price_gs=10000,
            is_active=False,
        )
        response = self._create(
            **expected_management(1),
            **expected_item(0, inactive, quantity=1),
        )
        search = self.client.get(
            reverse("reservas:servicios_buscar"),
            {"prefix": "expected-0", "servicio_q": "antiguo"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ese servicio no está activo.")
        self.assertFalse(Reservation.objects.exists())
        self.assertNotContains(search, "OLD-001")

    def test_deposit_without_expected_services_and_the_reverse_are_allowed(self):
        with_deposit = self._create(deposit_gs="50000")
        with_services = self._create(
            scheduled_at="2026-03-16T10:00",
            **expected_management(1),
            **expected_item(0, self.pedicure, quantity=1),
        )

        self.assertEqual(with_deposit.status_code, 302)
        self.assertEqual(with_services.status_code, 302)
        first, second = Reservation.objects.order_by("scheduled_at")
        self.assertEqual(first.deposit_gs, 50000)
        self.assertEqual(first.expected_services.count(), 0)
        self.assertEqual(second.deposit_gs, 0)
        self.assertEqual(second.expected_services.get().service, self.pedicure)

    def test_deposit_and_expected_services_can_be_edited_until_there_is_an_attention(self):
        reservation = self._reservation(status=StatusChoices.CANCELLED)
        edit_url = reverse("reservas:editar", kwargs={"pk": reservation.pk})
        saved = self.client.post(
            edit_url,
            self._payload(
                status=StatusChoices.CANCELLED,
                deposit_gs="80000",
                **expected_management(1),
                **expected_item(0, self.manicure, quantity=2),
            ),
        )
        reservation.refresh_from_db()

        self.assertRedirects(saved, reverse("reservas:detalle", kwargs={"pk": reservation.pk}))
        self.assertEqual(reservation.deposit_gs, 80000)
        self.assertEqual(reservation.expected_services.get().quantity, 2)

        reservation.status = StatusChoices.NO_SHOW
        reservation.save(update_fields=["status", "updated_at"])
        no_show = self.client.post(
            edit_url,
            self._payload(
                status=StatusChoices.NO_SHOW,
                deposit_gs="90000",
                **expected_management(1, initial=1),
                **expected_item(
                    0,
                    self.manicure,
                    quantity=1,
                    item_id=reservation.expected_services.get().pk,
                ),
            ),
        )
        reservation.refresh_from_db()
        self.assertRedirects(no_show, reverse("reservas:detalle", kwargs={"pk": reservation.pk}))
        self.assertEqual(reservation.deposit_gs, 90000)

        reservation.status = StatusChoices.ATTENDED
        reservation.save(update_fields=["status", "updated_at"])
        attended = self.client.post(
            edit_url,
            self._payload(
                status=StatusChoices.ATTENDED,
                deposit_gs="10000",
                **expected_management(1, initial=1),
                **expected_item(
                    0,
                    self.pedicure,
                    quantity=4,
                    item_id=reservation.expected_services.get().pk,
                ),
            ),
        )
        reservation.refresh_from_db()
        self.assertRedirects(attended, reverse("reservas:detalle", kwargs={"pk": reservation.pk}))
        self.assertEqual(reservation.deposit_gs, 10000)
        self.assertEqual(reservation.expected_services.get().service, self.pedicure)
        self.assertEqual(reservation.expected_services.get().quantity, 4)

    def test_detail_shows_deposit_and_expected_services_or_says_they_are_missing(self):
        empty = self._reservation()
        filled = self._reservation(scheduled_at=aware(2026, 3, 16, 11, 0), deposit_gs=25000)
        filled.expected_services.create(service=self.manicure, quantity=2)

        empty_detail = self._detail(empty)
        filled_detail = self._detail(filled)

        self.assertContains(empty_detail, "Seña")
        self.assertContains(empty_detail, "No hay seña.")
        self.assertContains(empty_detail, "Servicios previstos")
        self.assertContains(empty_detail, "No hay servicios previstos.")
        self.assertContains(filled_detail, "Gs. 25.000")
        self.assertContains(filled_detail, "GEL-001 — Manicura")
        self.assertContains(filled_detail, "2")
        self.assertNotContains(filled_detail, "No hay seña.")
        self.assertNotContains(filled_detail, "No hay servicios previstos.")

    def test_cancelling_or_marking_absent_keeps_deposit_and_expected_services(self):
        reservation = self._reservation(deposit_gs=40000)
        reservation.expected_services.create(service=self.manicure, quantity=1)
        edit_url = reverse("reservas:editar", kwargs={"pk": reservation.pk})
        item_id = reservation.expected_services.get().pk

        cancelled = self.client.post(
            edit_url,
            self._payload(
                status=StatusChoices.CANCELLED,
                deposit_gs="40000",
                **expected_management(1, initial=1),
                **expected_item(0, self.manicure, quantity=1, item_id=item_id),
            ),
        )
        reservation.refresh_from_db()
        detail = self._detail(reservation)

        self.assertRedirects(cancelled, reverse("reservas:detalle", kwargs={"pk": reservation.pk}))
        self.assertEqual(reservation.status, StatusChoices.CANCELLED)
        self.assertEqual(reservation.deposit_gs, 40000)
        self.assertEqual(reservation.expected_services.get().service, self.manicure)
        self.assertContains(detail, "Gs. 40.000")
        self.assertContains(detail, "GEL-001 — Manicura")
        self.assertNotContains(detail, "reintegro")
        self.assertNotContains(detail, "Saldo a cobrar")

        absent = self.client.post(
            edit_url,
            self._payload(
                status=StatusChoices.NO_SHOW,
                deposit_gs="40000",
                **expected_management(1, initial=1),
                **expected_item(0, self.manicure, quantity=1, item_id=item_id),
            ),
        )
        reservation.refresh_from_db()
        self.assertRedirects(absent, reverse("reservas:detalle", kwargs={"pk": reservation.pk}))
        self.assertEqual(reservation.status, StatusChoices.NO_SHOW)
        self.assertEqual(reservation.deposit_gs, 40000)
        self.assertEqual(reservation.expected_services.count(), 1)

    def test_a_reservation_with_an_attention_keeps_deposit_and_expected_services_frozen(self):
        reservation = self._reservation(deposit_gs=30000)
        reservation.expected_services.create(service=self.manicure, quantity=1)
        self._attention(reservation)
        edit_url = reverse("reservas:editar", kwargs={"pk": reservation.pk})

        detail = self._detail(reservation)
        self.assertNotContains(detail, edit_url)
        self.assertContains(detail, "Gs. 30.000")
        self.assertContains(detail, "GEL-001 — Manicura")

        saved = self.client.post(
            edit_url,
            self._payload(
                deposit_gs="1",
                **expected_management(1, initial=1),
                **expected_item(
                    0,
                    self.pedicure,
                    quantity=9,
                    item_id=reservation.expected_services.get().pk,
                ),
            ),
            follow=True,
        )
        reservation.refresh_from_db()

        self.assertContains(
            saved,
            "No se puede editar esta reserva porque ya tiene una atención.",
        )
        self.assertEqual(reservation.deposit_gs, 30000)
        self.assertEqual(reservation.expected_services.get().service, self.manicure)
        self.assertEqual(reservation.expected_services.get().quantity, 1)

        deleted = self.client.post(
            reverse("reservas:eliminar", kwargs={"pk": reservation.pk}),
            follow=True,
        )
        self.assertContains(
            deleted,
            "No se puede eliminar esta reserva porque ya tiene una atención.",
        )
        self.assertTrue(Reservation.objects.filter(pk=reservation.pk).exists())

    def test_deleting_the_attention_allows_editing_deposit_and_expected_services_again(self):
        reservation = self._reservation(deposit_gs=30000)
        reservation.expected_services.create(service=self.manicure, quantity=1)
        attention = self._attention(reservation)
        self.client.post(reverse("atenciones:eliminar", kwargs={"pk": attention.pk}))
        reservation.refresh_from_db()
        edit_url = reverse("reservas:editar", kwargs={"pk": reservation.pk})

        opened = self.client.get(edit_url)
        self.assertEqual(opened.status_code, 200)
        self.assertContains(opened, 'name="deposit_gs"')

        saved = self.client.post(
            edit_url,
            self._payload(
                deposit_gs="12000",
                **expected_management(1, initial=1),
                **expected_item(
                    0,
                    self.pedicure,
                    quantity=2,
                    item_id=reservation.expected_services.get().pk,
                ),
            ),
        )
        reservation.refresh_from_db()

        self.assertRedirects(saved, reverse("reservas:detalle", kwargs={"pk": reservation.pk}))
        self.assertEqual(reservation.deposit_gs, 12000)
        self.assertEqual(reservation.expected_services.get().service, self.pedicure)
        self.assertEqual(reservation.expected_services.get().quantity, 2)

    def test_list_and_calendar_stay_without_deposit_or_expected_services(self):
        reservation = self._reservation(deposit_gs=55000, notes="Ventana")
        reservation.expected_services.create(service=self.manicure, quantity=2)

        listing = self.client.get(reverse("reservas:lista"), follow=True)
        calendar = self.client.get(
            reverse("reservas:calendario"),
            {"vista": "dia", "fecha": "2026-03-15"},
        )
        listing_html = listing.content.decode()
        headers = listing_html.split("<thead>", 1)[1].split("</thead>", 1)[0]

        self.assertIn("Clienta", headers)
        self.assertIn("Fecha programada", headers)
        self.assertIn("Estado", headers)
        self.assertNotIn("Seña", headers)
        self.assertNotIn("Servicios previstos", headers)
        self.assertContains(listing, "Gomez, Ana")
        self.assertNotContains(listing, "Gs. 55.000")
        self.assertNotContains(listing, "Manicura")
        self.assertContains(calendar, "Gomez, Ana")
        self.assertContains(calendar, "Ventana")
        self.assertNotContains(calendar, "Gs. 55.000")
        self.assertNotContains(calendar, "Manicura")
        self.assertNotContains(calendar, "Seña")
        self.assertNotContains(calendar, "Servicios previstos")

    def test_existing_reservations_start_with_zero_deposit_and_no_expected_services(self):
        reservation = self._reservation()

        self.assertEqual(reservation.deposit_gs, 0)
        self.assertEqual(reservation.expected_services.count(), 0)
        detail = self._detail(reservation)
        self.assertContains(detail, "No hay seña.")
        self.assertContains(detail, "No hay servicios previstos.")

    def test_amounts_are_read_in_guaranies_and_anonymous_users_go_to_login(self):
        reservation = self._reservation(deposit_gs=1000)
        detail = self._detail(reservation)
        form = self.client.get(reverse("reservas:nueva"))

        self.assertContains(detail, "Gs. 1.000")
        self.assertContains(form, "Seña")

        self.client.logout()
        pages = [
            reverse("reservas:nueva"),
            reverse("reservas:detalle", kwargs={"pk": reservation.pk}),
            reverse("reservas:editar", kwargs={"pk": reservation.pk}),
            reverse("reservas:servicios_buscar"),
        ]
        for path in pages:
            response = self.client.get(path)
            self.assertEqual(response.status_code, 302)
            self.assertIn("/admin/login/", response.url)
