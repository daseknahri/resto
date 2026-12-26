"""Kepoli heavy59 Track D security proof (26 Dec 2026).

Fresh gaps, not repeating heavy49-58-D:

1. Bearer-routing parity (heavy58-D residual): webhook /
   subscription / referral / promo / cursor / search / nonce /
   forwarded names were judged in the log query (and mostly
   the OG canonical) but rode verbatim in the Sentry dict,
   the sales dict and free-text assignments/XML/space forms.
   endpoint / callback / redirect exact keys stay URL-scrubbed
   in Sentry by design (not whole-masked); their sales-dict
   and assignment forms leaked.
2. Special-category + financial-standing PII: diagnosis /
   medical / blood / allergy / disability / biometric /
   voiceprint / retina / iris, wage / income / credit /
   debt / loan / mortgage / pension and religion / ethnicity /
   race / gender / orientation / political were in NO key
   judge, while siblings salary / fingerprint scrubbed
   everywhere.

Part-guarded so credited / indebted / research / promote /
grace / trace / healthy stay readable. Pre-hijack
session-epoch + MFA stamp max-age: design carried, not
faked. Wallet OFF.
"""
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

# Judged in every lane (log query, Sentry dict, sales dict).
ALL_LANE_KEYS = (
    "webhook", "webhook_id", "subscription", "subscription_id",
    "referral", "referral_id", "promo", "promo_id", "cursor",
    "search", "search_term", "nonce", "forwarded",
    "x_forwarded_for",
    "diagnosis", "diagnosis_code", "medical", "medical_record",
    "blood", "blood_type", "bloodType", "allergy", "allergies",
    "disability", "biometric", "voiceprint", "retina",
    "retina_scan", "iris", "iris_scan",
    "wage", "wage_amount", "income", "income_amount",
    "credit", "credit_score", "creditScore", "debt",
    "debt_amount", "loan", "loan_amount", "mortgage",
    "pension",
    "religion", "religious", "ethnicity", "race", "gender",
    "orientation", "political",
    # homoglyph respellings fold onto the same names
    "w\u0435bhook", "di\u0430gnosis", "m\u0435dical_record",
    "w\u0430ge", "cr\u0435dit_score", "r\u0435ligion",
    "bi\u043emetric", "subscripti\u043en",
)
# Sales dict + assignments only (Sentry exact keys are
# URL-scrubbed by design, log query / OG already judge them).
SALES_ONLY_KEYS = ("endpoint", "endpoint_id", "callback",
                   "callback_id", "redirect", "redirect_id")
ASSIGN_NAMES = (
    "webhook", "subscription", "referral", "promo", "cursor",
    "search", "nonce", "forwarded", "endpoint", "callback",
    "redirect",
    "diagnosis", "medical_record", "blood_type", "allergy",
    "disability", "biometric", "voiceprint", "retina_scan",
    "iris_scan",
    "wage", "income", "credit_score", "debt", "loan",
    "mortgage", "pension",
    "religion", "ethnicity", "race", "gender", "orientation",
    "political",
)
BENIGN_KEYS = ("status", "price", "lang", "campaign",
               "duration_ms", "credited", "indebted",
               "research", "grace", "trace",
               "healthy", "service")


class BearerRoutingSpecialCategoryParityTests(SimpleTestCase):
    def test_keys_judged_everywhere(self):
        from config.logging_utils import _is_sensitive_query_key
        from config.sentry import _is_sensitive_key
        from sales.redaction import redact_tokens_in

        for key in ALL_LANE_KEYS:
            with self.subTest(key=key):
                self.assertTrue(_is_sensitive_query_key(key))
                self.assertTrue(_is_sensitive_key(key))
                out = redact_tokens_in({key: "hunter2secret"})
                self.assertNotIn("hunter2secret",
                                 str(out.values()))
        for key in SALES_ONLY_KEYS:
            with self.subTest(key=key):
                self.assertTrue(_is_sensitive_query_key(key))
                out = redact_tokens_in({key: "hunter2secret"})
                self.assertNotIn("hunter2secret",
                                 str(out.values()))
        for key in BENIGN_KEYS:
            with self.subTest(key=key):
                self.assertFalse(_is_sensitive_query_key(key))
                self.assertFalse(_is_sensitive_key(key))
                out = redact_tokens_in({key: "hunter2secret"})
                self.assertIn("hunter2secret", str(out.values()))

    def test_assignments_scrubbed(self):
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

    def test_respelled_assignments(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for text in ("w\u0435bhook=hunter2secret",
                     "di\u0430gnosis=hunter2secret",
                     "m\u0435dical_record=hunter2secret",
                     "cr\u0435dit_score=hunter2secret",
                     "r\u0435ligion=hunter2secret",
                     "w\u0430ge=hunter2secret"):
            with self.subTest(text=text):
                self.assertNotIn("hunter2secret", _scrub_text(text))
                self.assertNotIn("hunter2secret",
                                 redact_tokens(text))

    def test_og_params_dropped(self):
        from accounts.og_views import OGView

        req = RequestFactory().get(
            "/api/og/",
            {"path": "/order/chez-hassan?diagnosis=ZZZ111secret"
                     "&credit_score=ZZZ222secret"
                     "&wage=ZZZ333secret&religion=ZZZ444secret"
                     "&blood_type=ZZZ555secret"
                     "&callback=ZZZ666secret&nonce=ZZZ777secret"
                     "&race=ZZZ888secret&price=120&lang=fr"},
            HTTP_HOST="example.com")
        with patch("accounts.og_views.cache") as mock_cache:
            mock_cache.get.return_value = None
            mock_cache.set = MagicMock()
            body = OGView.as_view()(req).content.decode()
        for marker in ("ZZZ111", "ZZZ222", "ZZZ333", "ZZZ444",
                       "ZZZ555", "ZZZ666", "ZZZ777", "ZZZ888"):
            self.assertNotIn(marker, body)
        self.assertIn("lang=fr", body)
        self.assertIn("price=120", body)

    def test_benign_assignments_stay(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for text in ("status=green123", "price=120mad",
                     "credited=bonus123", "indebted=never123",
                     "research=paper123", "promote=summer123",
                     "grace=period123", "trace=route123",
                     "healthy=menu123",
                     "the research is here", "price is fair"):
            with self.subTest(text=text):
                self.assertIn(text.split("=")[-1].split()[-1],
                              _scrub_text(text))
                self.assertIn(text.split("=")[-1].split()[-1],
                              redact_tokens(text))
