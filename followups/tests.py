import re
from datetime import datetime, timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from clients.models import Client
from clients.tests import form_html, option_values, selected_options
from performed_services.models import PerformedService, PerformedServiceItem
from professionals.models import Professional
from reservations.models import Reservation, StatusChoices
from services.models import CategoryChoices, Service

User = get_user_model()

BUENOS_AIRES = ZoneInfo("America/Argentina/Buenos_Aires")
TODAY = datetime(2026, 6, 15, 12, 0, tzinfo=BUENOS_AIRES)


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
        self.assertNotContains(response, "WhatsApp")
        self.assertNotContains(response, "Marcar contactada")
        self.assertNotContains(response, "Quitar contacto")
        self.assertNotContains(response, "Estado")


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
                "Manana, Ana 0981000001 WhatsApp 16/5/2026",
                "Noche, Beatriz 0981000002 WhatsApp 16/5/2026",
                "Tarde, Carla 0981000003 WhatsApp 16/5/2026",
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

    def test_a_clienta_without_marketing_consent_stays_off_the_list(self):
        client = self.make_client("Ana", "Privada", marketing_consent=False)
        self.make_attention(client, 40, 10)

        self.assertNotContains(self.open_list(), "Privada, Ana")

    def test_an_empty_phone_does_not_remove_her(self):
        client = self.make_client("Ana", "SinNumero", phone="")
        self.make_attention(client, 30, 10)

        self.assertEqual(
            table_rows(self.open_list().content),
            ["SinNumero, Ana — 16/5/2026"],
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
                "Corta, Ana 12345 6/5/2026",
                "Vacia, Beatriz — 6/5/2026",
            ],
        )
        self.assertNotContains(response, "WhatsApp")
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

        self.assertIn("<a ", row)
        self.assertNotIn("<form", row)
        self.assertNotIn("<button", row)
        self.assertIn('href="https://wa.me/595981123456?', row)
        self.assertEqual(
            table_rows(self.open_list().content),
            ["Pendiente, Ana +595 981 123 456 WhatsApp 6/5/2026"],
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
            ["Atrasada, Ana 0981222333 WhatsApp 6/5/2026"],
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
                "Atendida, Carla 0981000003 WhatsApp 6/5/2026",
                "Ausente, Beatriz 0981000002 WhatsApp 6/5/2026",
                "Cancelada, Ana 0981000001 WhatsApp 6/5/2026",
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
            ["Ciclo, Carla 0981999888 WhatsApp 11/5/2026"],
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
            ["Empate, Ana 0981555666 WhatsApp 6/5/2026"],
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
                "Perez, Carla 0981000001 WhatsApp 6/5/2026",
                "Alvarez, Ana 222 16/5/2026",
                "Alvarez, Ana 111 16/5/2026",
                "Alvarez, Zoe 0981000009 WhatsApp 16/5/2026",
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
            ["Justa, Ana 0981000021 WhatsApp 25/5/2026"],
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
                "Acrilico, Beatriz 0981000002 WhatsApp 16/5/2026",
                "Gel, Ana 0981000001 WhatsApp 16/5/2026",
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
            ["Lista10, Ana 0981000010 WhatsApp 6/5/2026"],
        )
        self.assertContains(second, "Anterior")
        self.assertContains(second, "Siguiente")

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
