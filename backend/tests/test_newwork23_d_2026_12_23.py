"""Newwork23 Track D — ops/security/perf/commercial readiness proof tests.

1. Request-log redaction missed live bearer/PII query params: ?t= (guest
   tracking token granting driver-position reads), ?session_id= (Stripe
   checkout session), ?refresh_token=, ?lat=&lng= (customer location),
   ?email=, ?api_key=, ?pin= — all logged plaintext via http_request.
2. X-Request-ID was attacker-controlled unbounded and reflected verbatim
   into the response header + structured log (log flooding / spoofed
   correlation IDs).
3. CustomerOrderCancelView + CustomerOrderPayWalletView: AllowAny,
   state/money-changing, 404-vs-403 order-number oracle, NO throttle —
   while the sibling rating view is throttled for exactly that probing.
4. Image decode had no pixel cap: an 8MB PNG can declare >100MP, forcing
   a huge allocation before thumbnail (worker OOM), and Pillow's
   DecompressionBombError escaped as a 500 (not in the except tuple).
5. Deploy pack: coolify.env.production.sample omitted critical env names
   the code reads (wallet licence flags, celery broker, trusted proxy,
   Twilio/VAPID/suppression/google) — operator discovers them by failure.

House style: SimpleTestCase, no real DB.
"""
from __future__ import annotations

import io
import os
import struct
import zlib

from django.http import HttpResponse
from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory


def _huge_pixel_png(width=20000, height=20000):
    """Tiny valid PNG whose IHDR declares huge dimensions (pixel bomb)."""
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (4, 4), (255, 0, 0)).save(buf, format="PNG")
    data = bytearray(buf.getvalue())
    # IHDR chunk: 8-byte signature, 4-byte length, "IHDR", then w/h.
    assert data[12:16] == b"IHDR"
    data[16:20] = struct.pack(">I", width)
    data[20:24] = struct.pack(">I", height)
    crc = zlib.crc32(bytes(data[12:29])) & 0xFFFFFFFF
    data[29:33] = struct.pack(">I", crc)
    return bytes(data)


class SafePathNewParamsTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _safe_path(self, url):
        from config.middleware import RequestLoggingMiddleware

        return RequestLoggingMiddleware._safe_path(self.factory.get(url))

    def test_redacts_guest_tracking_token_t(self):
        out = self._safe_path("/api/marketplace/track/ORD1/?restaurant=x&t=signedsecret")
        self.assertNotIn("signedsecret", out)
        self.assertIn("restaurant=x", out)

    def test_redacts_stripe_session_id(self):
        out = self._safe_path("/api/customer/topup/status/?session_id=cs_live_secret")
        self.assertNotIn("cs_live_secret", out)

    def test_redacts_refresh_token_and_api_key_and_pin(self):
        for param in ("refresh_token", "access_token", "api_key", "pin", "signature"):
            out = self._safe_path(f"/api/x/?{param}=topsecretvalue")
            self.assertNotIn("topsecretvalue", out, param)

    def test_redacts_location_and_email(self):
        out = self._safe_path("/api/ride/estimate/?lat=35.123456&lng=-5.987654&email=a@b.example")
        self.assertNotIn("35.123456", out)
        self.assertNotIn("-5.987654", out)
        self.assertNotIn("a@b.example", out)


class RequestIdSanitisationTests(SimpleTestCase):
    def _run(self, header_value):
        from config.middleware import RequestLoggingMiddleware

        factory = APIRequestFactory()
        req = factory.get("/api/health/", HTTP_X_REQUEST_ID=header_value)
        mw = RequestLoggingMiddleware(lambda r: HttpResponse("ok"))
        resp = mw(req)
        return req, resp

    def test_oversized_request_id_is_replaced(self):
        req, resp = self._run("A" * 5000)
        self.assertLessEqual(len(resp["X-Request-ID"]), 64)
        self.assertEqual(req.request_id, resp["X-Request-ID"])

    def test_weird_chars_request_id_is_replaced(self):
        req, resp = self._run('bad id with spaces\r\nInjected: 1')
        self.assertNotIn(" ", resp["X-Request-ID"])
        self.assertNotIn("Injected", resp["X-Request-ID"])

    def test_normal_request_id_is_kept(self):
        req, resp = self._run("abc-123_DEF.456")
        self.assertEqual(resp["X-Request-ID"], "abc-123_DEF.456")


class CustomerOrderActionThrottleTests(SimpleTestCase):
    def test_cancel_and_pay_wallet_are_throttled(self):
        from menu.views import CustomerOrderCancelView, CustomerOrderPayWalletView

        for view in (CustomerOrderCancelView, CustomerOrderPayWalletView):
            self.assertTrue(
                getattr(view, "throttle_classes", None),
                f"{view.__name__} must declare throttle_classes",
            )

    def test_throttle_scope_has_a_rate(self):
        from django.conf import settings
        from menu.views import CustomerOrderCancelView

        scopes = [t.scope for t in CustomerOrderCancelView.throttle_classes]
        rates = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
        for scope in scopes:
            self.assertIn(scope, rates)


class ImagePixelBombTests(SimpleTestCase):
    def test_optimize_image_rejects_huge_pixels_as_value_error(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from tenancy.api import _optimize_image

        upload = SimpleUploadedFile("bomb.png", _huge_pixel_png(), content_type="image/png")
        with self.assertRaises(ValueError):
            _optimize_image(upload)

    def test_prepare_image_rejects_huge_pixels_as_value_error(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from menu.photo_import import prepare_image

        upload = SimpleUploadedFile("bomb.png", _huge_pixel_png(), content_type="image/png")
        with self.assertRaises(ValueError):
            prepare_image(upload)

    def test_normal_image_still_optimizes(self):
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from tenancy.api import _optimize_image

        buf = io.BytesIO()
        Image.new("RGB", (64, 48), (0, 128, 0)).save(buf, format="PNG")
        upload = SimpleUploadedFile("ok.png", buf.getvalue(), content_type="image/png")
        data, ext, content_type, _variant = _optimize_image(upload)
        self.assertTrue(data)
        self.assertEqual(ext, "webp")


class DeployPackEnvNamesTests(SimpleTestCase):
    def test_production_sample_names_critical_env(self):
        here = os.path.dirname(os.path.abspath(__file__))
        sample = os.path.join(here, "..", "..", "coolify.env.production.sample")
        with open(sample, encoding="utf-8") as fh:
            text = fh.read()
        for name in (
            "CELERY_BROKER_URL",
            "WALLET_REAL_MONEY_ENABLED",
            "SHARED_WALLET_ENABLED",
            "WALLET_P2P_ENABLED",
            "WALLET_PARTNER_P2P_ENABLED",
            "TRUSTED_PROXY_COUNT",
            "DRIVER_PAPERS_REQUIRED",
            "TWILIO_ACCOUNT_SID",
            "TWILIO_AUTH_TOKEN",
            "TWILIO_FROM_NUMBER",
            "VAPID_PUBLIC_KEY",
            "VAPID_PRIVATE_KEY",
            "EMAIL_SUPPRESSION_WEBHOOK_SECRET",
            "GOOGLE_OAUTH_CLIENT_ID",
            "KEPOLI_CAPTCHA_SECRET",
        ):
            self.assertIn(f"{name}=", text, name)
