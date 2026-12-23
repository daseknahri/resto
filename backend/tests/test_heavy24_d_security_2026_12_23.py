"""Heavy24 Track D security/ops/privacy proof (base 6bbea0c9).

Fresh gaps: MFA pending session fixation, OTP recipient PII in cache
keys, full-email logs, unthrottled order/status/export reads, OG path
bound + cache-key collision, analytics path/metadata PII, full-stack
backup permissions.
"""
import inspect
import os
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase


class MfaPendingSessionRotationTests(SimpleTestCase):
    def test_login_rotates_session_before_mfa_pending(self):
        from accounts import views as av
        src = inspect.getsource(av.LoginView.post)
        self.assertIn("cycle_key", src)
        self.assertLess(src.index("cycle_key"),
                        src.index("_mfa_pending_user_id\"] ="))


class OtpRecipientCacheKeyTests(SimpleTestCase):
    def test_recipient_keys_hashed_not_plaintext(self):
        from accounts import views as av
        self.assertTrue(hasattr(av, "_otp_recipient_key"))
        phone_key = av._otp_recipient_key("otp_cooldown", "+212612345678")
        email_key = av._otp_recipient_key("otp_count", "Person@Example.com")
        self.assertNotIn("212612345678", phone_key)
        self.assertNotIn("person@example.com", email_key.lower())
        # deterministic + domain separated
        self.assertEqual(phone_key,
                         av._otp_recipient_key("otp_cooldown", "+212612345678"))
        self.assertNotEqual(phone_key,
                            av._otp_recipient_key("otp_count", "+212612345678"))

    def test_otp_store_keys_use_hashing(self):
        from accounts import views as av
        src = inspect.getsource(av)
        self.assertNotIn('customer_email_otp:{email}', src)
        self.assertNotIn('_OTP_CACHE_KEY.format(phone=phone)', src)
        self.assertNotIn('f"otp_cooldown:{recipient}"', src)
        self.assertNotIn('f"otp_count:{recipient}"', src)


class EmailLogMaskingTests(SimpleTestCase):
    def test_mask_email_domain_only(self):
        from config.logging_utils import mask_email
        self.assertEqual(mask_email("person@example.com"), "***@example.com")
        self.assertEqual(mask_email("not-an-email"), "***")
        self.assertEqual(mask_email(""), "***")

    def test_no_full_email_log_sites(self):
        import accounts.messaging as am
        import sales.messaging as sm
        for mod in (am, sm):
            src = inspect.getsource(mod)
            self.assertNotIn('"target_email": email', src, mod.__name__)
        from menu.management.commands import send_winback_nudges as wb
        self.assertNotIn('email failed for %s at %s", email',
                         inspect.getsource(wb))
        from sales.management.commands import send_reservation_reminders as rr
        self.assertNotIn('Reminder email sent to %s (lead %s)", lead.email',
                         inspect.getsource(rr))


class ThrottleCoverageTests(SimpleTestCase):
    def _scopes(self, view):
        return [getattr(t, "scope", "") for t in view.throttle_classes]

    def test_customer_order_lists_throttled(self):
        from accounts.views import (CustomerMarketplaceOrdersView,
                                    CustomerOrdersView)
        for v in (CustomerOrdersView, CustomerMarketplaceOrdersView):
            self.assertIn("customer_orders", self._scopes(v), v.__name__)

    def test_tenant_order_status_throttled(self):
        from menu.views import CustomerOrderStatusView
        self.assertIn("order_status", self._scopes(CustomerOrderStatusView))

    def test_guest_table_session_read_throttled(self):
        from menu.table_session_views import GuestTableSessionView
        self.assertIn("guest_table_session_read",
                      self._scopes(GuestTableSessionView))

    def test_owner_exports_throttled(self):
        from menu.views import OwnerAnalyticsExportView, OwnerOrderExportView
        from sales.views import OwnerReservationExportView
        for v in (OwnerAnalyticsExportView, OwnerOrderExportView,
                  OwnerReservationExportView):
            self.assertIn("owner_export", self._scopes(v), v.__name__)

    def test_new_scopes_have_rates(self):
        from django.conf import settings
        rates = settings.REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
        for scope in ("customer_orders", "guest_table_session_read",
                      "owner_export", "order_status"):
            self.assertIn(scope, rates)


class OgPathBoundTests(SimpleTestCase):
    def test_cache_key_distinguishes_long_paths(self):
        from accounts.og_views import _og_cache_key
        prefix = "/" + "a" * 200
        k1 = _og_cache_key(None, prefix + "/one")
        k2 = _og_cache_key(None, prefix + "/two")
        self.assertNotEqual(k1, k2)
        self.assertLess(len(k1), 200)

    def test_path_bounded_in_body(self):
        from accounts.og_views import OGView
        long_path = "/" + "b" * 5000
        req = SimpleNamespace(
            GET={"path": long_path}, META={"HTTP_HOST": "example.com"},
            get_host=lambda: "example.com", method="GET")
        with patch("accounts.og_views.cache") as cache:
            cache.get.return_value = None
            resp = OGView().get(req)
        self.assertLess(len(resp.content), 4000)


class AnalyticsPrivacyTests(SimpleTestCase):
    def test_path_query_and_sensitive_metadata_dropped(self):
        from menu.views import AnalyticsEventInputSerializer
        s = AnalyticsEventInputSerializer(data={
            "event_type": "menu_view",
            "path": "/order/shop/?phone=0612345678&t=SECRET#frag",
            "metadata": {"phone": "0612345678", "email": "a@b.c",
                         "token": "SECRET", "dish": "pizza",
                         "nested": {"password": "x", "ok": "y"}},
        })
        self.assertTrue(s.is_valid(), s.errors)
        data = s.validated_data
        self.assertEqual(data["path"], "/order/shop/")
        blob = repr(data["metadata"])
        self.assertNotIn("0612345678", blob)
        self.assertNotIn("a@b.c", blob)
        self.assertNotIn("SECRET", blob)
        self.assertIn("pizza", blob)


class BackupFullStackPermsTests(SimpleTestCase):
    def test_umask_and_chmod(self):
        root = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))))
        path = os.path.join(root, "infra", "coolify",
                            "backup_full_stack.sh")
        if not os.path.exists(path):
            self.skipTest("infra not in backend tree")
        src = open(path, encoding="utf-8").read()
        self.assertIn("umask 077", src)
        self.assertIn('chmod 700 "$OUTPUT_ROOT"', src)
        self.assertIn('chmod 700 "$BACKUP_DIR"', src)
