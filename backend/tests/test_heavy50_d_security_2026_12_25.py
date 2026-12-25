"""Kepoli heavy50 Track D security proof (25 Dec 2026).

Fresh lanes not covered heavy<=49 / next69-70: symbol-leet and
o-slash/ae-ligature secret keys + passphrase; prefixed/suffixed
compound assignments (github_token, token_value) and new
assignment names (signature/sig/passphrase/passcode/auth_code/
reset_code/mfa_code/session_key/jwt/totp) plus arrow/pipe/XML/
percent-encoded/unicode-escape assignment forms and Digest
response; non-http DSN userinfo (redis/amqp/postgres); named-
entity / at-plus-dotword / word-at-literal-dot / spaced-dot /
middot email respellings; caret/percent/ampersand/equals/at/
degree/unicode-dash phone separators and hash/space/dot
separator letter-phones; dotted/tilde long mixed tokens and
dotted grouped-hex; analytics passphrase metadata, caret phone
path segment and at-slug email source. Pre-hijack session
revocation epoch: design carried from heavy46-49-D (cache-only
sessions, migration decision owed) -- not faked here.
Wallet OFF; no money lane touched.
"""
from unittest.mock import MagicMock, patch
from urllib.parse import unquote

from django.test import RequestFactory, SimpleTestCase

SECRET = "abcdefZZZ111secret"
DOTTED_TOKEN = "AbCd1234.EfGh5678.IjKl9012MnOp3456"
SEP_PHONES = [
    "06^12^34^56^78",
    "06%12%34%56%78",
    "06&12&34&56&78",
    "06=12=34=56=78",
    "06@12@34@56@78",
    "06\u00b012\u00b034\u00b056\u00b078",  # degree
    "06\u221212\u221234\u221256\u221278",  # minus sign
    "06\u201012\u201034\u201056\u201078",  # hyphen
    "06\u201112\u201134\u201156\u201178",  # non-breaking hyphen
]
LETTER_PHONES = [
    "06a#12b#34c#56d#78",
    "06a 12b 34c 56d 78",
    "06a.12b.34c.56d.78",
]


class KeyRespellingTests(SimpleTestCase):
    def test_symbol_leet_ligature_passphrase_keys(self):
        from config.logging_utils import redact_query_string
        from config.sentry import _is_sensitive_key, _scrub_value
        from sales.redaction import redact_tokens_in

        keys = [
            "p@ssword", "pa$$word", "$ecret", "@pi_key",
            "passw\u00f8rd", "t\u00f8ken", "ph\u00f8ne",
            "em\u00e6il", "passphrase", "jwt",
        ]
        for key in keys:
            with self.subTest(key=key):
                self.assertTrue(_is_sensitive_key(key))
                out = redact_query_string(f"{key}={SECRET}&lang=fr")
                self.assertNotIn("ZZZ111", unquote(out))
                self.assertIn("lang=fr", out)
                blob = str(_scrub_value(None, {key: SECRET}))
                self.assertNotIn("ZZZ111", blob)
                blob = str(redact_tokens_in({key: SECRET}))
                self.assertNotIn("ZZZ111", blob)
        self.assertFalse(_is_sensitive_key("duration_ms"))
        self.assertFalse(_is_sensitive_key("status"))


