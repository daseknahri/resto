"""Kepoli heavy48 Track D security proof (25 Dec 2026).

Fresh lanes not covered heavy<=47 / next68: unicode-fold secret
keys (fullwidth + Cyrillic homoglyph) in log query / Sentry /
sales dict / OG canonical, zero-width/fullwidth/homoglyph
free-text secret assignments (Sentry + sales, incl. sales quoted
value), email respellings (zero-width, &#64 without semicolon,
double-encoded %2540, word at/dot), grouped-hex tokens,
separator/zero-width letter-phones, benign-key (at)/(dot) email
+ embedded phone run in log query / OG, analytics separator
letter-phone + token-shaped slug, notification letter-phone /
fullwidth+hex-entity email / grouped wa.me, SMS provider echo
in fullwidth/superscript/zero-width-separator digits.
Pre-hijack session revocation epoch: design carried from
heavy46/47-D (cache-only sessions, migration decision owed) --
not faked here. Wallet OFF; no money lane touched.
"""
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

FW_PASSWORD = "ｐａｓｓｗｏｒｄ"  # fullwidth password
CYR_TOKEN = "tokеn"  # Cyrillic e
ZW = "\u200b"
GROUPED_HEX = "abcd1234-ef567890-abcd1234-ef567890-abcd1234ef"
SEP_LETTER_PHONE = "06a-12b-34c-56d-78"


class UnicodeFoldKeyTests(SimpleTestCase):
    def test_log_query_and_sentry_and_sales_keys(self):
        from config.logging_utils import redact_query_string
        from config.sentry import _is_sensitive_key, _scrub_value
        from sales.redaction import redact_tokens_in

        out = redact_query_string(
            f"{FW_PASSWORD}=ZZZ111secret&{CYR_TOKEN}=ZZZ111secret"
            "&lang=fr&page=2")
        self.assertNotIn("ZZZ111", out)
        self.assertIn("lang=fr", out)
        self.assertIn("page=2", out)
        for key in (FW_PASSWORD, CYR_TOKEN, "ｃustomerName",
                    "eｍail"):
            with self.subTest(key=key):
                self.assertTrue(_is_sensitive_key(key))
        blob = str(_scrub_value(None, {FW_PASSWORD: "ZZZ111secret"}))
        self.assertNotIn("ZZZ111", blob)
        blob = str(redact_tokens_in({CYR_TOKEN: "abcdefZZZ111secret"}))
        self.assertNotIn("ZZZ111", blob)
        # Benign keys stay readable.
        self.assertFalse(_is_sensitive_key("duration_ms"))
        self.assertFalse(_is_sensitive_key("status"))


