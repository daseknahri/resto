"""Gap round 15 Dec 2026 (b): push-endpoint SSRF guard + OG open redirect.

P1: Customer/Owner push-subscribe stored any endpoint and _send_one later
POSTed to it from the server — register an internal URL, get SSRF on every
notification trigger. P2: OG meta-refresh path "/\\evil.com" / tab-newline
variants resolved protocol-relative off-site.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Customer
from accounts.og_views import OGView
from accounts.views import CustomerPushSubscribeView
from menu.push import _send_one, is_safe_push_endpoint, validate_push_subscription
from menu.views import OwnerPushSubscribeView


class SafePushEndpointTests(SimpleTestCase):
    def test_real_push_services_accepted(self):
        for url in (
            "https://fcm.googleapis.com/fcm/send/abc123",
            "https://updates.push.services.mozilla.com/wpush/v2/abc",
            "https://web.push.apple.com/abc",
            "https://db5p.notify.windows.com/w/?token=abc",
            "https://push.example/x",
            "https://example.com:443/push",
        ):
            self.assertTrue(is_safe_push_endpoint(url), url)

    def test_ssrf_targets_refused(self):
        for url in (
            "http://fcm.googleapis.com/x",  # plain http
            "https://169.254.169.254/latest/meta-data/",
            "https://127.0.0.1/x",
            "https://[::1]/x",
            "https://[::ffff:169.254.169.254]/x",
            "https://10.0.0.5/x",
            "https://172.16.0.1/x",
            "https://192.168.1.1/x",
            "https://100.64.0.1/x",  # CGNAT shared space
            "https://localhost/x",
            "https://foo.localhost/x",
            "https://redis/x",  # docker-internal single label
            "https://db.internal/x",
            "https://host.local/x",
            "https://2130706433/x",  # decimal-encoded 127.0.0.1
            "https://0x7f000001/x",  # hex-encoded
            "https://0177.0.0.1/x",  # octal-ish labels
            "https://127.1/x",
            "https://example.com:8443/x",  # non-443 port = internal probing
            "https://example.com:99999/x",
            "https://user:pass@example.com/x",
            "https://example.com/x#frag",
            "https://example.com\\@evil.com/x",
            "https://exam ple.com/x",
            "",
        ):
            self.assertFalse(is_safe_push_endpoint(url), url)
        self.assertFalse(is_safe_push_endpoint(123))
        self.assertFalse(is_safe_push_endpoint(None))

    def test_validate_subscription_shape(self):
        self.assertEqual(
            validate_push_subscription("https://fcm.googleapis.com/x", "k", "a"),
            ("https://fcm.googleapis.com/x", "k", "a"),
        )
        # Non-string JSON used to 500 on .strip(); oversize auth overflowed
        # its varchar(200) column.
        self.assertIsNone(validate_push_subscription(123, "k", "a"))
        self.assertIsNone(validate_push_subscription("https://fcm.googleapis.com/x", "k", "a" * 201))
        self.assertIsNone(validate_push_subscription("https://fcm.googleapis.com/x", "k" * 513, "a"))
        self.assertIsNone(validate_push_subscription("https://fcm.googleapis.com/x", "", "a"))


class CustomerPushSubscribeGuardTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = CustomerPushSubscribeView.as_view()

    def _post(self, data):
        req = self.factory.post("/api/customer/push-subscribe/", data, format="json")
        req.session = {}
        force_authenticate(req, user=Customer(id=5))
        return self.view(req)

    def test_internal_endpoint_400_not_stored(self):
        with patch("accounts.models.CustomerPushSubscription.objects") as mock_objs:
            resp = self._post(
                {"endpoint": "https://169.254.169.254/latest/", "p256dh": "k", "auth": "a"}
            )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_subscription")
        mock_objs.update_or_create.assert_not_called()

    def test_non_string_endpoint_400_not_500(self):
        resp = self._post({"endpoint": 123, "p256dh": "k", "auth": "a"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_subscription_cap_400(self):
        with patch("accounts.models.CustomerPushSubscription.objects") as mock_objs:
            mock_objs.filter.return_value.exclude.return_value.count.return_value = 10
            resp = self._post(
                {"endpoint": "https://fcm.googleapis.com/x", "p256dh": "k", "auth": "a"}
            )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "subscription_limit")
        mock_objs.update_or_create.assert_not_called()

    def test_delete_non_string_endpoint_no_500(self):
        req = self.factory.delete(
            "/api/customer/push-subscribe/", {"endpoint": 123}, format="json"
        )
        req.session = {}
        force_authenticate(req, user=Customer(id=5))
        self.assertEqual(self.view(req).status_code, status.HTTP_200_OK)


class OwnerPushSubscribeGuardTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerPushSubscribeView.as_view()

    def _post(self, data):
        from accounts.models import User

        u = MagicMock(spec=User)
        u.id = u.pk = 42
        u.is_authenticated = True
        u.is_superuser = False
        u.is_staff = False
        u.is_platform_admin = False
        u.role = User.Roles.TENANT_OWNER
        u.tenant_id = 10
        u.Roles = User.Roles
        req = self.factory.post("/api/owner/push-subscribe/", data, format="json")
        req.user = u
        req.tenant = SimpleNamespace(id=10)
        return self.view(req)

    def test_internal_endpoint_400_not_stored(self):
        with patch("menu.models.PushSubscription") as mock_ps:
            resp = self._post({"endpoint": "https://redis/x", "p256dh": "k", "auth": "a"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_subscription")
        mock_ps.objects.update_or_create.assert_not_called()

    def test_subscription_cap_400(self):
        with patch("menu.models.PushSubscription") as mock_ps:
            mock_ps.objects.filter.return_value.exclude.return_value.count.return_value = 10
            resp = self._post(
                {"endpoint": "https://fcm.googleapis.com/x", "p256dh": "k", "auth": "a"}
            )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "subscription_limit")


class SendOneGuardTests(SimpleTestCase):
    @override_settings(VAPID_PRIVATE_KEY="priv", VAPID_PUBLIC_KEY="pub")
    def test_legacy_unsafe_endpoint_never_contacted(self):
        with patch("pywebpush.webpush") as mock_webpush:
            result = _send_one("http://169.254.169.254/latest/", "k", "a", "T", "B", "/")
        self.assertEqual(result, "error")
        mock_webpush.assert_not_called()


class OGOpenRedirectTests(SimpleTestCase):
    def _html(self, path_param):
        req = RequestFactory().get("/api/og/", {"path": path_param}, HTTP_HOST="example.com")
        with patch("accounts.og_views.cache") as mock_cache:
            mock_cache.get.return_value = None
            mock_cache.set = MagicMock()
            resp = OGView.as_view()(req)
        return resp.content.decode()

    def test_backslash_protocol_relative_collapsed(self):
        html = self._html("/\\evil.example/phish")
        self.assertNotIn("evil.example/phish", html.replace("/evil.example/phish", ""))
        self.assertIn("url=/evil.example/phish", html)

    def test_tab_newline_protocol_relative_collapsed(self):
        for raw in ("/\t/evil.example/phish", "/\n/evil.example/phish", "//evil.example/phish"):
            html = self._html(raw)
            self.assertIn("url=/evil.example/phish", html, repr(raw))
            self.assertNotIn("url=//evil.example", html, repr(raw))

    def test_normal_path_unchanged(self):
        html = self._html("/order/tacos-house")
        self.assertIn("url=/order/tacos-house", html)