class AssignmentDoorTests(SimpleTestCase):
    def test_compound_and_new_assignment_names(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for text in (
                f"github_token={SECRET}",
                f"db_password={SECRET}",
                f"xsrf_token={SECRET}",
                f"token_value={SECRET}",
                f"signature={SECRET}",
                f"sig={SECRET}xyz",
                f"passphrase={SECRET}",
                f"passcode={SECRET}",
                f"auth_code={SECRET}",
                f"reset_code={SECRET}",
                f"mfa_code={SECRET}",
                f"session_key={SECRET}",
                f"jwt={SECRET}",
                f"totp={SECRET}"):
            with self.subTest(text=text):
                self.assertNotIn("ZZZ111", _scrub_text(text))
                self.assertNotIn("ZZZ111", redact_tokens(text))

    def test_assignment_forms_and_dsn_userinfo(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for text in (
                f"password->{SECRET}",
                f"password|{SECRET}",
                f"<password>{SECRET}</password>",
                f"token%3D{SECRET}",
                f"pass%77ord={SECRET}",
                f"pass\\u0077ord={SECRET}",
                f"Authorization: Digest response={SECRET}",
                f"redis://user:{SECRET}@cache:6379/0",
                f"amqp://user:{SECRET}@mq/vhost",
                f"postgres://user:{SECRET}@db.internal/app"):
            with self.subTest(text=text):
                self.assertNotIn("ZZZ111", _scrub_text(text))
                self.assertNotIn("ZZZ111", redact_tokens(text))
        # Prose stays readable.
        self.assertIn("signature dish",
                      _scrub_text("signature dish of the day"))
        self.assertIn("code review", _scrub_text("code review at noon"))


class EmailRespellingTests(SimpleTestCase):
    EMAILS = [
        "alice&commat;example&period;com",
        "alice@example(dot)com",
        "alice@example[dot]com",
        "alice at example.com",
        "alice@example dot com",
        "alice@example .com",
        "alice@ example.com",
        "alice@example\u00b7com",
        "alice@example\u2022com",
        "alice\\u0040example.com",
    ]

    def test_sentry_and_log_value_email(self):
        from config.logging_utils import redact_query_string
        from config.sentry import _scrub_text

        for text in self.EMAILS:
            with self.subTest(text=text):
                self.assertNotIn("alice", _scrub_text(f"failed {text}"))
                out = redact_query_string(f"ref={text}&lang=fr")
                self.assertNotIn("alice", unquote(out))
                self.assertIn("lang=fr", out)
        self.assertIn("meet @ noon", _scrub_text("meet @ noon today"))
        self.assertIn("meet at noon",
                      _scrub_text("meet at noon. Tomorrow we ship"))

    def test_notification_email(self):
        from accounts.notifications import mask_recipient, scrub_pii_text

        for raw in self.EMAILS:
            with self.subTest(raw=raw):
                stored, _hash = mask_recipient(raw)
                self.assertNotIn("alice", stored)
                self.assertNotIn("alice", scrub_pii_text(f"mail {raw} now"))


class PhoneSeparatorTests(SimpleTestCase):
    def test_separator_phones_everywhere(self):
        from accounts.notifications import mask_recipient, scrub_pii_text
        from config.logging_utils import redact_path, redact_query_string
        from config.sentry import _scrub_text
        from menu.sms import _scrub_phone

        for phone in SEP_PHONES + LETTER_PHONES:
            with self.subTest(phone=phone):
                self.assertNotIn(phone, _scrub_text(f"call {phone} now"))
                self.assertNotIn("3456", _scrub_text(f"call {phone} now"))
                stored, _hash = mask_recipient(phone)
                self.assertNotIn("3456", stored)
                self.assertNotIn(phone, scrub_pii_text(f"call {phone}"))
                out = redact_query_string(
                    f"ref={phone.replace('%', '%25')}&lang=fr")
                self.assertNotIn("3456", unquote(out))
                self.assertIn("lang=fr", out)
                self.assertNotIn(phone, redact_path(f"/x/{phone}"))
        for phone in SEP_PHONES:
            with self.subTest(sms=phone):
                out = _scrub_phone(f"failed {phone} end", "+212612345678")
                self.assertNotIn(phone, out)
                self.assertNotIn("3456", out)
        self.assertIn("2026-12-25", _scrub_text("on 2026-12-25 ok"))


class DottedTokenTests(SimpleTestCase):
    def test_dotted_tilde_tokens_and_grouped_hex(self):
        from config.logging_utils import redact_path, redact_query_string
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for token in (DOTTED_TOKEN,
                      "abcd1234.ef567890.abcd1234.ef567890",
                      "AbCdEfGh12345678~IjKlMnOp87654321"):
            with self.subTest(token=token):
                self.assertNotIn(token, _scrub_text(f"failed {token} today"))
                self.assertNotIn(token, redact_tokens(f"failed {token} today"))
                out = redact_query_string(f"ref={token}&lang=fr&sku=abc123")
                self.assertNotIn(token.split(".")[0], unquote(out))
                self.assertIn("lang=fr", out)
                self.assertNotIn(token, redact_path(f"/x/{token}"))
        self.assertIn("1.2.3", _scrub_text("version 1.2.3 released"))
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

    def test_passphrase_and_respelled_values_dropped(self):
        body = self._call(
            "/order/chez-hassan?passphrase=ZZZ111secret"
            "&ref=alice@example(dot)com"
            f"&campaign={DOTTED_TOKEN}"
            "&note=06%5E12%5E34%5E56%5E78&lang=fr")
        for leaked in ("ZZZ111", "alice", DOTTED_TOKEN, "3456"):
            self.assertNotIn(leaked, body)
        self.assertIn("lang=fr", body)
        self.assertIn("/order/chez-hassan", body)


class AnalyticsRespellingTests(SimpleTestCase):
    def test_passphrase_caret_phone_at_slug_dropped(self):
        from menu.views import AnalyticsEventInputSerializer

        ser = AnalyticsEventInputSerializer(data={
            "event_type": "menu_view",
            "source": "alice-at-example-com",
            "path": "/menu/06^12^34^56^78/alice-at-example-com",
            "metadata": {
                "passphrase": "hunter2value",
                "campaign": "alice-at-example-com",
                "action": "view", "items_count": 3,
            },
        })
        self.assertTrue(ser.is_valid(), ser.errors)
        data = ser.validated_data
        self.assertEqual(data["source"], "")
        self.assertNotIn("3456", data["path"])
        self.assertNotIn("alice", data["path"])
        for key in ("passphrase", "campaign"):
            self.assertNotIn(key, data["metadata"])
        self.assertEqual(data["metadata"]["action"], "view")
        self.assertEqual(data["metadata"]["items_count"], 3)
        # Benign at-slug without a TLD tail stays.
        ser = AnalyticsEventInputSerializer(data={
            "event_type": "menu_view", "source": "meet-at-noon",
            "metadata": {"action": "view"}})
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertEqual(ser.validated_data["source"], "meet-at-noon")
