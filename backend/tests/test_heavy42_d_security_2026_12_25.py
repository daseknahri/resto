"""Kepoli heavy42 Track D: security/privacy fresh variants.

Base heavy41 integrate 7e674eac. Auth/analytics/layout strict text
lanes left stock in heavy41-B, plus Sentry/log/notification/SMS/
analytics/CSV/token-redaction respellings not covered in heavy41-D.
"""
from django.test import SimpleTestCase

TOKEN = "AbC123xYz987QwErTy456UiOp789AsDf"


class StrictTextLaneTests(SimpleTestCase):
    def test_auth_numeric_text_refused(self):
        from accounts.serializers import (
            ActivationSerializer, LoginSerializer,
            PasswordResetConfirmSerializer, PasswordResetRequestSerializer,
        )
        cases = [
            (LoginSerializer, {"identifier": 612345678, "password": "secret123"}),
            (LoginSerializer, {"identifier": "owner", "password": 12345678}),
            (LoginSerializer, {"identifier": True, "password": "secret123"}),
            (PasswordResetRequestSerializer, {"identifier": 612345678}),
            (ActivationSerializer, {"token": 12345678, "password": "secret123x"}),
            (ActivationSerializer, {"token": "abc", "password": 12345678}),
            (PasswordResetConfirmSerializer, {"token": 12345678, "password": "secret123x"}),
            (PasswordResetConfirmSerializer, {"token": "abc", "password": 12345678}),
        ]
        for cls, data in cases:
            ser = cls(data=data)
            self.assertFalse(ser.is_valid(), (cls.__name__, data))

    def test_analytics_and_layout_numeric_text_refused(self):
        from menu.views import AnalyticsEventInputSerializer
        from tenancy.serializers import ProfileSerializer

        ser = AnalyticsEventInputSerializer(data={
            "event_type": "menu_view", "path": 612345678,
            "source": 123, "session_id": 612345678,
            "category_slug": 123, "dish_slug": 456,
        })
        self.assertFalse(ser.is_valid())
        for field in ("path", "source", "session_id",
                      "category_slug", "dish_slug"):
            self.assertIn(field, ser.errors, field)

        ok = AnalyticsEventInputSerializer(data={
            "event_type": "menu_view", "path": "/menu/tagine",
            "source": "web", "session_id": "abc123",
        })
        self.assertTrue(ok.is_valid(), ok.errors)

        field = ProfileSerializer().fields["menu_card_layout"]
        with self.assertRaises(Exception):
            field.run_validation(123)
        self.assertEqual(field.run_validation("card"), "card")


class SentryScrubTests(SimpleTestCase):
    def test_dotted_space_camel_and_identity_keys(self):
        from config.sentry import scrub_sentry_event

        extra = {
            "customer.name": "John Smith",
            "customer name": "John Smith",
            "username": "john.smith",
            "account_id": "ACC-SECRET",
            "wallet_id": "WAL-SECRET",
            "voucher_code": "VOU-SECRET",
            "device_id": "DEV-SECRET",
            "owner_email2": "x",
            "requestUrl": f"https://x.example/api/track/{TOKEN}/",
            "callbackUrl": f"https://x.example/api/track/{TOKEN}/",
            "queryString": "phone=0612345678&page=2",
            "tenant_slug": "chez-hassan",
            "page": 2,
        }
        out = scrub_sentry_event({"extra": extra})["extra"]
        blob = repr(out)
        self.assertNotIn("John Smith", blob)
        self.assertNotIn("john.smith", blob)
        self.assertNotIn("ACC-SECRET", blob)
        self.assertNotIn("WAL-SECRET", blob)
        self.assertNotIn("VOU-SECRET", blob)
        self.assertNotIn("DEV-SECRET", blob)
        self.assertNotIn(TOKEN, blob)
        self.assertNotIn("0612345678", blob)
        self.assertIn("page=2", out["queryString"])
        self.assertEqual(out["tenant_slug"], "chez-hassan")
        self.assertEqual(out["page"], 2)

    def test_pii_dict_keys_bytes_and_decimal_scrubbed(self):
        from decimal import Decimal

        from config.sentry import scrub_sentry_event

        event = {"extra": {
            "john@example.com": "x",
            "+212612345678": "y",
            "blob": b"mail john@example.com",
            "amount_ref": Decimal("612345678"),
            "count": 42,
        }}
        blob = repr(scrub_sentry_event(event))
        self.assertNotIn("john@example.com", blob)
        self.assertNotIn("612345678", blob)
        self.assertIn("'count': 42", blob)

    def test_bearer_jwt_and_phone_email_respelling_text(self):
        from config.sentry import scrub_sentry_event

        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.signaturepart123"
        for text in (
            f"Authorization: Bearer {TOKEN}",
            f"jwt {jwt} end",
            "call 06,12,34,56,78 now",
            "call 06:12:34:56:78 now",
            "mail john[at]example.com now",
            "mail john(at)example.com now",
        ):
            out = scrub_sentry_event({"message": text})["message"]
            self.assertNotIn(TOKEN, out, text)
            self.assertNotIn(jwt, out, text)
            self.assertNotIn("john", out, text)
            digits = "".join(c for c in out if c.isdigit())
            self.assertNotIn("0612345678", digits, text)
        out = scrub_sentry_event({"message": "order 42 ready"})
        self.assertEqual(out["message"], "order 42 ready")


