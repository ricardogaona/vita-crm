import re
from datetime import date
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Client

User = get_user_model()

LIST_PATHS = (
    "clientes:lista",
    "reservas:lista",
    "atenciones:lista",
    "seguimiento:lista",
    "profesionales:lista",
    "servicios:lista",
)


def form_html(content, marker):
    html = content.decode()
    matches = [
        form
        for form in re.findall(r"<form\b.*?</form>", html, flags=re.DOTALL)
        if marker in form
    ]
    if len(matches) != 1:
        raise AssertionError(f"{marker}: {len(matches)} forms")
    return matches[0]


def input_values(form):
    found = {}
    for tag in re.findall(r"<input\b[^>]*>", form):
        name = re.search(r'\bname="([^"]*)"', tag)
        if name is None:
            continue
        value = re.search(r'\bvalue="([^"]*)"', tag)
        found.setdefault(name.group(1), []).append("" if value is None else value.group(1))
    return found


def option_values(form):
    return re.findall(r'<option value="([^"]*)"', form)


def selected_options(form):
    return re.findall(r'<option value="([^"]*)"[^>]*\bselected\b', form)


class ClientModelTests(TestCase):
    def test_create_with_name_only_leaves_optional_fields_empty(self):
        client = Client(first_name="Ana", last_name="Gomez")
        client.full_clean()
        client.save()

        self.assertEqual(client.identification_number, "")
        self.assertEqual(client.tax_id, "")
        self.assertEqual(client.tax_name, "")
        self.assertEqual(client.phone, "")
        self.assertEqual(client.email, "")
        self.assertEqual(client.source, "")
        self.assertEqual(client.notes, "")
        self.assertIsNone(client.referred_by)
        self.assertIsNone(client.first_contact_date)
        self.assertTrue(client.is_active)
        self.assertFalse(client.marketing_consent)
        self.assertIsNone(client.marketing_consent_at)
        self.assertFalse(client.has_service_history())

    def test_phone_does_not_imply_marketing_consent(self):
        client = Client.objects.create(
            first_name="Ana",
            last_name="Gomez",
            phone="+595981000000",
        )

        self.assertFalse(client.marketing_consent)
        self.assertIsNone(client.marketing_consent_at)

    def test_whitespace_names_are_stripped_and_blank_names_rejected(self):
        client = Client(first_name="  Ana  ", last_name="  Gomez ")
        client.full_clean()
        client.save()
        client.refresh_from_db()

        self.assertEqual(client.first_name, "Ana")
        self.assertEqual(client.last_name, "Gomez")

        blank = Client(first_name="   ", last_name="   ")
        with self.assertRaises(ValidationError) as caught:
            blank.full_clean()
        self.assertIn("first_name", caught.exception.error_dict)
        self.assertIn("last_name", caught.exception.error_dict)

    def test_marketing_consent_sets_timestamp_once(self):
        client = Client.objects.create(first_name="Ana", last_name="Gomez")
        self.assertIsNone(client.marketing_consent_at)

        client.marketing_consent = True
        client.save()
        client.refresh_from_db()
        stamp = client.marketing_consent_at
        self.assertIsNotNone(stamp)

        client.marketing_consent = False
        client.save()
        client.refresh_from_db()
        self.assertFalse(client.marketing_consent)
        self.assertEqual(client.marketing_consent_at, stamp)

    def test_self_referral_is_rejected(self):
        client = Client.objects.create(first_name="Ana", last_name="Gomez")
        client.referred_by = client

        with self.assertRaises(ValidationError) as caught:
            client.full_clean()
        self.assertIn("referred_by", caught.exception.error_dict)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Client.objects.filter(pk=client.pk).update(referred_by_id=client.pk)

    def test_referral_without_source_is_allowed(self):
        referrer = Client.objects.create(first_name="Lia", last_name="Perez")
        client = Client(
            first_name="Ana",
            last_name="Gomez",
            referred_by=referrer,
            source="",
        )
        client.full_clean()
        client.save()

        referrer.delete()
        client.refresh_from_db()
        self.assertIsNone(client.referred_by)

    def test_same_email_can_be_stored_twice(self):
        Client.objects.create(first_name="Ana", last_name="Gomez", email="ana@example.com")
        other = Client(first_name="Ana", last_name="Lopez", email="ana@example.com")
        other.full_clean()
        other.save()

        self.assertEqual(Client.objects.filter(email="ana@example.com").count(), 2)

    def test_search_requires_every_term(self):
        Client.objects.create(
            first_name="Ana",
            last_name="Gomez",
            identification_number="1234567",
            phone="+595981555",
            email="ana@example.com",
        )
        Client.objects.create(first_name="Beatriz", last_name="Diaz", phone="+595981000")

        names = set(Client.objects.search("Ana Gomez").values_list("first_name", flat=True))
        self.assertEqual(names, {"Ana"})
        self.assertEqual(
            set(Client.objects.search("1234567").values_list("first_name", flat=True)),
            {"Ana"},
        )
        self.assertEqual(
            set(Client.objects.search("981555").values_list("first_name", flat=True)),
            {"Ana"},
        )
        self.assertEqual(
            set(Client.objects.search("ana@example.com").values_list("first_name", flat=True)),
            {"Ana"},
        )
        self.assertFalse(Client.objects.search("Ana Beatriz").exists())


class ClientViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("visitante", password="clave-segura")
        self.client.force_login(self.user)

    def test_anonymous_user_goes_to_login(self):
        self.client.logout()
        response = self.client.get(reverse("clientes:lista"))

        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response.url)
        self.assertIn("next=/clientes/", response.url)

    def test_create_with_name_only_leaves_phone_empty(self):
        response = self.client.post(
            reverse("clientes:nueva"),
            {"first_name": "  Ana  ", "last_name": " Gomez ", "is_active": "on"},
        )
        client = Client.objects.get()

        self.assertRedirects(response, reverse("clientes:detalle", kwargs={"pk": client.pk}))
        self.assertEqual(client.first_name, "Ana")
        self.assertEqual(client.last_name, "Gomez")
        self.assertEqual(client.phone, "")
        self.assertEqual(client.email, "")
        self.assertEqual(client.identification_number, "")
        self.assertFalse(client.marketing_consent)
        self.assertIsNone(client.marketing_consent_at)
        self.assertTrue(client.is_active)

    def test_create_with_name_and_local_phone(self):
        response = self.client.post(
            reverse("clientes:nueva"),
            {
                "first_name": "  Ana  ",
                "last_name": " Gomez ",
                "phone": "0981123456",
                "is_active": "on",
            },
        )
        client = Client.objects.get()

        self.assertRedirects(response, reverse("clientes:detalle", kwargs={"pk": client.pk}))
        self.assertEqual(client.first_name, "Ana")
        self.assertEqual(client.last_name, "Gomez")
        self.assertEqual(client.phone, "0981123456")
        self.assertTrue(client.is_active)

    def test_create_form_defaults(self):
        response = self.client.get(reverse("clientes:nueva"))
        form = response.context["form"]

        self.assertFalse(form["marketing_consent"].value())
        self.assertTrue(form["is_active"].value())
        self.assertContains(response, "novalidate")
        self.assertContains(response, "Teléfono")
        self.assertContains(response, 'data-phone-digits="true"')
        self.assertContains(response, 'placeholder="09xxxxxxxx"')
        self.assertContains(response, 'pattern="[0-9]*"')
        self.assertNotContains(response, 'data-phone-mask="true"')
        for name in (
            "identification_number",
            "tax_id",
            "tax_name",
            "email",
            "first_contact_date",
        ):
            self.assertNotContains(response, f'name="{name}"')

    def test_blank_name_shows_a_form_error(self):
        response = self.client.post(
            reverse("clientes:nueva"),
            {"first_name": "   ", "last_name": "Gomez", "phone": "0981123456"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("first_name", response.context["form"].errors)
        self.assertFalse(Client.objects.exists())

    def test_blank_phone_is_allowed(self):
        response = self.client.post(
            reverse("clientes:nueva"),
            {
                "first_name": "Ana",
                "last_name": "Gomez",
                "phone": "",
                "is_active": "on",
            },
        )
        client = Client.objects.get()

        self.assertRedirects(response, reverse("clientes:detalle", kwargs={"pk": client.pk}))
        self.assertEqual(client.phone, "")

    def test_invalid_phone_shows_a_form_error(self):
        for phone in ("+595981", "(0981) 123-456", "0981 123456", "+595981123456"):
            with self.subTest(phone=phone):
                response = self.client.post(
                    reverse("clientes:nueva"),
                    {
                        "first_name": "Ana",
                        "last_name": "Gomez",
                        "phone": phone,
                        "is_active": "on",
                    },
                )

                self.assertEqual(response.status_code, 200)
                error = response.context["form"].errors["phone"][0]
                self.assertContains(response, error)
                self.assertContains(response, "El teléfono tiene que tener el formato 09xxxxxxxx.")
                self.assertFalse(Client.objects.exists())

    def test_edit_can_store_optional_data_and_deactivate(self):
        client = Client.objects.create(
            first_name="Ana",
            last_name="Gomez",
            identification_number="1234567",
            tax_id="80012345-6",
            tax_name="Ana Gomez",
            email="ana@example.com",
            first_contact_date=date(2024, 3, 15),
        )
        referrer = Client.objects.create(first_name="Lia", last_name="Perez")

        opened = self.client.get(reverse("clientes:editar", kwargs={"pk": client.pk}))
        for name in (
            "identification_number",
            "tax_id",
            "tax_name",
            "email",
            "first_contact_date",
        ):
            self.assertNotContains(opened, f'name="{name}"')

        response = self.client.post(
            reverse("clientes:editar", kwargs={"pk": client.pk}),
            {
                "first_name": "Ana",
                "last_name": "Gomez",
                "phone": "0981123456",
                "source": "referido",
                "referred_by": referrer.pk,
                "marketing_consent": "on",
                "notes": "Prefiere la mañana.",
            },
        )

        self.assertRedirects(response, reverse("clientes:detalle", kwargs={"pk": client.pk}))
        client.refresh_from_db()
        self.assertEqual(client.phone, "0981123456")
        self.assertEqual(client.identification_number, "1234567")
        self.assertEqual(client.tax_id, "80012345-6")
        self.assertEqual(client.tax_name, "Ana Gomez")
        self.assertEqual(client.email, "ana@example.com")
        self.assertEqual(client.source, "referido")
        self.assertEqual(client.referred_by, referrer)
        self.assertEqual(client.first_contact_date, date(2024, 3, 15))
        self.assertTrue(client.marketing_consent)
        self.assertIsNotNone(client.marketing_consent_at)
        self.assertLessEqual(client.marketing_consent_at, timezone.now())
        self.assertFalse(client.is_active)
        self.assertEqual(client.notes, "Prefiere la mañana.")

    def test_edit_form_shows_a_stored_phone_as_local_digits(self):
        client = Client.objects.create(
            first_name="Ana",
            last_name="Gomez",
            phone="+595 981 123 456",
        )

        response = self.client.get(reverse("clientes:editar", kwargs={"pk": client.pk}))

        self.assertContains(response, 'value="0981123456"')

    def test_edit_form_keeps_a_phone_that_cannot_be_normalized(self):
        client = Client.objects.create(
            first_name="Ana",
            last_name="Gomez",
            phone="12345",
        )

        response = self.client.get(reverse("clientes:editar", kwargs={"pk": client.pk}))

        self.assertContains(response, 'value="12345"')

    def test_self_referral_is_rejected_on_the_form(self):
        client = Client.objects.create(first_name="Ana", last_name="Gomez")

        response = self.client.post(
            reverse("clientes:editar", kwargs={"pk": client.pk}),
            {
                "first_name": "Ana",
                "last_name": "Gomez",
                "phone": "0981123456",
                "referred_by": client.pk,
                "is_active": "on",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("referred_by", response.context["form"].errors)
        client.refresh_from_db()
        self.assertIsNone(client.referred_by)

    def test_search_list_and_pagination_keep_the_query(self):
        Client.objects.create(first_name="Ana", last_name="Gomez", phone="+595981555")
        Client.objects.create(first_name="Beatriz", last_name="Diaz")
        for index in range(26):
            Client.objects.create(first_name=f"Nombre{index:02d}", last_name="Lista")

        found = self.client.get(reverse("clientes:lista"), {"q": "Gomez"}, follow=True)
        self.assertContains(found, "Ana")
        self.assertNotContains(found, "Beatriz")

        page = self.client.get(
            reverse("clientes:lista"),
            {"q": "Lista", "page": 2},
            follow=True,
        )
        self.assertEqual(page.context["page_obj"].number, 2)
        self.assertEqual(page.context["page_obj"].paginator.per_page, 10)
        self.assertContains(page, "q=Lista")
        self.assertContains(page, "page=1")

    def test_detail_shows_the_client(self):
        client = Client.objects.create(
            first_name="Ana",
            last_name="Gomez",
            email="ana@example.com",
        )

        response = self.client.get(reverse("clientes:detalle", kwargs={"pk": client.pk}))

        self.assertContains(response, "Gomez, Ana")
        self.assertContains(response, "ana@example.com")
        self.assertContains(response, "Creada")
        self.assertNotContains(response, "Fecha programada")

    def test_delete_removes_a_client_without_history(self):
        client = Client.objects.create(first_name="Ana", last_name="Gomez")

        response = self.client.post(reverse("clientes:eliminar", kwargs={"pk": client.pk}))

        self.assertRedirects(response, f"{reverse('clientes:lista')}?page_size=10")
        self.assertFalse(Client.objects.filter(pk=client.pk).exists())

    def test_delete_is_blocked_when_there_is_service_history(self):
        client = Client.objects.create(first_name="Ana", last_name="Gomez")

        with patch.object(Client, "has_service_history", return_value=True):
            response = self.client.post(
                reverse("clientes:eliminar", kwargs={"pk": client.pk}),
                follow=True,
            )

        self.assertContains(response, "Podés desactivarla")
        self.assertTrue(Client.objects.filter(pk=client.pk).exists())

    def test_delete_rejects_get(self):
        client = Client.objects.create(first_name="Ana", last_name="Gomez")
        response = self.client.get(reverse("clientes:eliminar", kwargs={"pk": client.pk}))
        self.assertEqual(response.status_code, 405)


class ClientPageSizeTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("visitante", password="clave-segura")
        self.client.force_login(self.user)

    def _clients(self, count):
        for index in range(count):
            Client.objects.create(first_name="Ana", last_name=f"Lista{index:02d}")

    def _names(self, response):
        return [client.last_name for client in response.context["page_obj"]]

    def test_ten_fifteen_and_twenty_rows_open_directly(self):
        self._clients(22)

        expectations = (
            ("10", ["Lista00", "Lista09"], "Lista10"),
            ("15", ["Lista00", "Lista14"], "Lista15"),
            ("20", ["Lista00", "Lista19"], "Lista20"),
        )
        for size, present, absent in expectations:
            with self.subTest(size=size):
                response = self.client.get(reverse("clientes:lista"), {"page_size": size})

                self.assertEqual(response.status_code, 200)
                self.assertEqual(len(response.context["page_obj"].object_list), int(size))
                names = self._names(response)
                self.assertEqual(names[0], present[0])
                self.assertEqual(names[-1], present[1])
                self.assertNotContains(response, absent)

    def test_a_legal_page_size_does_not_redirect(self):
        Client.objects.create(first_name="Ana", last_name="Gomez")

        for size in ("10", "15", "20"):
            with self.subTest(size=size):
                response = self.client.get(
                    reverse("clientes:lista"),
                    {"page_size": size, "q": "Gomez", "page": "1"},
                )
                self.assertEqual(response.status_code, 200)

    def test_a_short_page_shows_the_remaining_rows_and_mostrar(self):
        self._clients(4)

        response = self.client.get(reverse("clientes:lista"), {"page_size": "10"})

        self.assertEqual(self._names(response), ["Lista00", "Lista01", "Lista02", "Lista03"])
        self.assertContains(response, "Mostrar")
        self.assertNotContains(response, "Anterior")
        self.assertNotContains(response, "Siguiente")
        mostrar = form_html(response.content, 'aria-label="Mostrar"')
        self.assertEqual(option_values(mostrar), ["10", "15", "20"])
        self.assertEqual(selected_options(mostrar), ["10"])

    def test_mostrar_is_absent_when_there_are_no_rows(self):
        response = self.client.get(reverse("clientes:lista"), {"page_size": "10"})

        self.assertNotContains(response, "Mostrar")
        self.assertNotContains(response, "Anterior")

    def test_mostrar_is_absent_when_the_search_matches_nothing(self):
        Client.objects.create(first_name="Ana", last_name="Gomez")

        response = self.client.get(
            reverse("clientes:lista"),
            {"q": "Nadie", "page_size": "10"},
        )

        self.assertNotContains(response, "Mostrar")
        self.assertContains(response, "Sin resultados")

    def test_pagination_keeps_the_page_size_once_the_rows_span_two_pages(self):
        self._clients(11)

        response = self.client.get(
            reverse("clientes:lista"),
            {"q": "Lista", "page_size": "10", "page": "2"},
        )
        html = response.content.decode()

        self.assertEqual(self._names(response), ["Lista10"])
        self.assertIn("Anterior", html)
        self.assertIn("Siguiente", html)
        self.assertIn("2 / 2", html)
        anterior = re.search(r'<a\b[^>]*href="([^"]*)"[^>]*>Anterior</a>', html)
        self.assertIsNotNone(anterior)
        self.assertEqual(
            parse_qs(urlsplit(anterior.group(1).replace("&amp;", "&")).query),
            {"q": ["Lista"], "page_size": ["10"], "page": ["1"]},
        )
        self.assertIsNone(re.search(r'<a\b[^>]*>Siguiente</a>', html))

    def test_mostrar_keeps_the_search_and_drops_the_page(self):
        Client.objects.create(first_name="Ana", last_name="Lista")

        response = self.client.get(
            reverse("clientes:lista"),
            {"q": "Lista", "page": "2", "page_size": "15"},
        )
        mostrar = form_html(response.content, 'aria-label="Mostrar"')
        search = form_html(response.content, 'role="search"')

        self.assertIn('method="get"', mostrar)
        self.assertIn(f'action="{reverse("clientes:lista")}"', mostrar)
        self.assertNotIn("<button", mostrar)
        self.assertEqual(input_values(mostrar), {"q": ["Lista"]})
        self.assertEqual(option_values(mostrar), ["10", "15", "20"])
        self.assertEqual(selected_options(mostrar), ["15"])
        self.assertEqual(input_values(search)["q"], ["Lista"])
        self.assertEqual(input_values(search)["page_size"], ["15"])
        self.assertNotIn("page", input_values(search))

    def test_an_illegal_page_size_redirects_to_ten_and_keeps_the_search_and_page(self):
        cases = [
            {"q": "Ana", "page": "3"},
            {"page_size": "25", "q": "Ana", "page": "3"},
            {"page_size": "", "q": "Ana", "page": "3"},
            {"page_size": "010", "q": "Ana", "page": "3"},
            {"page_size": "10.0", "q": "Ana", "page": "3"},
        ]
        for params in cases:
            with self.subTest(params=params):
                response = self.client.get(reverse("clientes:lista"), params)
                self._assert_corrected(response)

        repeated = self.client.get(
            f"{reverse('clientes:lista')}?page_size=15&page_size=20&q=Ana&page=3"
        )
        self._assert_corrected(repeated)
        doubled = self.client.get(
            f"{reverse('clientes:lista')}?q=Ana&page=3&page_size=10&page_size=10"
        )
        self._assert_corrected(doubled)

    def test_a_page_past_the_end_shows_the_last_page(self):
        self._clients(12)

        response = self.client.get(
            reverse("clientes:lista"),
            {"page_size": "10", "page": "8"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["page_obj"].number, 2)
        self.assertEqual(self._names(response), ["Lista10", "Lista11"])

    def test_the_menu_stays_at_ten_when_this_list_is_at_twenty(self):
        response = self.client.get(reverse("clientes:lista"), {"page_size": "20"})

        for name in LIST_PATHS:
            if name == "reservas:lista":
                self.assertContains(response, f'href="{reverse("reservas:calendario")}"')
            else:
                self.assertContains(response, f'href="{reverse(name)}?page_size=10"')

    def test_opening_and_leaving_a_client_uses_ten_rows(self):
        client = Client.objects.create(first_name="Ana", last_name="Gomez")
        detail_url = reverse("clientes:detalle", kwargs={"pk": client.pk})
        list_href = f'href="{reverse("clientes:lista")}?page_size=10"'

        created = self.client.get(reverse("clientes:nueva"))
        self.assertContains(created, f"{list_href}>Clientas</a>")
        self.assertContains(created, f"{list_href}>Volver</a>")

        detail = self.client.get(detail_url)
        self.assertContains(detail, f"{list_href}>Clientas</a>")

        edited = self.client.get(reverse("clientes:editar", kwargs={"pk": client.pk}))
        self.assertContains(edited, f"{list_href}>Clientas</a>")
        self.assertContains(edited, f'href="{detail_url}">Volver</a>')
        self.assertNotContains(edited, f'href="{detail_url}?page_size=')

    def _assert_corrected(self, response):
        self.assertEqual(response.status_code, 302)
        self.assertEqual(urlsplit(response.url).path, reverse("clientes:lista"))
        self.assertEqual(
            parse_qs(urlsplit(response.url).query),
            {"q": ["Ana"], "page": ["3"], "page_size": ["10"]},
        )
