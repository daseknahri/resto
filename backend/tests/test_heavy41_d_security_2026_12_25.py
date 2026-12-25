"""Kepoli heavy41 Track D: security/PII scrub variants.

Base heavy40 integrate dfa4e7cb. Fresh lanes, all proven pre-fix:
Sentry key/URL/numeric/text scrub gaps, log query markers +
relative token path, NotificationLog recipient display-name /
labelled / slash-phone / mixed-list verbatim storage, SMS/OTP
provider-echo phone respellings, analytics path separator +
triple-encoding token storage and metadata identity keys,
CSV formula unicode-whitespace padding.
"""
from django.test import SimpleTestCase

TOKEN = "Ab3dEf6hIjKlMnOpQrStUvWx"  # 24-char mixed token shape


class SentryScrubTests(SimpleTestCase):
    def test_identity_and_bearer_keys_scrubbed(self):
        from config.sentry import scrub_sentry_event

        extra = {
            "customer_name": "John Smith",
            "latitude": 33.123456,
            "longitude": -5.123456,
            "delivery_code": "123456",
            "pickup_pin": "9876",
            "order_number": "ORD-SECRET1",
            "tracking": "tok123",
            "auth": "abc123",
            "bearer": "xyz123",
            "address": "1 Rue Example",
            "dob": "1990-01-01",
            "plate": "12345-A-6",
            "iban": "MA123456789012345678901234",
            "cvv": "123",
            "whatsapp_number": "+212612345678",
            "tenant_slug": "chez-hassan",
            "page": 2,
        }
        out = scrub_sentry_event({"extra": extra})["extra"]
        for key in extra:
            if key in ("tenant_slug", "page"):
                self.assertEqual(out[key], extra[key], key)
            else:
                self.assertEqual(out[key], "***", key)

    def test_urlish_keys_and_numeric_phone_scrubbed(self):
        from config.sentry import scrub_sentry_event

        event = {"extra": {
            "referrer": f"https://x.example/api/track/{TOKEN}/?phone=0612345678",
            "request_url": f"https://x.example/api/track/{TOKEN}/",
            "path": f"/api/track/{TOKEN}/",
            "href": f"https://x.example/api/private-media/{TOKEN}/",
            "contact_number": 612345678,
            "count": 42,
        }}
        blob = repr(scrub_sentry_event(event))
        self.assertNotIn(TOKEN, blob)
        self.assertNotIn("0612345678", blob)
        self.assertNotIn("612345678", blob)
        self.assertIn("'count': 42", blob)

    def test_phone_respelling_text_scrubbed(self):
        from config.sentry import scrub_sentry_event

        for text in (
            "call 06.12.34.56.78 now",
            "call (06) 12-34-56-78 now",
            "call 06_12_34_56_78 now",
            "call 06/12/34/56/78 now",
        ):
            out = scrub_sentry_event({"message": text})["message"]
            digits = "".join(c for c in out if c.isdigit())
            self.assertNotIn("0612345678", digits, text)
        out = scrub_sentry_event({"message": "order 42 ready at table 7"})
        self.assertEqual(out["message"], "order 42 ready at table 7")


class LogRedactionTests(SimpleTestCase):
    def test_query_marker_variants(self):
        from config.logging_utils import redact_query_string

        for key in (
            "location", "coords", "recipient", "contact", "customer",
            "guest", "driver", "rider", "voucher", "coupon", "promo",
            "referral", "device", "fingerprint", "endpoint",
            "subscription", "webhook", "nonce",
        ):
            out = redact_query_string(f"{key}=SECRETVALUE&page=2")
            self.assertNotIn("SECRETVALUE", out, key)
            self.assertIn("page=2", out, key)
        self.assertEqual(
            redact_query_string("page=2&sort=price"), "page=2&sort=price")

    def test_relative_token_path_redacted(self):
        from config.logging_utils import redact_path, redact_url

        self.assertNotIn(TOKEN, redact_path(f"api/track/{TOKEN}"))
        self.assertNotIn(TOKEN, redact_url(f"api/track/{TOKEN}?page=2"))
        self.assertEqual(redact_path("/menu/tagine"), "/menu/tagine")
        self.assertEqual(redact_path("menu/tagine"), "menu/tagine")