class FreeTextAssignmentRespellingTests(SimpleTestCase):
    def test_zero_width_fullwidth_homoglyph_assignments(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for text in (f"pass{ZW}word=abcdefZZZ111secret",
                     f"{FW_PASSWORD}=abcdefZZZ111secret",
                     f"{CYR_TOKEN}=abcdefZZZ111secret",
                     f"otp{ZW}code=123456"):
            with self.subTest(text=text):
                self.assertNotIn("ZZZ111", _scrub_text(text))
                self.assertNotIn("ZZZ111", redact_tokens(text))
        self.assertNotIn("123456", _scrub_text(f"otp{ZW}code=123456"))
        self.assertNotIn("123456", redact_tokens(f"otp{ZW}code=123456"))

    def test_sales_quoted_value_after_equals(self):
        from sales.redaction import redact_tokens

        for text in ("secret = 'abcdefZZZ111secret'",
                     'password = "abcdefZZZ111secret"'):
            with self.subTest(text=text):
                self.assertNotIn("ZZZ111", redact_tokens(text))


class EmailRespellingTests(SimpleTestCase):
    def test_sentry_email_respellings(self):
        from config.sentry import _scrub_text

        for text in (f"alice{ZW}@example.com",
                     f"alice@example{ZW}.com",
                     "alice&#64example.com",
                     "alice%2540example.com",
                     "alice at example dot com"):
            with self.subTest(text=text):
                self.assertNotIn("alice", _scrub_text(f"failed {text}"))
        # Benign prose with at/dot words stays.
        self.assertIn("meet at noon", _scrub_text("meet at noon today"))


class GroupedHexLetterPhoneTests(SimpleTestCase):
    def test_sentry_sales_grouped_hex_and_sep_letter_phone(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for text in (f"failed {GROUPED_HEX} today",
                     "failed abcd1234 ef567890 abcd1234 ef567890 "
                     "abcd1234ef today"):
            with self.subTest(text=text):
                self.assertNotIn("abcd1234", _scrub_text(text))
                self.assertNotIn("abcd1234", redact_tokens(text))
        self.assertNotIn(SEP_LETTER_PHONE,
                         _scrub_text(f"call {SEP_LETTER_PHONE} now"))
        zw_phone = ZW.join(["06", "12", "34", "56", "78"])
        self.assertNotIn("12", _scrub_text(f"call {zw_phone} now")
                         .replace("call", "").replace("now", ""))
        # Benign short alphanumerics / dates stay readable.
        self.assertIn("abc123def456", _scrub_text("sku abc123def456 ok"))
        self.assertIn("2026-12-25", _scrub_text("on 2026-12-25 ok"))


class BenignValueRespellingTests(SimpleTestCase):
    def test_log_query_benign_key_values(self):
        from config.logging_utils import redact_path, redact_query_string

        out = redact_query_string(
            "utm_source=alice(at)example(dot)com"
            "&ref=alice%2540example.com"
            f"&campaign={SEP_LETTER_PHONE}"
            "&note=call0612345678now"
            f"&trace={GROUPED_HEX}"
            "&lang=fr&sku=abc123")
        for leaked in ("alice", "0612345678", SEP_LETTER_PHONE,
                       "abcd1234"):
            self.assertNotIn(leaked, out)
        self.assertIn("lang=fr", out)
        self.assertIn("sku=abc123", out)
        self.assertNotIn(SEP_LETTER_PHONE,
                         redact_path(f"/x/{SEP_LETTER_PHONE}"))
        self.assertIn("/order/chez-hassan",
                      redact_path("/order/chez-hassan"))


class OgUnicodeValueTests(SimpleTestCase):
    def _call(self, path_param):
        from accounts.og_views import OGView

        req = RequestFactory().get(
            "/api/og/", {"path": path_param}, HTTP_HOST="example.com")
        with patch("accounts.og_views.cache") as mock_cache:
            mock_cache.get.return_value = None
            mock_cache.set = MagicMock()
            resp = OGView.as_view()(req)
        return resp.content.decode()

    def test_unicode_keys_and_respelled_values_dropped(self):
        body = self._call(
            f"/order/chez-hassan?{FW_PASSWORD}=ZZZ111secret"
            f"&{CYR_TOKEN}=ZZZ111secret"
            "&utm_source=alice(at)example(dot)com"
            f"&campaign={SEP_LETTER_PHONE}&lang=fr")
        for leaked in ("ZZZ111", "alice", SEP_LETTER_PHONE):
            self.assertNotIn(leaked, body)
        self.assertIn("lang=fr", body)
        self.assertIn("/order/chez-hassan", body)


class AnalyticsRespellingTests(SimpleTestCase):
    def test_sep_letter_phone_and_token_slug_dropped(self):
        from menu.views import AnalyticsEventInputSerializer

        ser = AnalyticsEventInputSerializer(data={
            "event_type": "menu_view",
            "source": f"call-{SEP_LETTER_PHONE}",
            "category_slug": "abcd1234ef567890abcd1234",
            "path": f"/menu/call/{SEP_LETTER_PHONE}",
            "metadata": {
                "campaign": SEP_LETTER_PHONE,
                "action": "view", "items_count": 3,
            },
        })
        self.assertTrue(ser.is_valid(), ser.errors)
        data = ser.validated_data
        self.assertEqual(data["source"], "")
        self.assertEqual(data["category_slug"], "")
        self.assertNotIn(SEP_LETTER_PHONE, data["path"])
        self.assertNotIn("campaign", data["metadata"])
        self.assertEqual(data["metadata"]["action"], "view")
        self.assertEqual(data["metadata"]["items_count"], 3)


class NotificationRespellingTests(SimpleTestCase):
    def test_recipient_and_scrub_respellings(self):
        from accounts.notifications import mask_recipient, scrub_pii_text

        for raw in (SEP_LETTER_PHONE,
                    "alice＠example.com",
                    "alice&#x40;example.com",
                    "https://wa.me/212-612-345-678"):
            with self.subTest(raw=raw):
                stored, _hash = mask_recipient(raw)
                self.assertNotIn("alice", stored)
                self.assertNotIn("612", stored)
                self.assertNotIn(SEP_LETTER_PHONE, stored)
        for text in (f"call {SEP_LETTER_PHONE} now",
                     "mail alice＠example.com now",
                     "mail alice&#x40;example.com now",
                     f"call 06{ZW}12{ZW}34{ZW}56{ZW}78 now"):
            with self.subTest(text=text):
                out = scrub_pii_text(text)
                self.assertNotIn("alice", out)
                self.assertNotIn(SEP_LETTER_PHONE, out)
                self.assertNotIn("3456", out)
        # Operational labels stay verbatim.
        self.assertEqual(mask_recipient("driver:12"), ("driver:12", ""))


class SmsEchoRespellingTests(SimpleTestCase):
    def test_provider_echo_digit_respellings_scrubbed(self):
        from menu.sms import _scrub_phone

        phone = "+212612345678"
        for echo in ("０６１２３４５６７８",  # fullwidth national
                     "⁰⁶¹²³⁴⁵⁶⁷⁸",  # superscript national
                     f"06{ZW}12{ZW}34{ZW}56{ZW}78",
                     "②①②⑥①②③④⑤⑥⑦⑧"):  # circled intl
            with self.subTest(echo=echo):
                out = _scrub_phone(f"failed {echo} end", phone)
                self.assertNotIn(echo, out)
        # Benign text untouched.
        self.assertEqual(_scrub_phone("queued ok", phone), "queued ok")
