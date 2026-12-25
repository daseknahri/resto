"""Kepoli heavy49 Track D security proof (25 Dec 2026).

Fresh lanes not covered heavy<=48 / next69: uppercase/Greek
homoglyph, accented/combining, small-caps and leet secret keys
(log query / Sentry / sales dict / OG / analytics metadata),
session_id/sessionid/cookie/set-cookie/csrfmiddlewaretoken/
id_token/secret_access_key assignments + space/is assignment
forms (Sentry + sales), spaced-@ / ideographic-dot / brace
{at}{dot} email respellings, word-form email in notifications,
hash/en-dash/bullet/middot/apostrophe phone separators,
standalone long mixed-alphanumeric (base64-shaped) tokens in
free text + benign-key values, analytics brace/word email and
en-dash phone path segments, notification reference scrubbing,
SMS subscript/double-struck + hash/en-dash provider echoes.
Pre-hijack session revocation epoch: design carried from
heavy46/47/48-D (cache-only sessions, migration decision owed)
-- not faked here. Wallet OFF; no money lane touched.
"""
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

SECRET = "abcdefZZZ111secret"
LONG_TOKEN = "AbCdEfGh12345678IjKlMnOp87654321"
SEP_PHONES = [
    "06#12#34#56#78",
    "06\u201312\u201334\u201356\u201378",  # en dash
    "06\u202212\u202234\u202256\u202278",  # bullet
    "06\u00b712\u00b734\u00b756\u00b778",  # middot
    "06'12'34'56'78",
]


class FoldKeyRespellingTests(SimpleTestCase):
    def test_homoglyph_accent_smallcaps_leet_keys(self):
        from config.logging_utils import redact_query_string
        from config.sentry import _is_sensitive_key, _scrub_value
        from sales.redaction import redact_tokens_in

        keys = [
            "P\u0410SSWORD",  # Cyrillic capital A
            "TOK\u0415N",  # Cyrillic capital Ie
            "\u03c4oken",  # Greek tau
            "s\u03b5cret",  # Greek epsilon
            "p\u03b9n",  # Greek iota
            "api_\u03baey",  # Greek kappa
            "p\u00e4ssword",  # accented a
            "passwo\u0301rd",  # combining acute
            "\u1d18\u1d00ss\u1d21\u1d0f\u0280\u1d30",  # small caps
            "passw0rd",  # leet
            "t0ken",
            "s3cret",
            "ph0ne",
        ]
        for key in keys:
            with self.subTest(key=key):
                self.assertTrue(_is_sensitive_key(key))
                out = redact_query_string(f"{key}={SECRET}&lang=fr")
                self.assertNotIn("ZZZ111", out)
                self.assertIn("lang=fr", out)
                blob = str(_scrub_value(None, {key: SECRET}))
                self.assertNotIn("ZZZ111", blob)
                blob = str(redact_tokens_in({key: SECRET}))
                self.assertNotIn("ZZZ111", blob)
        # Benign keys stay readable.
        self.assertFalse(_is_sensitive_key("duration_ms"))
        self.assertFalse(_is_sensitive_key("status"))
        self.assertFalse(_is_sensitive_key("h0st2"))