class LogRedactionTests(SimpleTestCase):
    def test_query_identity_markers_and_semicolon_join(self):
        from config.logging_utils import redact_query_string

        for key in ("username", "user_id", "owner", "client", "member",
                    "employee", "visitor", "geo", "city", "ip"):
            out = redact_query_string(f"{key}=SECRETVALUE&page=2")
            self.assertNotIn("SECRETVALUE", out, key)
            self.assertIn("page=2", out, key)
        out = redact_query_string("page=2;phone=0612345678")
        self.assertNotIn("0612345678", out)
        self.assertEqual(
            redact_query_string("page=2&sort=price"), "page=2&sort=price")

    def test_activate_reset_token_paths_redacted(self):
        from config.logging_utils import redact_path, redact_url

        for path in (f"/activate/{TOKEN}", f"/reset-password/{TOKEN}",
                     f"activate/{TOKEN}"):
            self.assertNotIn(TOKEN, redact_path(path), path)
        self.assertNotIn(
            TOKEN, redact_url(f"https://x.example/activate/{TOKEN}?page=2"))
        self.assertEqual(redact_path("/menu/tagine"), "/menu/tagine")


class NotificationRecipientTests(SimpleTestCase):
    def test_comma_colon_name_phone_and_wa_link_masked(self):
        from accounts.notifications import mask_recipient

        for raw in ("06,12,34,56,78", "06:12:34:56:78",
                    "John Smith 0612345678",
                    "0612345678 (John Smith)",
                    "https://wa.me/212612345678",
                    "wa.me/212612345678"):
            stored, hashed = mask_recipient(raw)
            self.assertNotIn("John", stored, raw)
            self.assertNotIn(
                "612345678",
                "".join(c for c in stored if c.isdigit()), raw)
            self.assertTrue(hashed, raw)
        self.assertEqual(mask_recipient("driver:12"), ("driver:12", ""))
        self.assertEqual(mask_recipient("3/5 subs"), ("3/5 subs", ""))

    def test_scrub_pii_text_respelling(self):
        from accounts.notifications import scrub_pii_text

        for text in ("call 06,12,34,56,78 end",
                     "call 06:12:34:56:78 end",
                     "mail john[at]example.com end"):
            out = scrub_pii_text(text)
            self.assertNotIn(
                "0612345678", "".join(c for c in out if c.isdigit()), text)
            self.assertNotIn("john", out, text)


class SmsEchoScrubTests(SimpleTestCase):
    def test_provider_echo_separator_respelling(self):
        from menu.sms import _scrub_phone

        for echo in ("06,12,34,56,78", "06:12:34:56:78",
                     "06;12;34;56;78", "06_12_34_56_78"):
            out = _scrub_phone(f"The To number {echo} is invalid",
                               "+212612345678")
            digits = "".join(c for c in out if c.isdigit())
            self.assertNotIn("612345678", digits, echo)
            self.assertNotIn("0612345678", digits, echo)


class AnalyticsScrubTests(SimpleTestCase):
    def _ser(self):
        from menu.views import AnalyticsEventInputSerializer
        return AnalyticsEventInputSerializer()

    def test_path_comma_colon_phone_and_at_email_dropped(self):
        ser = self._ser()
        for path in ("/x/06,12,34,56,78", "/x/06:12:34:56:78",
                     "/x/john[at]example.com", "/x/john(at)example.com"):
            out = ser.validate_path(path)
            self.assertNotIn("example.com", out, path)
            self.assertNotIn(
                "0612345678", "".join(c for c in out if c.isdigit()), path)
        self.assertEqual(ser.validate_path("/menu/tagine"), "/menu/tagine")

    def test_metadata_identity_keys_dropped(self):
        ser = self._ser()
        out = ser.validate_metadata({
            "location": "ain-sebaa", "promo": "P123", "owner_id": 7,
            "client_id": 8, "member_id": 9, "employee_id": 10,
            "visitor_id": "v1", "geo": "tanger", "city": "tanger",
            "order_id": 12345, "action": "cart_open", "items_count": 3,
        })
        self.assertEqual(out, {"action": "cart_open", "items_count": 3})


class CsvSafeTests(SimpleTestCase):
    def test_bidi_format_padding_and_fullwidth_trigger(self):
        from menu.views import _csv_safe

        for value in ("\u2060=2+5", "\u200e=2+5", "\u200f@SUM(A1)",
                      "\u061c=2+5", "\u202a=2+5", "\uff1d2+5",
                      "\uff20SUM(A1)"):
            self.assertTrue(_csv_safe(value).startswith("\t"), repr(value))
        self.assertEqual(_csv_safe("John"), "John")


class TokenRedactionTests(SimpleTestCase):
    def test_redact_tokens_respelling(self):
        from sales.redaction import redact_tokens, redact_tokens_in

        upper_hex = "ABCDEF0123456789ABCDEF0123456789ABCDEF01"
        for text in (
            f"token {upper_hex} end",
            f"Authorization: Bearer {TOKEN}",
            f'"token": "{TOKEN}"',
            f"token : {TOKEN}",
            f"token%3A{TOKEN}",
            f"/activate/{TOKEN}.sigpart123",
        ):
            out = redact_tokens(text)
            self.assertNotIn(upper_hex, out, text)
            self.assertNotIn(TOKEN, out, text)
        meta = redact_tokens_in({
            "activation_token": "abc123def456abc123def456",
            "password": "hunter2secret",
            "tenant_slug": "chez-hassan",
            "nested": {"reset_token": "abc123def456abc123def456"},
        })
        blob = repr(meta)
        self.assertNotIn("abc123def456abc123def456", blob)
        self.assertNotIn("hunter2secret", blob)
        self.assertIn("chez-hassan", blob)
        self.assertEqual(redact_tokens("order 42 ready"), "order 42 ready")
