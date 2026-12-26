"""Kepoli heavy58 Track D security proof (26 Dec 2026).

Fresh gap, not repeating heavy49-57-D: fiscal / banking /
identity-document PII names -- ssn, tax/vat/ice/cnss/patente/
rc (Morocco fiscal ids), swift/bic/routing/sort_code (bank
rails), imsi/mac (device ids beside imei), puk, maiden,
birthplace, security answer/question, and the plural
backup_codes / recovery_code -- were in NO key judge: they
rode verbatim in the log query, Sentry dict + free-text
assignments/XML/space forms, the sales dict + free text, and
the public-cached OG canonical, while their siblings
(iban/rib/cin/passport/imei/backup_code) were scrubbed
everywhere. Part-guarded so price/service/taxi/machine/
bicycle/swiftly stay readable. Pre-hijack session-epoch +
MFA stamp max-age: design carried, not faked. Wallet OFF.
"""
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

FISCAL_KEYS = (
    "ssn", "tax", "tax_id", "tax_number", "taxId", "vat",
    "vat_number", "vatNumber", "ice", "ice_number", "iceNumber",
    "cnss", "cnss_number", "patente", "rc_number", "swift",
    "swift_code", "swiftCode", "bic", "bic_code", "routing",
    "routing_number", "routingNumber", "sort_code", "sortCode",
    "imsi", "mac", "mac_address", "macAddress", "puk",
    "puk_code", "maiden", "maiden_name", "maidenName",
    "birthplace", "security_answer", "securityAnswer",
    "security_question", "backup_codes", "backupCodes",
    "recovery_code", "recoveryCode",
    # homoglyph respellings fold onto the same names
    "t\u0430x_id", "\u0456ce_number", "\u0455sn", "sw\u0456ft",
    "\u0441nss", "m\u0430iden", "b\u0456rthplace",
    "secur\u0456ty_answer", "backu\u0440_codes",
    "s\u043ert_code", "rec\u043every_code",
)
ASSIGN_NAMES = (
    "ssn", "tax_id", "vat_number", "ice_number", "cnss",
    "patente", "rc_number", "swift_code", "bic", "routing_number",
    "sort_code", "imsi", "mac_address", "puk", "maiden",
    "birthplace", "security_answer", "security_question",
    "backup_codes", "recovery_code",
)
BENIGN_KEYS = ("status", "price", "service", "taxi", "machine",
               "bicycle", "swiftly", "lang", "campaign",
               "duration_ms", "icecream")


class FiscalPiiParityTests(SimpleTestCase):
    def test_fiscal_keys_judged_everywhere(self):
        from config.logging_utils import _is_sensitive_query_key
        from config.sentry import _is_sensitive_key
        from sales.redaction import redact_tokens_in

        for key in FISCAL_KEYS:
            with self.subTest(key=key):
                self.assertTrue(_is_sensitive_query_key(key))
                self.assertTrue(_is_sensitive_key(key))
                out = redact_tokens_in({key: "hunter2secret"})
                self.assertNotIn("hunter2secret",
                                 str(out.values()))
        for key in BENIGN_KEYS:
            with self.subTest(key=key):
                self.assertFalse(_is_sensitive_query_key(key))
                self.assertFalse(_is_sensitive_key(key))
                out = redact_tokens_in({key: "hunter2secret"})
                self.assertIn("hunter2secret", str(out.values()))

    def test_fiscal_assignments_scrubbed(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for name in ASSIGN_NAMES:
            for text in (f"{name}=hunter2secret",
                         f"{name}: hunter2secret",
                         f"<{name}>hunter2secret</{name}>",
                         f"{name} hunter2secret9",
                         f"customer_{name}=hunter2secret"):
                with self.subTest(text=text):
                    self.assertNotIn("hunter2secret",
                                     _scrub_text(text))
                    self.assertNotIn("hunter2secret",
                                     redact_tokens(text))

    def test_fiscal_respelled_assignments(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for text in ("t\u0430x_id=hunter2secret",
                     "\u0456ce_number=hunter2secret",
                     "\u0455sn=hunter2secret",
                     "sw\u0456ft=hunter2secret",
                     "\u0441nss=hunter2secret",
                     "backu\u0440_codes=hunter2secret"):
            with self.subTest(text=text):
                self.assertNotIn("hunter2secret", _scrub_text(text))
                self.assertNotIn("hunter2secret",
                                 redact_tokens(text))

    def test_fiscal_og_params_dropped(self):
        from accounts.og_views import OGView

        req = RequestFactory().get(
            "/api/og/",
            {"path": "/order/chez-hassan?tax_id=ZZZ111secret"
                     "&ice_number=ZZZ222secret&ssn=ZZZ333secret"
                     "&swift_code=ZZZ444secret&cnss=ZZZ555secret"
                     "&backup_codes=ZZZ666secret&price=120"
                     "&lang=fr"},
            HTTP_HOST="example.com")
        with patch("accounts.og_views.cache") as mock_cache:
            mock_cache.get.return_value = None
            mock_cache.set = MagicMock()
            body = OGView.as_view()(req).content.decode()
        for marker in ("ZZZ111", "ZZZ222", "ZZZ333", "ZZZ444",
                       "ZZZ555", "ZZZ666"):
            self.assertNotIn(marker, body)
        self.assertIn("lang=fr", body)
        self.assertIn("price=120", body)

    def test_benign_assignments_stay(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for text in ("status=green123", "price=120mad",
                     "service=summer123", "taxi=airport123",
                     "machine=server123", "bicycle=city123",
                     "icecream=vanilla123",
                     "the taxi is here", "price is fair"):
            with self.subTest(text=text):
                self.assertIn(text.split("=")[-1].split()[-1],
                              _scrub_text(text))
                self.assertIn(text.split("=")[-1].split()[-1],
                              redact_tokens(text))
