"""Kepoli heavy43 Track D: security/privacy fresh variants.

Base heavy42 integrate 6c0d5b13. Sentry/log scrub respellings,
NotificationLog masking variants, auth strict text (staff PIN set),
CSV formula guards, token redaction -- variants not covered in
heavy42-D. Benign values pinned alongside every widening.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

TOKEN = "abcdef0123456789abcdef0123456789abcdef0123456789"


class SentryScrubTests(SimpleTestCase):
    def test_split_and_identity_key_respelling(self):
        from config.sentry import scrub_sentry_event

        extra = {
            "e_mail": "john@example.com",
            "eMail": "john@example.com",
            "mail": "john@example.com",
            "whats_app": "0612345678",
            "pass_word": "hunter2secret",
            "passWord": "hunter2secret",
            "IPAddress": "1.2.3.4",
            "national_id": "AB123456",
            "street": "Rue Secret 1",
            "town": "Secretville",
            "district": "Secret District",
            "quarter": "Secret Quarter",
            "gsm": "0612345678",
            "msisdn": "212612345678",
            "imei": "123456789012345",
            "bank_id": "BANKSECRET",
            "social_security": "SSSECRET",
            "tenant_slug": "chez-hassan",
            "page": 2,
            "mailing_list_size": 42,
        }
        out = scrub_sentry_event({"extra": extra})["extra"]
        blob = repr(out)
        for leaked in ("john@example.com", "0612345678", "hunter2secret",
                       "1.2.3.4", "AB123456", "Rue Secret", "Secretville",
                       "Secret District", "Secret Quarter", "212612345678",
                       "123456789012345", "BANKSECRET", "SSSECRET"):
            self.assertNotIn(leaked, blob, leaked)
        self.assertEqual(out["tenant_slug"], "chez-hassan")
        self.assertEqual(out["page"], 2)
        self.assertEqual(out["mailing_list_size"], 42)

    def test_urlish_keys_redacted_not_scrubbed_whole(self):
        from config.sentry import scrub_sentry_event

        secret = "secrettokenvalue"
        extra = {
            "redirect_uri": f"https://x.example/cb?token={secret}&page=2",
            "return_to": f"/activate/{secret}",
            "next": "/cb?phone=0612345678&page=2",
            "link": f"https://x.example/api/track/{secret}/",
            "uri": f"https://x.example/cb?token={secret}",
            "callback": f"https://x.example/cb?token={secret}",
            "download_link": f"https://x.example/api/private-media/{secret}/",
            "tenant_slug": "chez-hassan",
        }
        out = scrub_sentry_event({"extra": extra})["extra"]
        blob = repr(out)
        self.assertNotIn(secret, blob)
        self.assertNotIn("0612345678", blob)
        self.assertIn("page=2", out["redirect_uri"])
        self.assertIn("page=2", out["next"])
        self.assertEqual(out["tenant_slug"], "chez-hassan")

    def test_secret_assignment_and_url_free_text(self):
        from config.sentry import scrub_sentry_event

        for text in (
            "login failed password=hunter2secret end",
            "otp: 123456 end",
            "api_key=sk-live-1234567890 end",
            "secret: abcdef123456 end",
            "Authorization: Basic dXNlcjpwYXNzd29yZA== end",
            f"GET https://x.example/api/track/{TOKEN}/?page=2 failed",
            f"GET /api/track/{TOKEN} failed",
            "cb https://x.example/cb?token=abcdef123456&page=2 end",
        ):
            out = scrub_sentry_event({"message": text})["message"]
            for leaked in ("hunter2secret", "123456", "sk-live",
                           "abcdef123456", "dXNlcjpwYXNzd29yZA", TOKEN):
                self.assertNotIn(leaked, out, text)
        clean = scrub_sentry_event(
            {"message": "menu_view page=2 tenant=chez-hassan"})["message"]
        self.assertEqual(clean, "menu_view page=2 tenant=chez-hassan")

    def test_phone_email_respelling_text(self):
        from config.sentry import scrub_sentry_event

        for text in (
            "call 06*12*34*56*78 now",
            "call 06|12|34|56|78 now",
            "call 06~12~34~56~78 now",
            "mail john [at] example [dot] com now",
            "mail john(at)example(dot)com now",
            "mail john%40example.com now",
            "mail john&#64;example.com now",
            "phone \u2070\u2076\u00b9\u00b2\u00b3\u2074"
            "\u2075\u2076\u2077\u2078 now",
        ):
            out = scrub_sentry_event({"message": text})["message"]
            self.assertNotIn("06*12", out, text)
            self.assertNotIn("06|12", out, text)
            self.assertNotIn("06~12", out, text)
            self.assertNotIn("john", out, text)
            self.assertNotIn("\u2070\u2076", out, text)

    def test_set_and_bytes_key_scrubbed(self):
        from config.sentry import scrub_sentry_event

        event = {"extra": {
            "vals": {"john@example.com", "0612345678"},
            b"john@example.com": "x",
            "count": 42,
        }}
        blob = repr(scrub_sentry_event(event))
        self.assertNotIn("john@example.com", blob)
        self.assertNotIn("0612345678", blob)
        self.assertIn("'count': 42", blob)


class LogScrubTests(SimpleTestCase):
    def test_query_key_respelling(self):
        from config.logging_utils import redact_query_string

        for key in ("e_mail", "mail", "whats_app", "pass_word",
                    "national_id", "street", "town", "district",
                    "quarter", "gsm", "msisdn", "imei", "account",
                    "account_id", "wallet", "wallet_id", "bank_id",
                    "staff_id", "ip_addr", "remote_addr",
                    "x_forwarded_for", "social_security", "postal",
                    "next", "redirect_uri", "return_url", "callback",
                    "link", "uri"):
            out = redact_query_string(f"{key}=SECRETVALUE&page=2")
            self.assertNotIn("SECRETVALUE", out, key)
            self.assertIn("page=2", out, key)
        self.assertEqual(
            redact_query_string("page=2&sort=price"), "page=2&sort=price")

    def test_pipe_joined_query_and_nested_redirect(self):
        from config.logging_utils import redact_query_string

        out = redact_query_string("page=2|phone=0612345678")
        self.assertNotIn("0612345678", out)
        self.assertIn("page=2", out)
        out = redact_query_string(
            "next=%2Fcb%3Ftoken%3Dsecret123&page=2")
        self.assertNotIn("secret123", out)
        self.assertIn("page=2", out)
        # A benign pipe value with no key= after it stays readable.
        self.assertIn("filter", redact_query_string("filter=a|b&page=2"))

    def test_path_phone_email_segments(self):
        from config.logging_utils import redact_path, redact_url

        for path in (
            "/api/orders/by-phone/0612345678",
            "/api/customers/0612345678/orders",
            "/api/customers/john@example.com/orders",
            "/api/customers/john[at]example.com/orders",
        ):
            out = redact_path(path)
            self.assertNotIn("0612345678", out, path)
            self.assertNotIn("john@example.com", out, path)
            self.assertNotIn("john[at]example.com", out, path)
        self.assertEqual(redact_path("/menu/tagine"), "/menu/tagine")
        self.assertEqual(
            redact_url("https://x.example/menu/tagine?page=2"),
            "https://x.example/menu/tagine?page=2")


class NotificationMaskTests(SimpleTestCase):
    def test_at_email_and_separator_phones(self):
        from accounts.notifications import (
            mask_recipient, recipient_hash_for, scrub_pii_text)

        for raw in ("john[at]example.com", "john [at] example.com",
                    "john [at] example [dot] com",
                    "John <john[at]example.com>"):
            stored, hashed = mask_recipient(raw)
            self.assertNotIn("john", stored, raw)
            self.assertEqual(hashed, recipient_hash_for("john@example.com"),
                             raw)
        for raw in ("0612*34*56*78", "0612|34|56|78", "0612~34~56~78"):
            stored, hashed = mask_recipient(raw)
            self.assertNotIn("0612", stored, raw)
            self.assertEqual(hashed, recipient_hash_for("0612345678"), raw)
        self.assertEqual(mask_recipient("driver:12"), ("driver:12", ""))
        self.assertEqual(mask_recipient("3/5 subs"), ("3/5 subs", ""))

        for text in ("call 06*12*34*56*78", "call 06|12|34|56|78",
                     "mail john [at] example [dot] com",
                     "mail john%40example.com"):
            out = scrub_pii_text(text)
            self.assertNotIn("06*12", out, text)
            self.assertNotIn("06|12", out, text)
            self.assertNotIn("john", out, text)

    def test_full_phone_list_masked_each(self):
        from accounts.notifications import mask_recipient

        # Two full numbers are a LIST, not one comma-grouped phone:
        # each masks, and no concatenated hash is stored (erase/export
        # for either number must not be poisoned by a merged hash).
        stored, hashed = mask_recipient("0612345678,0698765432")
        self.assertEqual(stored, "***78, ***32")
        self.assertEqual(hashed, "")
        stored, hashed = mask_recipient("+212612345678;+212698765432")
        self.assertNotIn("612345678", stored)
        self.assertNotIn("698765432", stored)
        self.assertEqual(hashed, "")
        # One comma-grouped phone still masks as a single recipient.
        stored, hashed = mask_recipient("06,12,34,56,78")
        self.assertEqual(stored, "***78")
        self.assertTrue(hashed)


class SmsEchoTests(SimpleTestCase):
    def test_separator_grouped_echo(self):
        from menu.sms import _scrub_phone

        for text in ("failed 06*12*34*56*78", "failed 06|12|34|56|78",
                     "failed 06~12~34~56~78"):
            out = _scrub_phone(text, "0612345678")
            self.assertNotIn("06*12", out, text)
            self.assertNotIn("06|12", out, text)
            self.assertNotIn("06~12", out, text)
            self.assertIn("5678", out, text)


class AnalyticsTests(SimpleTestCase):
    def test_metadata_key_respelling_dropped(self):
        from menu.views import AnalyticsEventInputSerializer

        ser = AnalyticsEventInputSerializer(data={
            "event_type": "menu_view",
            "metadata": {
                "mail": "john-example-com",
                "e_mail": "john-example-com",
                "whats_app": "0612345678",
                "street": "rue-secret",
                "town": "secretville",
                "gsm": "0612345678",
                "msisdn": "212612345678",
                "bank_id": "banksecret",
                "social_security": "sssecret",
                "ip_addr": "1-2-3-4",
                "action": "view",
                "items_count": 3,
                "cancelled_count": 1,
            },
        })
        self.assertTrue(ser.is_valid(), ser.errors)
        meta = ser.validated_data["metadata"]
        for key in ("mail", "e_mail", "whats_app", "street", "town",
                    "gsm", "msisdn", "bank_id", "social_security",
                    "ip_addr"):
            self.assertNotIn(key, meta, key)
        self.assertEqual(meta.get("action"), "view")
        self.assertEqual(meta.get("items_count"), 3)
        self.assertEqual(meta.get("cancelled_count"), 1)

    def test_path_separator_phone_and_at_dot_email(self):
        from menu.views import AnalyticsEventInputSerializer

        ser = AnalyticsEventInputSerializer(data={
            "event_type": "menu_view",
            "path": "/x/0612*34*56*78/y/john[at]example[dot]com"
                    "/menu/tagine",
        })
        self.assertTrue(ser.is_valid(), ser.errors)
        path = ser.validated_data["path"]
        self.assertNotIn("0612", path)
        self.assertNotIn("john", path)
        self.assertIn("/menu/tagine", path)


class CsvGuardTests(SimpleTestCase):
    def test_control_format_padding_and_trigger_spelling(self):
        from menu.views import _csv_safe

        for value in ("\x00=2+5", "\x1f=2+5", "\x7f=2+5",
                      "\u00ad=2+5", "\u034f=2+5", "\ufe0f=2+5",
                      "\u2064=2+5", "\u180b=2+5", "\ufff9=2+5",
                      "\u22122+5", "\ufe66SUM(A1)", "\ufe62" "2+5",
                      "\ufe63" "2+5", "\ufe6bSUM(A1)"):
            self.assertTrue(_csv_safe(value).startswith("\t"), repr(value))
        self.assertEqual(_csv_safe("tagine"), "tagine")
        self.assertEqual(_csv_safe("chez-hassan"), "chez-hassan")


class TokenRedactionTests(SimpleTestCase):
    def test_secret_assignment_respelling(self):
        from sales.redaction import redact_tokens, redact_tokens_in

        for text in (
            "password: hunter2secret",
            "otp: 123456",
            "api_key=sk1234567890",
            "Authorization: Basic dXNlcjpwYXNzd29yZA==",
            "bearer: abcdef123456",
            "reset token abcdef123456",
            "activation token abcdef123456",
        ):
            out = redact_tokens(text)
            for leaked in ("hunter2secret", "123456", "sk1234567890",
                           "dXNlcjpwYXNzd29yZA", "abcdef123456"):
                self.assertNotIn(leaked, out, text)
        self.assertEqual(redact_tokens("tenant chez-hassan page 2"),
                         "tenant chez-hassan page 2")

        out = redact_tokens_in({
            "auth": "abcdef123456",
            "bearer": "abcdef123456",
            "session": "abcdef123456",
            "pass_word": "hunter2secret",
            "authorization": "abcdef123456",
            "tenant_slug": "chez-hassan",
        })
        blob = repr(out)
        self.assertNotIn("abcdef123456", blob)
        self.assertNotIn("hunter2secret", blob)
        self.assertEqual(out["tenant_slug"], "chez-hassan")


class StaffPinSetStrictTests(SimpleTestCase):
    def test_numeric_pin_not_set(self):
        from accounts.models import User
        from accounts.views import OwnerStaffDeleteView

        owner = MagicMock()
        owner.is_authenticated = True
        owner.is_superuser = False
        owner.is_staff = False
        owner.is_platform_admin = False
        owner.tenant_id = 1
        owner.role = User.Roles.TENANT_OWNER
        owner.Roles = User.Roles
        staff_user = MagicMock()
        staff_user.id = 10
        staff_user.staff_pin_hash = "old-hash"
        factory = APIRequestFactory()
        view = OwnerStaffDeleteView.as_view()
        import accounts.models as _accts
        with patch.object(_accts.User, "objects") as obj_mock:
            obj_mock.filter.return_value.first.return_value = staff_user
            req = factory.patch("/api/owner/staff/10/",
                                {"pin": 2580}, format="json")
            req.user = owner
            req.tenant = SimpleNamespace(id=1, name="Demo")
            resp = view(req, staff_id=10)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "pin_invalid")
        self.assertEqual(staff_user.staff_pin_hash, "old-hash")
        staff_user.save.assert_not_called()
