"""Kepoli next105 Track B: money/checkout/fingerprint.

Residuals (next104 B) verified on base: (1) Google-auth name
strip()[:80] silently truncated an overlong provider name to a
name never typed (profile name refuses overlong, next104 B);
refusing sign-in would lock the customer out over a provider
field they do not control, so an overlong/control-character
provider name is treated as absent instead -- never truncated,
never stored, sign-in proceeds. (2) locale/driver_locale
strip()[:10] before the enum check (the truncation itself can
never land in the enum) and a non-blank invalid locale was
silently ignored with a 200, so the client believed the
language had changed. (3) profile birthday silently ignored
invalid/respelled dates (int() respelling: "1990-1-1",
"+1990-01-01", Arabic-Indic digits) with a 200. Non-blank
invalid locale/driver_locale/birthday is now a hard 400 before
any field mutation; exact values, padded exact (strip house
shape), blank/absent keep today's shape. Wallet OFF.
"""
import itertools
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Customer
from accounts.views import CustomerGoogleAuthView, CustomerProfileUpdateView


_customer_seq = itertools.count(105001)
_ip_seq = itertools.count(1)


def _unique_ip():
    # The profile/google throttles are IP-keyed (30/hour);
    # ~30 same-IP proof requests exhaust the bucket for
    # later tests in the chunk (429, integrate chunk2).
    n = next(_ip_seq)
    return f"10.105.{n // 250}.{n % 250 + 1}"


def _customer():
    c = Customer(id=next(_customer_seq), name="Alice",
                 email="alice@example.com",
                 email_verified=True, locale="en")
    c.save = MagicMock()
    return c


class Next105BProfileStrictTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = CustomerProfileUpdateView.as_view()

    def _patch(self, data, customer):
        req = self.factory.patch(
            "/api/customer/profile/", data, format="json",
            REMOTE_ADDR=_unique_ip())
        req.session = {"customer_id": customer.id}
        force_authenticate(req, user=customer)
        with patch("accounts.models.Customer.objects") as mock_objs:
            mock_objs.filter.return_value.exclude.return_value \
                .exists.return_value = False
            return self.view(req)

    def test_invalid_locale_and_driver_locale_hard_400(self):
        for data in ({"locale": "zh"}, {"locale": "en-US"},
                     {"locale": "EN"}, {"locale": "e"},
                     {"locale": "en" + "x" * 20},
                     {"driver_locale": "zh"},
                     {"driver_locale": "aryy"},
                     {"driver_locale": "FR"}):
            with self.subTest(data=data):
                customer = _customer()
                resp = self._patch(
                    {**data, "name": "Alice Liddell"}, customer)
                self.assertEqual(
                    resp.status_code, status.HTTP_400_BAD_REQUEST,
                    resp.data)
                self.assertEqual(customer.name, "Alice")
                self.assertEqual(customer.locale, "en")
                customer.save.assert_not_called()

    def test_invalid_or_respelled_birthday_hard_400(self):
        for birthday in ("1990-1-01", "1990-01-1", "+1990-01-01",
                         "1990- 1-01", "١٩٩٠-01-01",
                         "1990/01/01", "not-a-date", "1990-02-30",
                         "1899-12-31", "2999-01-01", "1990-13-01"):
            with self.subTest(birthday=birthday):
                customer = _customer()
                resp = self._patch(
                    {"birthday": birthday, "locale": "fr"},
                    customer)
                self.assertEqual(
                    resp.status_code, status.HTTP_400_BAD_REQUEST,
                    resp.data)
                self.assertEqual(customer.locale, "en")
                customer.save.assert_not_called()

    def test_exact_blank_and_absent_values_pass(self):
        customer = _customer()
        resp = self._patch(
            {"locale": "fr", "driver_locale": "ary",
             "birthday": "1990-01-01"}, customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK,
                         resp.data)
        self.assertEqual(customer.locale, "fr")
        self.assertEqual(customer.driver_locale, "ary")
        self.assertEqual(str(customer.birthday), "1990-01-01")

        customer = _customer()
        resp = self._patch(
            {"locale": "  ar  ", "birthday": " 1985-06-15 "},
            customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK,
                         resp.data)
        self.assertEqual(customer.locale, "ar")
        self.assertEqual(str(customer.birthday), "1985-06-15")

        # Blank locale/driver_locale ignored, blank birthday
        # clears -- today's shape, kept.
        customer = _customer()
        customer.birthday = "1990-01-01"
        resp = self._patch(
            {"locale": "", "driver_locale": "  ",
             "birthday": ""}, customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK,
                         resp.data)
        self.assertEqual(customer.locale, "en")
        self.assertIsNone(customer.birthday)


class Next105BGoogleNameTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        patcher = patch("accounts.views.settings")
        self.mock_settings = patcher.start()
        self.mock_settings.GOOGLE_OAUTH_CLIENT_ID = \
            "test-client-id.apps.googleusercontent.com"
        self.addCleanup(patcher.stop)

    def _post_new(self, name):
        req = self.factory.post(
            "/api/customer/auth/google/",
            {"credential": "valid-token"}, format="json",
            REMOTE_ADDR=_unique_ip())
        _sess_data = {}
        req.session = MagicMock()
        req.session.get = lambda k, d=None: _sess_data.get(k, d)
        req.session.__setitem__ = \
            lambda s, k, v: _sess_data.__setitem__(k, v)
        req.session.pop = lambda k, d=None: _sess_data.pop(k, d)
        new_customer = Customer(
            id=10, name="", email="new@google.com",
            google_sub="google-sub-new")
        new_customer.save = MagicMock()
        with patch("accounts.views._verify_google_token") as verify, \
                patch("accounts.views.Customer.objects") as objects:
            verify.return_value = {
                "sub": "google-sub-new",
                "email": "new@google.com", "name": name}
            filter_mock = MagicMock()
            filter_mock.first.return_value = None
            filter_mock.exclude.return_value.first.return_value = None
            filter_mock.__getitem__.return_value = []
            objects.filter.return_value = filter_mock
            objects.create.return_value = new_customer
            resp = CustomerGoogleAuthView.as_view()(req)
            created_name = objects.create.call_args.kwargs["name"]
        return resp, created_name

    def test_overlong_or_control_google_name_absent_not_truncated(self):
        for name in ("A" * 81, "B" * 200, "Chez\nKarim",
                     "Chez\x00Karim"):
            with self.subTest(name=name[:20], length=len(name)):
                resp, created_name = self._post_new(name)
                # Sign-in is not refused over a provider field.
                self.assertEqual(resp.status_code,
                                 status.HTTP_200_OK, resp.data)
                self.assertEqual(created_name, "")

    def test_exact_google_name_kept(self):
        for name, expected in (("New User", "New User"),
                               ("  New User  ", "New User"),
                               ("C" * 80, "C" * 80)):
            with self.subTest(name=name[:20]):
                resp, created_name = self._post_new(name)
                self.assertEqual(resp.status_code,
                                 status.HTTP_200_OK, resp.data)
                self.assertEqual(created_name, expected)
