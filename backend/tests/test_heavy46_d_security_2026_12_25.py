"""Kepoli heavy46 Track D security proof (25 Dec 2026).

Fresh lanes not covered heavy<=45 / next66: camelCase log-query
part keys, compound secret assignments + encoded/spaced email +
backslash/circled phone in Sentry/sales free text, JsonFormatter
message/structured/exception scrub, analytics metadata
api_key/contact/ip keys + phone-run slugs + slash-split phone
path, OG lat/lng/search/contact + pipe-joined params, strict
session customer_id type at every reader, profile email shape.
Pre-hijack session revocation: cache-only sessions cannot be
enumerated and no epoch field exists (migration barred this
round) -- design decision documented in the record, not faked.
Wallet OFF; no money lane touched.
"""
import json
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase
from rest_framework.test import APIRequestFactory, force_authenticate


class LogQueryCamelCaseTests(SimpleTestCase):
    def test_camel_part_keys_redacted_benign_kept(self):
        from config.logging_utils import redact_query_string

        out = redact_query_string(
            "nationalId=AB123456&bankAccount=MA64123&staffId=9"
            "&accountId=9&walletId=9&remoteIp=203.0.113.9"
            "&realIp=203.0.113.9&xRealIp=203.0.113.9"
            "&gsmNumber=0612345678&cellNumber=0612345678"
            "&tip=10&lang=fr&page=2")
        for leaked in ("AB123456", "MA64123", "203.0.113.9",
                       "0612345678"):
            self.assertNotIn(leaked, out)
        self.assertIn("tip=10", out)
        self.assertIn("lang=fr", out)
        self.assertIn("page=2", out)