class AssignmentDoorTests(SimpleTestCase):
    def test_session_cookie_csrf_assignments(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for text in (
                f"session_id={SECRET}xyz",
                f"sessionid={SECRET}xyz",
                f"Cookie: {SECRET}xyz",
                f"Set-Cookie: sid={SECRET}xyz",
                f"csrfmiddlewaretoken={SECRET}xyz",
                f"id_token={SECRET}xyz",
                f"secret_access_key={SECRET}xyz",
                f"passw0rd={SECRET}",
                f"P\u0410SSWORD={SECRET}",
                f"p\u00e4ssword={SECRET}"):
            with self.subTest(text=text):
                self.assertNotIn("ZZZ111", _scrub_text(text))
                self.assertNotIn("ZZZ111", redact_tokens(text))

    def test_space_and_is_assignment_forms(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for text in (f"token {SECRET}9",
                     f"password is {SECRET}",
                     f"secret - {SECRET}",
                     "otp is 123456"):
            with self.subTest(text=text):
                self.assertNotIn("ZZZ111", _scrub_text(text))
                self.assertNotIn("ZZZ111", redact_tokens(text))
        self.assertNotIn("123456", _scrub_text("otp is 123456"))
        # Prose without a token-shaped value stays readable.
        self.assertIn("token expired", _scrub_text("token expired today"))
        self.assertIn("password is required",
                      _scrub_text("password is required"))


class EmailRespellingTests(SimpleTestCase):
    def test_sentry_spaced_ideographic_brace_email(self):
        from config.sentry import _scrub_text

        for text in ("alice @ example.com",
                     "alice @ example . com",
                     "alice@example\u3002com",
                     "alice{at}example{dot}com"):
            with self.subTest(text=text):
                self.assertNotIn("alice", _scrub_text(f"failed {text}"))
        self.assertIn("meet @ noon", _scrub_text("meet @ noon today"))

    def test_notification_word_spaced_brace_email(self):
        from accounts.notifications import mask_recipient, scrub_pii_text

        for raw in ("alice at example dot com",
                    "alice @ example.com",
                    "alice{at}example{dot}com",
                    "alice@example\u3002com"):
            with self.subTest(raw=raw):
                stored, _hash = mask_recipient(raw)
                self.assertNotIn("alice", stored)
                out = scrub_pii_text(f"mail {raw} now")
                self.assertNotIn("alice", out)


class PhoneSeparatorTests(SimpleTestCase):
    def test_separator_phones_everywhere(self):
        from accounts.notifications import mask_recipient, scrub_pii_text
        from config.logging_utils import redact_path, redact_query_string
        from config.sentry import _scrub_text

        for phone in SEP_PHONES:
            with self.subTest(phone=phone):
                self.assertNotIn(phone, _scrub_text(f"call {phone} now"))
                stored, _hash = mask_recipient(phone)
                self.assertNotIn("3456", stored)
                self.assertNotIn(phone, scrub_pii_text(f"call {phone}"))
                out = redact_query_string(f"ref={phone}&lang=fr")
                self.assertNotIn("3456", out)
                self.assertIn("lang=fr", out)
                self.assertNotIn(phone, redact_path(f"/x/{phone}"))
        self.assertIn("2026-12-25", _scrub_text("on 2026-12-25 ok"))


class LongMixedTokenTests(SimpleTestCase):
    def test_long_mixed_token_free_text_and_value(self):
        from config.logging_utils import redact_query_string
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for text in (f"failed {LONG_TOKEN} today",
                     f"failed {LONG_TOKEN}+/ab== today"):
            with self.subTest(text=text):
                self.assertNotIn(LONG_TOKEN, _scrub_text(text))
                self.assertNotIn(LONG_TOKEN, redact_tokens(text))
        out = redact_query_string(f"ref={LONG_TOKEN}&lang=fr&sku=abc123")
        self.assertNotIn(LONG_TOKEN, out)
        self.assertIn("lang=fr", out)
        self.assertIn("sku=abc123", out)
        # Benign short alphanumerics stay readable.
        self.assertIn("abc123def456", _scrub_text("sku abc123def456 ok"))


class OgRespellingTests(SimpleTestCase):
    def _call(self, path_param):
        from accounts.og_views import OGView

        req = RequestFactory().get(
            "/api/og/", {"path": path_param}, HTTP_HOST="example.com")
        with patch("accounts.og_views.cache") as mock_cache:
            mock_cache.get.return_value = None
            mock_cache.set = MagicMock()
            resp = OGView.as_view()(req)
        return resp.content.decode()

    def test_leet_accent_keys_and_token_values_dropped(self):
        body = self._call(
            "/order/chez-hassan?passw0rd=ZZZ111secret"
            "&p\u00e4ssword=ZZZ111secret"
            f"&ref={LONG_TOKEN}"
            "&campaign=06%2312%2334%2356%2378&lang=fr")
        for leaked in ("ZZZ111", LONG_TOKEN, "3456"):
            self.assertNotIn(leaked, body)
        self.assertIn("lang=fr", body)
        self.assertIn("/order/chez-hassan", body)


class AnalyticsRespellingTests(SimpleTestCase):
    def test_leet_keys_and_respelled_segments_dropped(self):
        from menu.views import AnalyticsEventInputSerializer

        ser = AnalyticsEventInputSerializer(data={
            "event_type": "menu_view",
            "source": "alice-at-example-dot-com",
            "path": "/menu/alice{at}example{dot}com/"
                    "06\u201312\u201334\u201356\u201378",
            "metadata": {
                "passw0rd": "hunter2value",
                "t0ken": "hunter2value",
                "ph0ne": "0612345678",
                "campaign": "alice-at-example-dot-com",
                "action": "view", "items_count": 3,
            },
        })
        self.assertTrue(ser.is_valid(), ser.errors)
        data = ser.validated_data
        self.assertEqual(data["source"], "")
        self.assertNotIn("alice", data["path"])
        self.assertNotIn("3456", data["path"])
        for key in ("passw0rd", "t0ken", "ph0ne", "campaign"):
            self.assertNotIn(key, data["metadata"])
        self.assertEqual(data["metadata"]["action"], "view")
        self.assertEqual(data["metadata"]["items_count"], 3)


class NotificationReferenceTests(SimpleTestCase):
    def test_reference_scrubbed_operational_kept(self):
        from accounts.notifications import record_notification

        with patch("accounts.models.NotificationLog") as mock_log:
            record_notification(
                channel="sms", event="order.ready", status="sent",
                recipient="driver:12", detail="ok",
                reference="call 0612345678 alice@example.com",
                tenant_id=5)
            kwargs = mock_log.objects.create.call_args.kwargs
        self.assertNotIn("0612345678", kwargs["reference"])
        self.assertNotIn("alice", kwargs["reference"])
        with patch("accounts.models.NotificationLog") as mock_log:
            record_notification(
                channel="sms", event="order.ready", status="sent",
                recipient="driver:12", detail="ok",
                reference="ride:123:tip", tenant_id=5)
            kwargs = mock_log.objects.create.call_args.kwargs
        self.assertEqual(kwargs["reference"], "ride:123:tip")


class SmsEchoRespellingTests(SimpleTestCase):
    def test_provider_echo_respellings_scrubbed(self):
        from menu.sms import _scrub_phone

        phone = "+212612345678"
        echoes = [
            "06#12#34#56#78",
            "06\u201312\u201334\u201356\u201378",
            # subscript national digits
            "\u2080\u2086\u2081\u2082\u2083\u2084\u2085\u2086\u2087\u2088",
            # double-struck national digits
            "\U0001d7d8\U0001d7de\U0001d7d9\U0001d7da\U0001d7db"
            "\U0001d7dc\U0001d7dd\U0001d7de\U0001d7df\U0001d7e0",
        ]
        for echo in echoes:
            with self.subTest(echo=echo):
                out = _scrub_phone(f"failed {echo} end", phone)
                self.assertNotIn(echo, out)
                self.assertNotIn("3456", out)
        self.assertEqual(_scrub_phone("queued ok", phone), "queued ok")