class NotificationRecipientTests(SimpleTestCase):
    def test_display_name_and_labelled_recipients_masked(self):
        from accounts.notifications import mask_recipient, recipient_hash_for

        stored, hashed = mask_recipient("John Smith <john@example.com>")
        self.assertEqual(stored, "***@example.com")
        self.assertEqual(hashed, recipient_hash_for("john@example.com"))

        for raw in ("tel:+212612345678", "whatsapp:0612345678",
                    "phone: 06 12 34 56 78"):
            stored, hashed = mask_recipient(raw)
            self.assertNotIn("612345678", stored, raw)
            self.assertTrue(hashed, raw)

    def test_slash_underscore_and_mixed_list_masked(self):
        from accounts.notifications import mask_recipient

        for raw in ("06/12/34/56/78", "06_12_34_56_78"):
            stored, hashed = mask_recipient(raw)
            self.assertNotIn("0612345678",
                             "".join(c for c in stored if c.isdigit()), raw)
            self.assertTrue(hashed, raw)

        stored, _ = mask_recipient("john@example.com, 0612345678")
        self.assertNotIn("john@example.com", stored)
        self.assertNotIn("0612345678", stored)

    def test_operational_labels_stay_and_text_scrub(self):
        from accounts.notifications import mask_recipient, scrub_pii_text

        self.assertEqual(mask_recipient("driver:12"), ("driver:12", ""))
        self.assertEqual(mask_recipient("3/5 subs"), ("3/5 subs", ""))
        for text in ("call 06/12/34/56/78 end", "call 06_12_34_56_78 end"):
            out = scrub_pii_text(text)
            self.assertNotIn(
                "0612345678", "".join(c for c in out if c.isdigit()), text)


class SmsEchoScrubTests(SimpleTestCase):
    def test_provider_echo_respelling_scrubbed(self):
        from menu.sms import _scrub_phone

        for echo in (
            "+212 612-345-678", "00212612345678", "0612345678",
            "06 12 34 56 78", "(0612) 345-678", "06.12.34.56.78",
        ):
            out = _scrub_phone(f"The To number {echo} is invalid",
                               "+212612345678")
            digits = "".join(c for c in out if c.isdigit())
            self.assertNotIn("612345678", digits, echo)
            self.assertNotIn("0612345678", digits, echo)


class AnalyticsScrubTests(SimpleTestCase):
    def _ser(self):
        from menu.views import AnalyticsEventInputSerializer
        return AnalyticsEventInputSerializer()

    def test_path_separator_and_triple_encoded_tokens_dropped(self):
        ser = self._ser()
        for path in (
            f"/track\\{TOKEN}",
            f"/x/{TOKEN};foo",
            f"/x/{TOKEN},foo",
            f"/x/{TOKEN}|foo",
            "/x/owner%252540example.com",
        ):
            out = ser.validate_path(path)
            self.assertNotIn(TOKEN, out, path)
            self.assertNotIn("example.com", out, path)
        self.assertEqual(ser.validate_path("/menu/tagine"), "/menu/tagine")

    def test_metadata_identity_keys_dropped(self):
        ser = self._ser()
        out = ser.validate_metadata({
            "dob": "1990-01-01", "salary": 5000, "cvv": "123",
            "jwt": "abc", "account": "12345678", "wallet": "w1",
            "voucher": "V123", "rider_id": 42, "staff_id": 7,
            "device_id": "d1", "action": "cart_open",
            "items_count": 3, "total": 120.5,
        })
        self.assertEqual(out, {"action": "cart_open", "items_count": 3,
                               "total": 120.5})


class CsvSafeTests(SimpleTestCase):
    def test_unicode_whitespace_formula_prefixed(self):
        from menu.views import _csv_safe

        for value in ("\u00a0=2+5", "\ufeff=2+5", "\u2003@SUM(A1)",
                      "\x0b=2+5", "\x0c+2+5", "\u200b=2+5"):
            self.assertTrue(_csv_safe(value).startswith("\t"), repr(value))
        self.assertEqual(_csv_safe("John"), "John")
        self.assertEqual(_csv_safe("tagine"), "tagine")
