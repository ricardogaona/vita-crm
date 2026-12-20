import re
from datetime import datetime, timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import ProtectedError
from django.test import TestCase, override_settings
from django.urls import reverse

from clients.models import Client
from clients.tests import form_html, input_values, option_values, selected_options
from followups.models import Contacto
from performed_services.models import PerformedService, PerformedServiceItem
from professionals.models import Professional
from reservations.models import Reservation, StatusChoices
from services.models import CategoryChoices, Service

User = get_user_model()

BUENOS_AIRES = ZoneInfo("America/Argentina/Buenos_Aires")
TODAY = datetime(2026, 6, 15, 12, 0, tzinfo=BUENOS_AIRES)
MARKED_AT = datetime(2026, 6, 15, 15, 30, tzinfo=BUENOS_AIRES)


def nav_titles(content):
    return re.findall(r'nav-link-title">([^<]+)', content.decode())


def nav_anchor(content, title):
    html = content.decode()
    match = re.search(
        rf'<a\b([^>]*)>\s*<span class="nav-link-icon">\s*<i[^>]*></i>\s*</span>\s*'
        rf'<span class="nav-link-title">{re.escape(title)}</span>',
        html,
    )
    if match is None:
        raise AssertionError(f"no nav anchor for {title}")
    return match.group(1)


class SeguimientoScreenTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("visitante", password="clave-segura")
        self.client.force_login(self.user)

    def test_seguimiento_follows_atenciones_and_the_menu_opens_ten_rows(self):
        response = self.client.get(reverse("seguimiento:lista"), {"page_size": "10"})
        titles = nav_titles(response.content)
        anchor = nav_anchor(response.content, "Seguimiento")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(titles[titles.index("Atenciones") + 1], "Seguimiento")
        self.assertIn(f'href="{reverse("seguimiento:lista")}?page_size=10"', anchor)
        self.assertIn('class="nav-link active"', anchor)
        self.assertIn('aria-current="page"', anchor)

    def test_an_anonymous_request_returns_to_the_same_address(self):
        self.client.logout()
        path = f"{reverse('seguimiento:lista')}?page_size=10"

        response = self.client.get(path)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlsplit(response.url).path, reverse("admin:login"))
        self.assertEqual(parse_qs(urlsplit(response.url).query)["next"], [path])

    def test_an_empty_list_says_there_are_no_pendientes(self):
        response = self.client.get(reverse("seguimiento:lista"), {"page_size": "10"})

        self.assertContains(response, "Sin pendientes")
        self.assertContains(response, "No hay clientas pendientes de seguimiento.")
        self.assertNotContains(response, "Mostrar")
        self.assertNotContains(response, "Anterior")
        self.assertNotContains(response, "Siguiente")
        self.assertNotContains(response, "Abrir Whatsapp")
        self.assertNotContains(response, "Marcar contactada")
        self.assertNotContains(response, "Quitar contacto")
        self.assertNotContains(response, "seguimiento-confirm-modal")
        self.assertContains(response, "Estado")
        self.assertContains(response, "Pendientes")
        self.assertContains(response, "Contactadas")


def local_at(days_ago, hour, minute=0):
    moment = TODAY - timedelta(days=days_ago)
    return moment.replace(hour=hour, minute=minute, second=0, microsecond=0)


def table_body(content):
    html = content.decode()
    body = re.search(r"<tbody>(.*?)</tbody>", html, flags=re.DOTALL)
    if body is None:
        return ""
    return body.group(1)


def table_row_html(content):
    return re.findall(r"<tr>(.*?)</tr>", table_body(content), flags=re.DOTALL)


def row_text(row):
    return " ".join(re.sub(r"<[^>]+>", " ", row).split())


def table_rows(content):
    return [row_text(row) for row in table_row_html(content)]


def whatsapp_href(content, apellido):
    for row in table_row_html(content):
        if apellido not in row_text(row):
            continue
        match = re.search(r'href="(https://wa\.me/[^"]*)"', row)
        if match is None:
            raise AssertionError(f"no WhatsApp link for {apellido}")
        return match.group(1)
    raise AssertionError(f"no row for {apellido}")


ANA_MESSAGE = (
    "Hola Ana, te escribimos de Vita. Hace un tiempo que no nos visitás "
    "y nos encantaría verte de nuevo. Cuando puedas, te reservamos un turno."
)


class PendienteListTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("seguimiento", password="clave-segura")
        self.client.force_login(self.user)
        self.professional = Professional.objects.create(
            first_name="Lucia",
            last_name="Benitez",
            identification_number="4455667",
            phone="+595981100",
            email="lucia@example.com",
        )

    def make_client(self, first_name, last_name, **overrides):
        data = {
            "first_name": first_name,
            "last_name": last_name,
            "phone": "0981111222",
            "is_active": True,
            "marketing_consent": True,
        }
        data.update(overrides)
        return Client.objects.create(**data)

    def make_attention(self, client, days_ago, hour, minute=0):
        return PerformedService.objects.create(
            client=client,
            professional=self.professional,
            performed_at=local_at(days_ago, hour, minute),
        )

    def open_list(self, **params):
        params.setdefault("page_size", "10")
        with patch("django.utils.timezone.now", return_value=TODAY):
            return self.client.get(reverse("seguimiento:lista"), params)

    def test_an_attention_thirty_local_days_ago_is_pendiente_at_either_hour(self):
        morning = self.make_client("Ana", "Manana", phone="0981000001")
        evening = self.make_client("Beatriz", "Noche", phone="0981000002")
        late = self.make_client("Carla", "Tarde", phone="0981000003")
        self.make_attention(morning, 30, 9)
        self.make_attention(evening, 30, 19)
        self.make_attention(late, 30, 22)

        rows = table_rows(self.open_list().content)

        self.assertEqual(
            rows,
            [
                "Manana, Ana 0981000001 16/5/2026 Abrir Whatsapp Marcar contactada",
                "Noche, Beatriz 0981000002 16/5/2026 Abrir Whatsapp Marcar contactada",
                "Tarde, Carla 0981000003 16/5/2026 Abrir Whatsapp Marcar contactada",
            ],
        )

    def test_an_attention_twenty_nine_days_ago_stays_off_the_list(self):
        client = self.make_client("Ana", "Reciente")
        self.make_attention(client, 29, 9)

        response = self.open_list()

        self.assertNotContains(response, "Reciente, Ana")
        self.assertContains(response, "Sin pendientes")

    def test_a_clienta_with_no_attention_stays_off_the_list(self):
        self.make_client("Ana", "Nueva")

        self.assertNotContains(self.open_list(), "Nueva, Ana")

    def test_an_inactive_clienta_stays_off_the_list(self):
        client = self.make_client("Ana", "Retirada", is_active=False)
        self.make_attention(client, 40, 10)

        self.assertNotContains(self.open_list(), "Retirada, Ana")

    def test_a_clienta_without_marketing_consent_is_pendiente(self):
        client = self.make_client("Ana", "Privada", marketing_consent=False)
        self.make_attention(client, 40, 10)

        self.assertEqual(
            table_rows(self.open_list().content),
            ["Privada, Ana 0981111222 6/5/2026 Abrir Whatsapp Marcar contactada"],
        )

    def test_an_empty_phone_does_not_remove_her(self):
        client = self.make_client("Ana", "SinNumero", phone="")
        self.make_attention(client, 30, 10)

        self.assertEqual(
            table_rows(self.open_list().content),
            ["SinNumero, Ana — 16/5/2026 Marcar contactada"],
        )

    def test_three_writings_of_the_same_number_open_whatsapp_with_anas_message(self):
        international = self.make_client("Ana", "Internacional", phone="+595 981 123 456")
        local = self.make_client("Ana", "Local", phone="0981 123 456")
        short = self.make_client("Ana", "Corto", phone="981123456")
        self.make_attention(international, 40, 10)
        self.make_attention(local, 40, 11)
        self.make_attention(short, 40, 12)

        response = self.open_list()

        for apellido in ("Corto", "Internacional", "Local"):
            href = whatsapp_href(response.content, apellido)
            parts = urlsplit(href)
            self.assertEqual(f"{parts.scheme}://{parts.netloc}{parts.path}", "https://wa.me/595981123456")
            self.assertNotIn(" ", parts.query)
            self.assertEqual(parse_qs(parts.query)["text"], [ANA_MESSAGE])

    def test_the_message_keeps_maria_and_leaves_out_apellido_servicio_and_days(self):
        client = self.make_client("María", "González", phone="0981 123 456")
        gel = Service.objects.create(
            code="GEL-WA",
            name="Gel",
            category=CategoryChoices.GEL,
            price_gs=70000,
        )
        self._with_service(self.make_attention(client, 30, 10), gel)

        href = whatsapp_href(self.open_list().content, "González")
        query = urlsplit(href).query
        message = parse_qs(query)["text"][0]

        self.assertNotIn(" ", query)
        self.assertIn("Mar%C3%ADa", query)
        self.assertEqual(
            message,
            "Hola María, te escribimos de Vita. Hace un tiempo que no nos visitás "
            "y nos encantaría verte de nuevo. Cuando puedas, te reservamos un turno.",
        )
        self.assertNotIn("González", message)
        self.assertNotIn("Gel", message)
        self.assertNotIn("30", message)

    def test_a_short_or_empty_phone_stays_listed_without_whatsapp(self):
        short = self.make_client("Ana", "Corta", phone="12345")
        empty = self.make_client("Beatriz", "Vacia", phone="")
        self.make_attention(short, 40, 10)
        self.make_attention(empty, 40, 11)

        response = self.open_list()

        self.assertEqual(
            table_rows(response.content),
            [
                "Corta, Ana 12345 6/5/2026 Marcar contactada",
                "Vacia, Beatriz — 6/5/2026 Marcar contactada",
            ],
        )
        self.assertNotContains(response, "Abrir Whatsapp")
        self.assertNotContains(response, "wa.me")

    def test_opening_whatsapp_leaves_her_pendiente(self):
        client = self.make_client("Ana", "Pendiente", phone="+595 981 123 456")
        self.make_attention(client, 40, 10)

        response = self.open_list()
        row = next(
            item
            for item in table_row_html(response.content)
            if "Pendiente, Ana" in row_text(item)
        )

        self.assertRegex(
            row,
            r'<a class="btn btn-sm" href="https://wa\.me/595981123456\?[^"]*">\s*'
            r'<i class="ti ti-brand-whatsapp" aria-hidden="true"></i>\s*'
            r"Abrir Whatsapp\s*</a>",
        )
        self.assertIn("ti-check", row)
        self.assertIn("Marcar contactada", row)
        self.assertNotIn("Quitar contacto", row)
        self.assertIn('type="button"', row)
        self.assertNotIn('type="submit"', row)
        self.assertEqual(
            table_rows(self.open_list().content),
            ["Pendiente, Ana +595 981 123 456 6/5/2026 Abrir Whatsapp Marcar contactada"],
        )

    def test_a_confirmed_reservation_today_or_later_removes_her(self):
        morning = self.make_client("Ana", "HoyTemprano")
        night = self.make_client("Beatriz", "HoyTarde")
        later = self.make_client("Carla", "Despues")
        for client in (morning, night, later):
            self.make_attention(client, 40, 10)
        self.make_reservation(morning, 0, 1)
        self.make_reservation(night, 0, 22)
        self.make_reservation(later, 3, 9)

        response = self.open_list()

        self.assertNotContains(response, "HoyTemprano, Ana")
        self.assertNotContains(response, "HoyTarde, Beatriz")
        self.assertNotContains(response, "Despues, Carla")
        self.assertContains(response, "Sin pendientes")

    def test_one_future_reservation_is_enough(self):
        client = self.make_client("Ana", "Agendada")
        self.make_attention(client, 40, 10)
        self.make_reservation(client, -2, 15)
        self.make_reservation(client, 1, 11)

        self.assertNotContains(self.open_list(), "Agendada, Ana")

    def test_a_past_confirmed_reservation_leaves_her_on_the_list(self):
        client = self.make_client("Ana", "Atrasada", phone="0981222333")
        self.make_attention(client, 40, 10)
        self.make_reservation(client, -1, 22)

        self.assertEqual(
            table_rows(self.open_list().content),
            ["Atrasada, Ana 0981222333 6/5/2026 Abrir Whatsapp Marcar contactada"],
        )

    def test_a_cancelled_absent_or_attended_reservation_leaves_her_on_the_list(self):
        cancelled = self.make_client("Ana", "Cancelada", phone="0981000001")
        absent = self.make_client("Beatriz", "Ausente", phone="0981000002")
        attended = self.make_client("Carla", "Atendida", phone="0981000003")
        self.make_attention(cancelled, 40, 10)
        self.make_attention(absent, 40, 11)
        self.make_attention(attended, 40, 12)
        self.make_reservation(cancelled, 0, 19, StatusChoices.CANCELLED)
        self.make_reservation(absent, 1, 10, StatusChoices.NO_SHOW)
        self.make_reservation(attended, 4, 16, StatusChoices.ATTENDED)

        self.assertEqual(
            table_rows(self.open_list().content),
            [
                "Atendida, Carla 0981000003 6/5/2026 Abrir Whatsapp Marcar contactada",
                "Ausente, Beatriz 0981000002 6/5/2026 Abrir Whatsapp Marcar contactada",
                "Cancelada, Ana 0981000001 6/5/2026 Abrir Whatsapp Marcar contactada",
            ],
        )

    def test_the_latest_attention_defines_the_plazo(self):
        returned = self.make_client("Ana", "Volvio")
        self.make_attention(returned, 40, 10)
        self.make_attention(returned, 0, 19)

        older_date_higher_id = self.make_client("Beatriz", "Antigua", phone="0981444555")
        self.make_attention(older_date_higher_id, 10, 9)
        self.make_attention(older_date_higher_id, 35, 18)

        response = self.open_list()

        self.assertNotContains(response, "Volvio, Ana")
        self.assertNotContains(response, "Antigua, Beatriz")

        current = self.make_client("Carla", "Ciclo", phone="0981999888")
        self.make_attention(current, 50, 9)
        self.make_attention(current, 35, 18)

        self.assertEqual(
            table_rows(self.open_list().content),
            ["Ciclo, Carla 0981999888 11/5/2026 Abrir Whatsapp Marcar contactada"],
        )

    def test_the_same_timestamp_shows_her_once(self):
        client = self.make_client("Ana", "Empate", phone="0981555666")
        moment = local_at(40, 10)
        PerformedService.objects.create(
            client=client,
            professional=self.professional,
            performed_at=moment,
        )
        PerformedService.objects.create(
            client=client,
            professional=self.professional,
            performed_at=moment,
        )

        self.assertEqual(
            table_rows(self.open_list().content),
            ["Empate, Ana 0981555666 6/5/2026 Abrir Whatsapp Marcar contactada"],
        )

    def test_rows_sort_by_local_date_then_apellido_nombre_and_id(self):
        oldest = self.make_client("Carla", "Perez", phone="0981000001")
        later_hour = self.make_client("Ana", "Alvarez", phone="222")
        higher_id = self.make_client("Ana", "Alvarez", phone="111")
        earlier_hour = self.make_client("Zoe", "Alvarez", phone="0981000009")
        self.make_attention(oldest, 40, 19)
        self.make_attention(later_hour, 30, 19)
        self.make_attention(higher_id, 30, 19)
        self.make_attention(earlier_hour, 30, 9)

        self.assertEqual(
            table_rows(self.open_list().content),
            [
                "Perez, Carla 0981000001 6/5/2026 Abrir Whatsapp Marcar contactada",
                "Alvarez, Ana 222 16/5/2026 Marcar contactada",
                "Alvarez, Ana 111 16/5/2026 Marcar contactada",
                "Alvarez, Zoe 0981000009 16/5/2026 Abrir Whatsapp Marcar contactada",
            ],
        )

    @override_settings(FOLLOW_UP_DAYS=21)
    def test_follow_up_days_set_to_twenty_one_moves_the_boundary(self):
        due = self.make_client("Ana", "Justa", phone="0981000021")
        early = self.make_client("Beatriz", "Pronto")
        self.make_attention(due, 21, 9)
        self.make_attention(early, 20, 19)

        response = self.open_list()

        self.assertEqual(
            table_rows(response.content),
            ["Justa, Ana 0981000021 25/5/2026 Abrir Whatsapp Marcar contactada"],
        )
        self.assertNotContains(response, "Pronto, Beatriz")

    def test_gel_and_acrylic_share_the_plazo(self):
        gel = Service.objects.create(
            code="GEL-SEG",
            name="Gel",
            category=CategoryChoices.GEL,
            price_gs=70000,
        )
        acrylic = Service.objects.create(
            code="ACR-SEG",
            name="Acrílico",
            category=CategoryChoices.ACRYLIC,
            price_gs=80000,
        )
        gel_due = self.make_client("Ana", "Gel", phone="0981000001")
        acrylic_due = self.make_client("Beatriz", "Acrilico", phone="0981000002")
        gel_early = self.make_client("Carla", "GelPronto")
        self._with_service(self.make_attention(gel_due, 30, 9), gel)
        self._with_service(self.make_attention(acrylic_due, 30, 19), acrylic)
        self._with_service(self.make_attention(gel_early, 29, 10), gel)

        response = self.open_list()

        self.assertEqual(
            table_rows(response.content),
            [
                "Acrilico, Beatriz 0981000002 16/5/2026 Abrir Whatsapp Marcar contactada",
                "Gel, Ana 0981000001 16/5/2026 Abrir Whatsapp Marcar contactada",
            ],
        )
        self.assertNotContains(response, "GelPronto, Carla")

    def test_the_list_opens_at_ten_and_accepts_fifteen_and_twenty(self):
        self._pendientes(22)
        bare = self.client.get(reverse("seguimiento:lista"))
        self.assertRedirects(bare, f"{reverse('seguimiento:lista')}?page_size=10")

        ten = self.open_list(page_size="10")
        fifteen = self.open_list(page_size="15")
        twenty = self.open_list(page_size="20")

        self.assertEqual(len(table_rows(ten.content)), 10)
        self.assertContains(ten, "Lista00, Ana")
        self.assertContains(ten, "Lista09, Ana")
        self.assertNotContains(ten, "Lista10, Ana")
        self.assertContains(ten, "Mostrar")
        self.assertContains(ten, "Anterior")
        self.assertContains(ten, "Siguiente")
        self.assertEqual(len(table_rows(fifteen.content)), 15)
        self.assertContains(fifteen, "Lista14, Ana")
        self.assertNotContains(fifteen, "Lista15, Ana")
        self.assertEqual(selected_options(form_html(fifteen.content, 'aria-label="Mostrar"')), ["15"])
        self.assertEqual(len(table_rows(twenty.content)), 20)
        self.assertContains(twenty, "Lista19, Ana")
        self.assertNotContains(twenty, "Lista20, Ana")
        self.assertEqual(option_values(form_html(twenty.content, 'aria-label="Mostrar"')), ["10", "15", "20"])

    def test_an_illegal_page_size_redirects_to_a_single_ten(self):
        path = reverse("seguimiento:lista")
        cases = (
            {},
            {"page_size": "25"},
            {"page_size": ""},
            {"page_size": "010"},
            {"page_size": "10.0"},
            {"page_size": "25", "page": "2"},
        )
        for params in cases:
            with self.subTest(params=params):
                response = self.client.get(path, params)
                self.assertEqual(response.status_code, 302)
                expected = {"page_size": ["10"]}
                if "page" in params:
                    expected["page"] = ["2"]
                self.assertEqual(parse_qs(urlsplit(response.url).query), expected)

        repeated = self.client.get(f"{path}?page_size=15&page_size=20")
        self.assertEqual(repeated.status_code, 302)
        self.assertEqual(parse_qs(urlsplit(repeated.url).query), {"page_size": ["10"]})

    def test_anterior_and_siguiente_appear_only_past_one_page(self):
        self._pendientes(10)
        single = self.open_list()
        self.assertContains(single, "Mostrar")
        self.assertNotContains(single, "Anterior")
        self.assertNotContains(single, "Siguiente")

        self._pendientes(1)
        first = self.open_list()
        second = self.open_list(page="2")

        self.assertContains(first, "Anterior")
        self.assertContains(first, "Siguiente")
        self.assertContains(first, "Lista00, Ana")
        self.assertNotContains(first, "Lista10, Ana")
        self.assertEqual(
            table_rows(second.content),
            ["Lista10, Ana 0981000010 6/5/2026 Abrir Whatsapp Marcar contactada"],
        )
        self.assertContains(second, "Anterior")
        self.assertContains(second, "Siguiente")

    def test_marcar_contactada_records_the_latest_atencion_and_moves_her(self):
        client = self.make_client("Ana", "Pendiente", phone="0981111222")
        self.make_attention(client, 50, 9)
        latest = self.make_attention(client, 40, 18)

        with patch("django.utils.timezone.now", return_value=MARKED_AT):
            response = self.client.post(
                reverse("seguimiento:marcar", kwargs={"pk": client.pk}),
                {"estado": "pendiente", "page_size": "15"},
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            parse_qs(urlsplit(response.url).query),
            {"estado": ["pendiente"], "page_size": ["15"]},
        )
        self.assertEqual(urlsplit(response.url).path, reverse("seguimiento:lista"))
        contacto = Contacto.objects.get()
        self.assertEqual(contacto.performed_service, latest)
        self.assertEqual(contacto.user, self.user)
        self.assertEqual(contacto.contacted_at, MARKED_AT)

        pendientes = self.open_list(estado="pendiente")
        self.assertEqual(table_rows(pendientes.content), [])
        self.assertContains(pendientes, "Sin pendientes")
        self.assertContains(pendientes, "Se registró el contacto de Pendiente, Ana.")

        contactadas = self.open_list(estado="contactada")
        self.assertEqual(
            table_rows(contactadas.content),
            ["Pendiente, Ana 0981111222 6/5/2026 15/6/2026 15:30 seguimiento Quitar contacto"],
        )
        self.assertNotContains(contactadas, "Abrir Whatsapp")
        self.assertNotContains(contactadas, "wa.me")

    def test_a_pendiente_row_offers_marcar_and_a_contactada_row_offers_quitar(self):
        without_phone = self.make_client("Ana", "SinNumero", phone="")
        reached = self.make_client("Beatriz", "Contactada", phone="0981111222")
        self.make_attention(without_phone, 40, 10)
        attention = self.make_attention(reached, 40, 11)
        with patch("django.utils.timezone.now", return_value=MARKED_AT):
            self.client.post(
                reverse("seguimiento:marcar", kwargs={"pk": reached.pk}),
                {"estado": "pendiente", "page_size": "10"},
            )

        pendientes = self.open_list(estado="pendiente")
        contactadas = self.open_list(estado="contactada")
        pendiente_row = next(
            row for row in table_row_html(pendientes.content) if "SinNumero, Ana" in row_text(row)
        )
        contactada_row = next(
            row for row in table_row_html(contactadas.content) if "Contactada, Beatriz" in row_text(row)
        )

        self.assertIn("Marcar contactada", pendiente_row)
        self.assertNotIn("Quitar contacto", pendiente_row)
        self.assertNotIn("Abrir Whatsapp", pendiente_row)
        self.assertNotIn("wa.me", pendiente_row)
        self.assertIn("Quitar contacto", contactada_row)
        self.assertNotIn("Marcar contactada", contactada_row)
        self.assertNotIn("Abrir Whatsapp", contactada_row)
        self.assertEqual(Contacto.objects.get().performed_service, attention)

    def test_a_pendiente_without_a_usable_phone_can_be_marked(self):
        client = self.make_client("Ana", "SinNumero", phone="12345")
        attention = self.make_attention(client, 40, 10)

        response = self._post("marcar", client.pk, at=MARKED_AT)

        self.assertEqual(response.status_code, 302)
        contacto = Contacto.objects.get()
        self.assertEqual(contacto.performed_service, attention)
        self.assertEqual(contacto.user, self.user)
        self.assertEqual(table_rows(self.open_list().content), [])
        self.assertContains(self.open_list(estado="contactada"), "SinNumero, Ana")

    def test_a_second_mark_on_the_same_ciclo_adds_no_further_contacto(self):
        client = self.make_client("Ana", "Marcada", phone="0981111222")
        attention = self.make_attention(client, 40, 10)
        self._post("marcar", client.pk)
        again = self._post("marcar", client.pk)

        self.assertEqual(again.status_code, 404)
        contacto = Contacto.objects.get()
        self.assertEqual(contacto.performed_service, attention)
        self.assertEqual(contacto.user, self.user)

    def test_quitar_contacto_returns_a_still_elegible_clienta_to_pendientes(self):
        client = self.make_client("Ana", "Marcada", phone="0981111222")
        self.make_attention(client, 40, 10)
        self._post("marcar", client.pk, estado="pendiente", page_size="15")

        response = self._post(
            "quitar",
            client.pk,
            estado="contactada",
            page_size="15",
            page="2",
        )
        again = self._post("quitar", client.pk, estado="contactada", page_size="15")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlsplit(response.url).path, reverse("seguimiento:lista"))
        self.assertEqual(
            parse_qs(urlsplit(response.url).query),
            {"estado": ["contactada"], "page_size": ["15"]},
        )
        self.assertEqual(again.status_code, 404)
        self.assertFalse(Contacto.objects.exists())
        contactadas = self.open_list(estado="contactada")
        self.assertEqual(table_rows(contactadas.content), [])
        self.assertContains(contactadas, "Se quitó el contacto de Marcada, Ana.")
        self.assertContains(self.open_list(estado="pendiente"), "Marcada, Ana")

    def test_marking_or_clearing_a_ciclo_that_is_not_in_that_state_is_404(self):
        recent = self.make_client("Ana", "Reciente", phone="0981111222")
        self.make_attention(recent, 10, 10)
        pendiente = self.make_client("Beatriz", "Pendiente", phone="0981111223")
        self.make_attention(pendiente, 40, 10)

        for pk, action in (
            (recent.pk, "marcar"),
            (recent.pk, "quitar"),
            (pendiente.pk, "quitar"),
            (0, "marcar"),
            (0, "quitar"),
        ):
            with self.subTest(action=action, pk=pk):
                response = self._post(action, pk)
                self.assertEqual(response.status_code, 404)

        self.assertFalse(Contacto.objects.exists())
        self.assertContains(self.open_list(), "Pendiente, Beatriz")

    def test_a_missing_or_unknown_estado_shows_pendientes_without_redirecting(self):
        pendiente = self.make_client("Ana", "Pendiente", phone="0981000001")
        reached = self.make_client("Beatriz", "Contactada", phone="0981000002")
        self.make_attention(pendiente, 40, 10)
        self.make_attention(reached, 40, 11)
        self._post("marcar", reached.pk)

        for params in (
            {"page_size": "10"},
            {"page_size": "10", "estado": "pendiente"},
            {"page_size": "10", "estado": "otro"},
        ):
            with self.subTest(params=params):
                response = self.open_list(**params)
                self.assertEqual(response.status_code, 200)
                rows = " ".join(table_rows(response.content))
                self.assertIn("Pendiente, Ana", rows)
                self.assertNotIn("Contactada, Beatriz", rows)
                self.assertEqual(
                    selected_options(form_html(response.content, 'aria-label="Estado"')),
                    ["pendiente"],
                )

        contactadas = self.open_list(estado="contactada")
        self.assertEqual(contactadas.status_code, 200)
        self.assertContains(contactadas, "Contactada, Beatriz")
        self.assertNotContains(contactadas, "Pendiente, Ana")

    def test_an_empty_contactadas_filter_says_there_are_no_contactadas(self):
        client = self.make_client("Ana", "Pendiente", phone="0981000001")
        self.make_attention(client, 40, 10)

        response = self.open_list(estado="contactada")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Sin contactadas")
        self.assertContains(response, "No hay clientas contactadas en este seguimiento.")
        self.assertNotContains(response, "Sin pendientes")
        self.assertNotContains(response, "No hay clientas pendientes de seguimiento.")
        self.assertNotContains(response, "Pendiente, Ana")
        self.assertNotContains(response, "Mostrar")
        self.assertNotContains(response, "Anterior")
        self.assertNotContains(response, "Siguiente")
        self.assertNotContains(response, "Marcar contactada")
        self.assertNotContains(response, "Quitar contacto")
        self.assertNotContains(response, "Abrir Whatsapp")
        self.assertNotContains(response, "seguimiento-confirm-modal")

    def test_acciones_asks_before_marking_or_clearing_a_contacto(self):
        pendiente = self.make_client("Ana", "Pendiente", phone="0981000001")
        reached = self.make_client("Beatriz", "Contactada", phone="0981000002")
        self.make_attention(pendiente, 40, 10)
        self.make_attention(reached, 40, 11)
        self._post("marcar", reached.pk)

        pendientes = self.open_list(estado="pendiente")
        contactadas = self.open_list(estado="contactada")
        marcar = form_html(pendientes.content, "Marcar contactada")
        quitar = form_html(contactadas.content, "Quitar contacto")

        self.assertContains(pendientes, '<th scope="col">Acciones</th>')
        self.assertContains(contactadas, '<th scope="col">Acciones</th>')
        self.assertNotContains(pendientes, '<span class="visually-hidden">Acciones</span>')
        self.assertIn('type="button"', marcar)
        self.assertNotIn('type="submit"', marcar)
        self.assertIn('data-bs-target="#seguimiento-confirm-modal"', marcar)
        self.assertIn("ti-brand-whatsapp", pendientes.content.decode())
        self.assertIn("ti-check", marcar)
        self.assertIn('type="button"', quitar)
        self.assertNotIn('type="submit"', quitar)
        self.assertIn('data-bs-target="#seguimiento-confirm-modal"', quitar)
        self.assertContains(pendientes, "Cancelar")
        self.assertContains(pendientes, "Confirmar")
        self.assertContains(pendientes, "¿Registrar el contacto de esta clienta?")
        self.assertContains(pendientes, "¿Registrar el contacto de Pendiente, Ana?")
        self.assertContains(contactadas, "Cancelar")
        self.assertContains(contactadas, "Confirmar")
        self.assertContains(contactadas, "¿Quitar el contacto de esta clienta?")
        self.assertContains(contactadas, "¿Quitar el contacto de Contactada, Beatriz?")
        self.assertContains(pendientes, 'id="seguimiento-confirm-modal"')
        self.assertContains(contactadas, 'id="seguimiento-confirm-modal"')

    def test_changing_estado_keeps_page_size_and_drops_the_page(self):
        client = self.make_client("Ana", "Lista", phone="0981000001")
        self.make_attention(client, 40, 10)
        pendientes = self.open_list(estado="pendiente", page_size="15", page="2")
        estado = form_html(pendientes.content, 'aria-label="Estado"')
        marcar = form_html(pendientes.content, "Marcar contactada")

        self.assertEqual(pendientes.status_code, 200)
        self.assertEqual(input_values(estado), {"page_size": ["15"]})
        self.assertNotIn("page", input_values(estado))
        self.assertEqual(option_values(estado), ["pendiente", "contactada"])
        self.assertEqual(selected_options(estado), ["pendiente"])
        self.assertIn("Pendientes", estado)
        self.assertIn("Contactadas", estado)
        self.assertEqual(input_values(marcar)["estado"], ["pendiente"])
        self.assertEqual(input_values(marcar)["page_size"], ["15"])
        self.assertNotIn("page", input_values(marcar))

        self._post("marcar", client.pk, estado="pendiente", page_size="15")
        contactadas = self.open_list(estado="contactada", page_size="20", page="3")
        chosen = form_html(contactadas.content, 'aria-label="Estado"')
        quitar = form_html(contactadas.content, "Quitar contacto")
        self.assertEqual(selected_options(chosen), ["contactada"])
        self.assertEqual(input_values(chosen)["page_size"], ["20"])
        self.assertNotIn("page", input_values(chosen))
        self.assertEqual(input_values(quitar)["estado"], ["contactada"])
        self.assertEqual(input_values(quitar)["page_size"], ["20"])
        self.assertNotIn("page", input_values(quitar))

        redirected = self.client.get(
            reverse("seguimiento:lista"),
            {"page_size": "25", "estado": "contactada", "page": "2"},
        )
        self.assertEqual(redirected.status_code, 302)
        self.assertEqual(
            parse_qs(urlsplit(redirected.url).query),
            {"estado": ["contactada"], "page": ["2"], "page_size": ["10"]},
        )

    def test_deleting_the_latest_attention_deletes_its_contacto(self):
        client = self.make_client("Ana", "Borrada", phone="0981111222")
        older = self.make_attention(client, 50, 9)
        latest = self.make_attention(client, 40, 10)
        self._post("marcar", client.pk, at=MARKED_AT)
        contacto = Contacto.objects.get()
        self.assertEqual(contacto.performed_service, latest)

        response = self.client.post(reverse("atenciones:eliminar", kwargs={"pk": latest.pk}))

        self.assertRedirects(response, f"{reverse('atenciones:lista')}?page_size=10")
        self.assertFalse(Contacto.objects.filter(pk=contacto.pk).exists())
        self.assertTrue(PerformedService.objects.filter(pk=older.pk).exists())
        self.assertEqual(
            table_rows(self.open_list().content),
            ["Borrada, Ana 0981111222 26/4/2026 Abrir Whatsapp Marcar contactada"],
        )
        self.assertNotContains(self.open_list(estado="contactada"), "Borrada, Ana")

    def test_a_past_reopened_reserva_leaves_the_older_attention_as_pendiente(self):
        client = self.make_client("Ana", "Anterior", phone="0981111222")
        self.make_attention(client, 50, 9)
        latest = self.make_attention(client, 40, 10)
        reservation = self._mark_attended(client, latest)
        self._post("marcar", client.pk, at=MARKED_AT)

        response = self.client.post(reverse("atenciones:eliminar", kwargs={"pk": latest.pk}))
        reservation.refresh_from_db()

        self.assertRedirects(response, f"{reverse('atenciones:lista')}?page_size=10")
        self.assertFalse(Contacto.objects.exists())
        self.assertEqual(reservation.status, StatusChoices.CONFIRMED)
        self.assertIsNone(reservation.attended_at)
        self.assertEqual(
            table_rows(self.open_list().content),
            ["Anterior, Ana 0981111222 26/4/2026 Abrir Whatsapp Marcar contactada"],
        )
        self.assertNotContains(self.open_list(estado="contactada"), "Anterior, Ana")

    def test_a_contacto_already_on_the_older_attention_shows_her_as_contactada(self):
        client = self.make_client("Ana", "Previa", phone="0981111222")
        older = self.make_attention(client, 50, 9)
        self._post("marcar", client.pk, at=MARKED_AT)
        latest = self.make_attention(client, 40, 10)
        reservation = self._mark_attended(client, latest)

        response = self.client.post(reverse("atenciones:eliminar", kwargs={"pk": latest.pk}))
        reservation.refresh_from_db()

        self.assertRedirects(response, f"{reverse('atenciones:lista')}?page_size=10")
        self.assertEqual(reservation.status, StatusChoices.CONFIRMED)
        contacto = Contacto.objects.get()
        self.assertEqual(contacto.performed_service, older)
        self.assertEqual(contacto.user, self.user)
        self.assertEqual(contacto.contacted_at, MARKED_AT)
        self.assertEqual(table_rows(self.open_list().content), [])
        self.assertEqual(
            table_rows(self.open_list(estado="contactada").content),
            ["Previa, Ana 0981111222 26/4/2026 15/6/2026 15:30 seguimiento Quitar contacto"],
        )

    def test_deleting_her_only_attention_takes_her_off_the_list(self):
        client = self.make_client("Ana", "Unica", phone="0981111222")
        only = self.make_attention(client, 40, 10)
        self._post("marcar", client.pk, at=MARKED_AT)

        response = self.client.post(reverse("atenciones:eliminar", kwargs={"pk": only.pk}))

        self.assertRedirects(response, f"{reverse('atenciones:lista')}?page_size=10")
        self.assertFalse(PerformedService.objects.exists())
        self.assertFalse(Contacto.objects.exists())
        for estado in ("pendiente", "contactada"):
            page = self.open_list(estado=estado)
            self.assertNotContains(page, "Unica, Ana")
        self.assertContains(self.open_list(), "Sin pendientes")
        self.assertContains(self.open_list(estado="contactada"), "Sin contactadas")

    def test_a_reopened_reserva_today_or_later_takes_her_off_the_list(self):
        booked_today = self.make_client("Ana", "Hoy")
        booked_later = self.make_client("Beatriz", "Despues")
        self.make_attention(booked_today, 50, 9)
        self.make_attention(booked_later, 50, 10)
        today_attention = self.make_attention(booked_today, 0, 11)
        later_attention = PerformedService.objects.create(
            client=booked_later,
            professional=self.professional,
            performed_at=(TODAY + timedelta(days=3)).replace(
                hour=9, minute=0, second=0, microsecond=0
            ),
        )
        today_reservation = self._mark_attended(booked_today, today_attention)
        later_reservation = self._mark_attended(booked_later, later_attention)

        for attention in (today_attention, later_attention):
            response = self.client.post(
                reverse("atenciones:eliminar", kwargs={"pk": attention.pk})
            )
            self.assertRedirects(response, f"{reverse('atenciones:lista')}?page_size=10")

        today_reservation.refresh_from_db()
        later_reservation.refresh_from_db()
        self.assertEqual(today_reservation.status, StatusChoices.CONFIRMED)
        self.assertEqual(later_reservation.status, StatusChoices.CONFIRMED)
        self.assertIsNone(today_reservation.attended_at)
        self.assertIsNone(later_reservation.attended_at)
        self.assertEqual(PerformedService.objects.count(), 2)
        pendientes = self.open_list()
        contactadas = self.open_list(estado="contactada")
        self.assertNotContains(pendientes, "Hoy, Ana")
        self.assertNotContains(pendientes, "Despues, Beatriz")
        self.assertNotContains(contactadas, "Hoy, Ana")
        self.assertNotContains(contactadas, "Despues, Beatriz")

    def test_moving_the_fecha_inside_the_plazo_keeps_the_contacto(self):
        service = Service.objects.create(code="GEL-CICLO", name="Gel", price_gs=70000)
        client = self.make_client("Ana", "Fecha", phone="0981111222")
        attention = self._with_service(self.make_attention(client, 40, 10), service)
        self._post("marcar", client.pk, at=MARKED_AT)

        moved = self._set_fecha(attention, 10, 10)

        self.assertRedirects(moved, reverse("atenciones:detalle", kwargs={"pk": attention.pk}))
        contacto = Contacto.objects.get()
        self.assertEqual(contacto.performed_service, attention)
        self.assertEqual(contacto.user, self.user)
        self.assertEqual(contacto.contacted_at, MARKED_AT)
        self.assertNotContains(self.open_list(), "Fecha, Ana")
        self.assertNotContains(self.open_list(estado="contactada"), "Fecha, Ana")

        restored = self._set_fecha(attention, 30, 10)

        self.assertRedirects(restored, reverse("atenciones:detalle", kwargs={"pk": attention.pk}))
        contacto.refresh_from_db()
        self.assertEqual(contacto.performed_service, attention)
        self.assertEqual(contacto.contacted_at, MARKED_AT)
        self.assertEqual(table_rows(self.open_list().content), [])
        self.assertEqual(
            table_rows(self.open_list(estado="contactada").content),
            ["Fecha, Ana 0981111222 16/5/2026 15/6/2026 15:30 seguimiento Quitar contacto"],
        )

    def test_a_new_attention_starts_a_ciclo_the_previous_contacto_does_not_close(self):
        service = Service.objects.create(code="GEL-NUEVA", name="Gel", price_gs=70000)
        client = self.make_client("Ana", "Nueva", phone="0981111222")
        previous = self._with_service(self.make_attention(client, 40, 10), service)
        self._post("marcar", client.pk, at=MARKED_AT)

        created = self.client.post(
            reverse("atenciones:nueva"),
            self._attention_fields(client, local_at(0, 11), service),
        )
        latest = PerformedService.objects.exclude(pk=previous.pk).get()

        self.assertRedirects(created, reverse("atenciones:detalle", kwargs={"pk": latest.pk}))
        self.assertEqual(Contacto.objects.get().performed_service, previous)
        self.assertNotContains(self.open_list(), "Nueva, Ana")
        self.assertNotContains(self.open_list(estado="contactada"), "Nueva, Ana")

        outside_the_plazo = self._set_fecha(latest, 30, 11)

        self.assertRedirects(
            outside_the_plazo, reverse("atenciones:detalle", kwargs={"pk": latest.pk})
        )
        self.assertEqual(Contacto.objects.get().performed_service, previous)
        self.assertEqual(Contacto.objects.get().contacted_at, MARKED_AT)
        self.assertEqual(
            table_rows(self.open_list().content),
            ["Nueva, Ana 0981111222 16/5/2026 Abrir Whatsapp Marcar contactada"],
        )
        self.assertNotContains(self.open_list(estado="contactada"), "Nueva, Ana")

    def test_removing_consentimiento_keeps_her_and_marking_her_inactiva_takes_her_off(self):
        client = self.make_client("Ana", "Pausa", phone="0981111222")
        attention = self.make_attention(client, 40, 10)
        self._post("marcar", client.pk, at=MARKED_AT)

        without_consent = self._save_client(client, active=True, consent=False)
        self.assertRedirects(
            without_consent, reverse("clientes:detalle", kwargs={"pk": client.pk})
        )
        self._assert_contactada("Pausa, Ana", attention)

        restored_consent = self._save_client(client, active=True, consent=True)
        self.assertRedirects(
            restored_consent, reverse("clientes:detalle", kwargs={"pk": client.pk})
        )
        self._assert_contactada("Pausa, Ana", attention)

        inactive = self._save_client(client, active=False, consent=True)
        self.assertRedirects(inactive, reverse("clientes:detalle", kwargs={"pk": client.pk}))
        self._assert_off_both_lists("Pausa, Ana")

        withdrawn = self._save_client(client, active=False, consent=False)
        self.assertRedirects(withdrawn, reverse("clientes:detalle", kwargs={"pk": client.pk}))
        self._assert_off_both_lists("Pausa, Ana")

        restored = self._save_client(client, active=True, consent=False)
        self.assertRedirects(restored, reverse("clientes:detalle", kwargs={"pk": client.pk}))
        self._assert_contactada("Pausa, Ana", attention)

    def test_deleting_a_staff_user_named_on_a_contacto_is_refused(self):
        client = self.make_client("Ana", "Marcada", phone="0981111222")
        self.make_attention(client, 40, 10)
        self._post("marcar", client.pk, at=MARKED_AT)

        with self.assertRaises(ProtectedError):
            with transaction.atomic():
                self.user.delete()

        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())
        contacto = Contacto.objects.get()
        self.assertEqual(contacto.user, self.user)
        self.assertEqual(contacto.contacted_at, MARKED_AT)

    def _post(self, action, pk, at=TODAY, **data):
        data.setdefault("page_size", "10")
        with patch("django.utils.timezone.now", return_value=at):
            return self.client.post(
                reverse(f"seguimiento:{action}", kwargs={"pk": pk}),
                data,
            )

    def _save_client(self, client, *, active, consent):
        data = {
            "first_name": client.first_name,
            "last_name": client.last_name,
            "phone": client.phone,
        }
        if active:
            data["is_active"] = "on"
        if consent:
            data["marketing_consent"] = "on"
        return self.client.post(reverse("clientes:editar", kwargs={"pk": client.pk}), data)

    def _assert_off_both_lists(self, name):
        self.assertNotContains(self.open_list(), name)
        self.assertNotContains(self.open_list(estado="contactada"), name)

    def _assert_contactada(self, name, attention):
        contacto = Contacto.objects.get()
        self.assertEqual(contacto.performed_service, attention)
        self.assertEqual(contacto.user, self.user)
        self.assertEqual(contacto.contacted_at, MARKED_AT)
        self.assertEqual(table_rows(self.open_list().content), [])
        self.assertEqual(
            table_rows(self.open_list(estado="contactada").content),
            [f"{name} 0981111222 6/5/2026 15/6/2026 15:30 seguimiento Quitar contacto"],
        )

    def _attention_fields(self, client, performed_at, service, item=None):
        return {
            "reservation": "",
            "client": str(client.pk),
            "professional": str(self.professional.pk),
            "performed_at": performed_at.strftime("%Y-%m-%dT%H:%M"),
            "notes": "",
            "additional_charge_gs": "0",
            "additional_charge_description": "",
            "items-TOTAL_FORMS": "1",
            "items-INITIAL_FORMS": "1" if item else "0",
            "items-MIN_NUM_FORMS": "0",
            "items-MAX_NUM_FORMS": "30",
            "items-0-id": str(item.pk) if item else "",
            "items-0-service": str(item.service_id if item else service.pk),
            "items-0-unit_price_gs": str(item.unit_price_gs if item else service.price_gs),
            "items-0-quantity": str(item.quantity if item else 1),
        }

    def _set_fecha(self, attention, days_ago, hour):
        item = attention.items.get()
        return self.client.post(
            reverse("atenciones:editar", kwargs={"pk": attention.pk}),
            self._attention_fields(
                attention.client,
                local_at(days_ago, hour),
                item.service,
                item,
            ),
        )

    def _mark_attended(self, client, attention):
        reservation = Reservation.objects.create(
            client=client,
            scheduled_at=attention.performed_at,
            status=StatusChoices.ATTENDED,
            attended_at=attention.performed_at,
        )
        attention.reservation = reservation
        attention.save(update_fields=["reservation", "updated_at"])
        return reservation

    def make_reservation(self, client, days_from_today, hour, status=StatusChoices.CONFIRMED):
        when = (TODAY + timedelta(days=days_from_today)).replace(
            hour=hour,
            minute=0,
            second=0,
            microsecond=0,
        )
        return Reservation.objects.create(client=client, scheduled_at=when, status=status)

    def _with_service(self, attention, service):
        PerformedServiceItem.objects.create(
            performed_service=attention,
            service=service,
            unit_price_gs=service.price_gs,
            quantity=1,
        )
        return attention

    def _pendientes(self, count):
        existing = Client.objects.filter(last_name__startswith="Lista").count()
        for index in range(existing, existing + count):
            client = self.make_client("Ana", f"Lista{index:02d}", phone=f"0981{index:06d}")
            self.make_attention(client, 40, 10)