class SentrySalesFreeTextTests(SimpleTestCase):
    def test_compound_secret_assignments_scrubbed(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for text in (
                "session_token=abcdefZZZ111secret", "csrf_token=abcdefZZZ111secret",
                "client_secret=abcdefZZZ111secret",
                "webhook_secret=abcdefZZZ111secret",
                "otp_code=123456", "delivery_code=1234",
                "private_key=abcdefZZZ111secret",
                "encryption_key=abcdefZZZ111secret",
                "Bearer: abcdefabcdefZZZ111secretXYZ", "Basic: abcdefabcdefZZZ111secretXYZ"):
            with self.subTest(text=text):
                self.assertNotIn("ZZZ111", _scrub_text(text))
                self.assertNotIn("ZZZ111", redact_tokens(text))
        self.assertNotIn("123456", _scrub_text("otp_code=123456"))

    def test_encoded_spaced_email_and_phone_respelling(self):
        from config.sentry import _scrub_text

        for text in ("alice%40example%2Ecom",
                     "alice&#64;example&#46;com",
                     "alice (at) example . com"):
            with self.subTest(text=text):
                out = _scrub_text(f"failed for {text} today")
                self.assertNotIn("alice", out)
        out = _scrub_text(r"call 06\12\34\56\78 now")
        self.assertNotIn("34", out.replace("call", "").replace("now", ""))
        out = _scrub_text("call ⑥①②③④⑤⑥⑦⑧ now")
        self.assertNotIn("⑥", out)

    def test_sales_redact_set_bytes_numeric(self):
        from sales.redaction import redact_tokens_in

        out = redact_tokens_in({
            "items": {"session_token=abcdefZZZ111secret"},
            b"note": b"token=abcdefZZZ111secret",
            "otp": 123456,
        })
        flat = json.dumps(out, default=str)
        self.assertNotIn("ZZZ111", flat)
        self.assertNotIn("123456", flat)


class JsonFormatterScrubTests(SimpleTestCase):
    def _record(self, message, structured=None, exc_info=None):
        record = logging.LogRecord(
            name="test.logger", level=logging.INFO, pathname="t.py",
            lineno=1, msg=message, args=(), exc_info=exc_info)
        if structured is not None:
            record.structured = structured
        return record

    def test_message_structured_exception_scrubbed(self):
        from config.logging_utils import JsonFormatter

        fmt = JsonFormatter()
        data = json.loads(fmt.format(self._record(
            "send failed alice@example.com session_token=abcdefZZZ111secret",
            structured={
                "event": "http_request", "tenant_id": 42,
                "client_ip": "203.0.113.9", "customer_phone": "0612345678",
                "note": "call bob@example.com",
            })))
        flat = json.dumps(data)
        self.assertNotIn("alice@example.com", flat)
        self.assertNotIn("ZZZ111", flat)
        self.assertNotIn("0612345678", flat)
        self.assertNotIn("bob@example.com", flat)
        # Operational fields stay readable.
        self.assertEqual(data["event"], "http_request")
        self.assertEqual(data["tenant_id"], 42)
        self.assertEqual(data["client_ip"], "203.0.113.9")

        try:
            raise ValueError("boom carol@example.com")
        except ValueError:
            import sys
            data = json.loads(fmt.format(self._record(
                "failed", exc_info=sys.exc_info())))
        self.assertNotIn("carol@example.com", json.dumps(data))


class AnalyticsPrivacyTests(SimpleTestCase):
    def _validated(self, **data):
        from menu.views import AnalyticsEventInputSerializer

        serializer = AnalyticsEventInputSerializer(
            data={"event_type": "menu_view", **data})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        return serializer.validated_data

    def test_metadata_identity_keys_dropped(self):
        out = self._validated(metadata={
            "api_key": "ZZZ111", "apiKey": "ZZZ111",
            "contact": "alice-smith", "recipient": "alice-smith",
            "endpoint": "push-example", "webhook": "hook-1",
            "subscription": "sub-1", "signature": "sig-1",
            "ip": "203.0.113.9", "ipAddress": "203.0.113.9",
            "private": "x", "action": "view", "items_count": 3,
            "version": "1.2.3",
        })
        meta = out.get("metadata") or {}
        for key in ("api_key", "apikey", "contact", "recipient",
                    "endpoint", "webhook", "subscription",
                    "signature", "ip", "ipaddress", "private"):
            self.assertNotIn(key, meta)
        self.assertEqual(meta.get("action"), "view")
        self.assertEqual(meta.get("items_count"), 3)

    def test_phone_run_slug_and_slash_phone_path_dropped(self):
        out = self._validated(
            source="call-0612345678",
            category_slug="pizza-06-12-34-56-78",
            dish_slug="margherita-2026",
            path="/06/12/34/56/78",
        )
        self.assertEqual(out.get("source"), "")
        self.assertEqual(out.get("category_slug"), "")
        self.assertEqual(out.get("dish_slug"), "margherita-2026")
        self.assertNotIn("0612345678",
                         (out.get("path") or "").replace("/", ""))


class OgScrubFreshTests(SimpleTestCase):
    def test_lat_search_contact_and_pipe_params_not_reflected(self):
        from accounts.og_views import OGView

        factory = RequestFactory()
        path = ("/order/cafe?lat=33.59&lng=-7.61&q=alice"
                "&search=bob&cursor=ZZZ111&contact=0612345678"
                "&guest=alice&driver=karim&promo=ZZZ111"
                "&staff=9&lang=fr|token=abcdefZZZ111secret")
        req = factory.get("/api/og/", {"path": path},
                          HTTP_HOST="example.com")
        with patch("accounts.og_views.cache") as mock_cache, \
                patch("accounts.og_views.Domain") as mock_domain, \
                patch("accounts.og_views.Tenant") as mock_tenant:
            mock_cache.get.return_value = None
            mock_cache.set = MagicMock()
            mock_domain.objects.select_related.return_value.get.side_effect = Exception("no")
            mock_tenant.objects.get.side_effect = Exception("no")
            resp = OGView.as_view()(req)
        html = resp.content.decode()
        for leaked in ("33.59", "alice", "bob", "ZZZ111",
                       "0612345678", "karim"):
            self.assertNotIn(leaked, html)
        self.assertIn("lang=fr", html)


class StrictSessionCustomerIdTests(SimpleTestCase):
    # Heavy52-D: database_sync_to_async closes old connections
    # in its thread; allow DB so the blocker never trips it.
    databases = {"default"}
    def test_auth_rejects_bool_float_string_huge(self):
        from accounts.authentication import CustomerSessionAuthentication

        factory = APIRequestFactory()
        for cid in (True, 1.9, "1", "١", 10 ** 30, [1], {"id": 1}):
            with self.subTest(cid=repr(cid)):
                req = factory.get("/api/customer/profile/")
                req.session = {"customer_id": cid}
                with patch("accounts.models.Customer.objects") as objs:
                    objs.filter.return_value.first.return_value = (
                        SimpleNamespace(pk=1, is_suspended=False))
                    result = CustomerSessionAuthentication().authenticate(req)
                self.assertIsNone(result)
                objs.filter.assert_not_called()

    def test_session_view_and_consumers_reject_respelled(self):
        from accounts.views import CustomerSessionView
        from realtime.consumers import _check_order_ownership

        factory = APIRequestFactory()
        req = factory.get("/api/customer/session/")
        req.session = {"customer_id": True}
        with patch("accounts.views.Customer.objects") as objs:
            objs.get.return_value = SimpleNamespace(pk=1)
            resp = CustomerSessionView.as_view()(req)
        self.assertIsNone(resp.data.get("customer"))
        objs.get.assert_not_called()

        from asgiref.sync import async_to_sync
        tenant = SimpleNamespace(schema_name="public", id=1)
        order = SimpleNamespace(id=5, customer_id=1)
        with patch("menu.models.Order.objects") as objs, \
                patch("accounts.models.Customer.objects") as custs:
            objs.filter.return_value.only.return_value.first.return_value = order
            # Heavy52-D: session ownership also requires a live,
            # non-suspended customer (HTTP auth parity).
            custs.filter.return_value.values_list.return_value \
                .first.return_value = False
            self.assertFalse(async_to_sync(_check_order_ownership)(
                tenant, "ORD1", True, None, None))
            self.assertFalse(async_to_sync(_check_order_ownership)(
                tenant, "ORD1", "1", None, None))
            self.assertTrue(async_to_sync(_check_order_ownership)(
                tenant, "ORD1", 1, None, None))


class ProfileEmailShapeTests(SimpleTestCase):
    def test_malformed_profile_email_refused_not_stored(self):
        from accounts.views import CustomerProfileUpdateView

        from accounts.models import Customer

        factory = APIRequestFactory()
        customer = Customer(
            id=7, name="Alice", email="old@example.com",
            email_verified=True, locale="en",
            phone="+212612345678", phone_verified=True)
        customer.save = MagicMock()
        for email in ("a b@example.com", "a@@example.com",
                      "a@example", "x" * 250 + "@example.com"):
            with self.subTest(email=email):
                customer.email = "old@example.com"
                customer.save.reset_mock()
                req = factory.patch("/api/customer/profile/",
                                    {"email": email}, format="json")
                req.session = {"customer_id": 7}
                force_authenticate(req, user=customer)
                with patch("accounts.models.Customer.objects") as objs:
                    objs.filter.return_value.exclude.return_value.exists.return_value = False
                    resp = CustomerProfileUpdateView.as_view()(req)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(customer.email, "old@example.com")
                customer.save.assert_not_called()
