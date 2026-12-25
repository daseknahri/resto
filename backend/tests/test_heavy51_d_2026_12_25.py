"""Kepoli heavy51 Track D security proof (25 Dec 2026).

Fresh lanes not covered heavy<=50: IPA/dotless-i/Cyrillic-te-en/
Armenian-o secret keys and passkey/seed_phrase/mnemonic/
master_key/recovery_key/hmac/digest key names; fat-arrow/
double-colon/unicode-arrow/entity/double-percent assignment
separators, backtick/paren values, XML CDATA, passphrase/
signature space forms; generic-scheme DSN userinfo (ftp/amqps/
mongodb+srv/postgres+psycopg/redis+tls/ldap/nats) and token-only
userinfo; angle-bracket <at>/<dot>, slug at-dot/at-TLD,
leading-zero entity, triple-percent, quoted-local, IP-literal
and unicode-domain emails, bidi/format-char email; plus/bang/
dollar/question/angle/bracket/brace/times/divide/section/
ellipsis/backslash phone separators and caret/plus letter-phones;
single-case long mixed tokens and semicolon/colon grouped
tokens; analytics passkey/seed metadata + angle-email/bang-phone
path; CSV invisible-padding (braille blank/hangul filler/tag)
formula cells. Pre-hijack session revocation epoch: design
carried from heavy46-50-D (cache-only sessions, migration
decision owed) -- not faked here. Wallet OFF; no money lane.
"""
from unittest.mock import MagicMock, patch
from urllib.parse import unquote

from django.test import RequestFactory, SimpleTestCase

SECRET = "s3cr3tZZZ111value"
SEP_PHONES = [
    "06+12+34+56+78",
    "06!12!34!56!78",
    "06$12$34$56$78",
    "06?12?34?56?78",
    "06<12<34<56<78",
    "06[12]34[56]78",
    "06{12}34{56}78",
    "06\u00d712\u00d734\u00d756\u00d778",  # multiplication sign
    "06\u00f712\u00f734\u00f756\u00f778",  # division sign
    "06\u00a712\u00a734\u00a756\u00a778",  # section sign
    "06\u202612\u202634\u202656\u202678",  # ellipsis
    "06\\12\\34\\56\\78",
]
LETTER_PHONES = [
    "06a^12b^34c^56d^78",
    "06a+12b+34c+56d+78",
    "06a!12b!34c!56d!78",
]


class KeyRespellingTests(SimpleTestCase):
    def test_ipa_dotless_cyrillic_armenian_and_new_secret_keys(self):
        from config.logging_utils import redact_query_string
        from config.sentry import _is_sensitive_key, _scrub_value
        from sales.redaction import redact_tokens_in

        keys = [
            "p\u0131n", "ap\u0131_key", "s\u0259cret", "tok\u0259n",
            "p\u0251ssword",
            "s\u025bcret", "t\u0254ken", "ph\u0254ne",
            "\u0442oken", "secre\u0442", "pho\u043de",
            "t\u0585ken", "passw\u0585rd", "ph\u0585ne",
            "passkey", "seed_phrase", "mnemonic", "master_key",
            "recovery_key", "hmac", "digest",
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
    def test_new_names_and_separator_forms(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for text in (
                f"passkey={SECRET}",
                f"seed_phrase={SECRET}",
                f"mnemonic={SECRET}",
                f"master_key={SECRET}",
                f"recovery_key={SECRET}",
                f"hmac={SECRET}",
                f"digest={SECRET}",
                f"password=>{SECRET}",
                f"password::{SECRET}",
                f"password\u2192{SECRET}",
                f"password&#61;{SECRET}",
                f"password&#x3d;{SECRET}",
                f"password&equals;{SECRET}",
                f"token%253D{SECRET}",
                f"pass%2577ord={SECRET}",
                f"password=`{SECRET}`",
                f"password=({SECRET})",
                f"<password><![CDATA[{SECRET}]]></password>",
                f"Passphrase {SECRET}xyz9",
                f"Signature {SECRET}xyz9"):
            with self.subTest(text=text):
                self.assertNotIn("ZZZ111", _scrub_text(text))
                self.assertNotIn("ZZZ111", redact_tokens(text))
        # Prose stays readable.
        self.assertIn("signature dish",
                      _scrub_text("signature dish of the day"))
        self.assertIn("passkey login",
                      _scrub_text("passkey login is enabled"))


class DsnUserinfoTests(SimpleTestCase):
    def test_generic_scheme_and_token_only_userinfo(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for text in (
                f"ftp://user:{SECRET}@host/x",
                f"amqps://user:{SECRET}@mq/vhost",
                f"mongodb+srv://user:{SECRET}@cluster/db",
                f"postgres+psycopg://user:{SECRET}@db/app",
                f"redis+tls://user:{SECRET}@cache/0",
                f"ldap://cn=admin:{SECRET}@dir/x",
                f"nats://user:{SECRET}@nats:4222",
                f"https://{SECRET}@host/x"):
            with self.subTest(text=text):
                self.assertNotIn("ZZZ111", _scrub_text(text))
                self.assertNotIn("ZZZ111", redact_tokens(text))
        # Benign URL host/path stays readable (an @ path segment
        # was already segment-redacted before this round).
        self.assertIn("example.com/menu",
                      _scrub_text("see https://example.com/menu"))


class EmailRespellingTests(SimpleTestCase):
    EMAILS = [
        "alice<at>example<dot>com",
        "alice-at-example-dot-com",
        "alice_at_example_dot_com",
        "alice-at-example-com",
        "alice&#064;example.com",
        "alice&#x0040;example.com",
        "alice%252540example.com",
        '"alice smith"@example.com',
        "alice@[192.168.1.1]",
        "alice@ex\u00e4mple.com",
        "alice\u202e@example.com",
        "alice\u2064@example.com",
        "alice\u200e@example.com",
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
        self.assertIn("meet-at-noon",
                      _scrub_text("meet-at-noon tomorrow"))
        self.assertIn("meet @ noon", _scrub_text("meet @ noon today"))

    def test_notification_email(self):
        from accounts.notifications import mask_recipient, scrub_pii_text

        for raw in self.EMAILS:
            with self.subTest(raw=raw):
                stored, _hash = mask_recipient(raw)
                self.assertNotIn("alice", stored)
                self.assertNotIn("alice", scrub_pii_text(f"mail {raw} now"))
        # Integrator list rule must not regress: each part masked.
        stored, _hash = mask_recipient(
            "boss@example.com, ops@example.org")
        self.assertIn("***@example.com", stored)
        self.assertIn("***@example.org", stored)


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


class LongTokenTests(SimpleTestCase):
    def test_single_case_and_grouped_tokens(self):
        from config.logging_utils import redact_path, redact_query_string
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for token in ("abcd1234efgh5678ijkl9012mnop3456",
                      "ABCD1234EFGH5678IJKL9012MNOP3456",
                      "abcd1234;efgh5678;ijkl9012;mnop3456",
                      "abcd1234:efgh5678:ijkl9012:mnop3456"):
            with self.subTest(token=token):
                self.assertNotIn(token, _scrub_text(f"failed {token} today"))
                self.assertNotIn("3456", _scrub_text(f"failed {token} today"))
                self.assertNotIn(token, redact_tokens(f"failed {token} today"))
                out = redact_query_string(f"ref={token}&lang=fr")
                self.assertNotIn("3456", unquote(out))
                self.assertIn("lang=fr", out)
                self.assertNotIn(token, redact_path(f"/x/{token}"))
        # Snake-case identifier and short SKU stay readable.
        self.assertIn(
            "customer_order_2026_12_25_created_at",
            _scrub_text("event customer_order_2026_12_25_created_at ok"))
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

    def test_passkey_and_respelled_values_dropped(self):
        body = self._call(
            "/order/chez-hassan?passkey=ZZZ111secret"
            "&seed_phrase=ZZZ111secret"
            "&ref=alice-at-example-dot-com"
            "&note=06!12!34!56!78&lang=fr")
        for leaked in ("ZZZ111", "alice", "3456"):
            self.assertNotIn(leaked, body)
        self.assertIn("lang=fr", body)
        self.assertIn("/order/chez-hassan", body)


class AnalyticsRespellingTests(SimpleTestCase):
    def test_passkey_seed_angle_email_bang_phone_dropped(self):
        from menu.views import AnalyticsEventInputSerializer

        ser = AnalyticsEventInputSerializer(data={
            "event_type": "menu_view",
            "source": "alice-at-example-dot-com",
            "path": "/menu/alice<at>example<dot>com/06!12!34!56!78",
            "metadata": {
                "passkey": "hunter2value",
                "seed_phrase": "hunter2value",
                "mnemonic": "hunter2value",
                "campaign": "alice-at-example-dot-com",
                "action": "view", "items_count": 3,
            },
        })
        self.assertTrue(ser.is_valid(), ser.errors)
        data = ser.validated_data
        self.assertEqual(data["source"], "")
        self.assertNotIn("3456", data["path"])
        self.assertNotIn("alice", data["path"])
        for key in ("passkey", "seed_phrase", "mnemonic", "campaign"):
            self.assertNotIn(key, data["metadata"])
        self.assertEqual(data["metadata"]["action"], "view")
        self.assertEqual(data["metadata"]["items_count"], 3)
        # Benign at-slug without a TLD tail stays.
        ser = AnalyticsEventInputSerializer(data={
            "event_type": "menu_view", "source": "meet-at-noon",
            "metadata": {"action": "view"}})
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertEqual(ser.validated_data["source"], "meet-at-noon")


class CsvPaddingTests(SimpleTestCase):
    def test_invisible_padding_formula_cells_prefixed(self):
        from menu.views import _csv_safe

        for value in ("\u2800=2+5", "\u3164=2+5", "\uffa0=2+5",
                      "\u115f=2+5", "\U000e0020=2+5", "\u206a=2+5",
                      "\u2800@SUM(A1:A9)"):
            with self.subTest(value=value):
                self.assertTrue(_csv_safe(value).startswith("\t"))
        self.assertEqual(_csv_safe("hello"), "hello")
        self.assertEqual(_csv_safe("\u2800hello"), "\u2800hello")
