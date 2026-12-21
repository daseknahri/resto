"""Kepoli P1 integration rulings (21 Dec 2026): photo-COD 48h earnings
hold + owner/expiry release, loosened GPS caps, no P1 pings (WS + push).
Unit-level (SimpleTestCase + mocks, no DB)."""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from django.utils import timezone


class NoP1PingsTests(SimpleTestCase):
    def test_ws_order_pings_p2_plus_only(self):
        from realtime.consumers import owner_event_allowed
        for event in ("order.new", "order.updated"):
            self.assertFalse(owner_event_allowed(event, "menu_whatsapp"))
            self.assertTrue(owner_event_allowed(event, "online_ordering"))
            self.assertTrue(owner_event_allowed(event, "full_pos"))

    def test_push_new_order_skipped_for_p1(self):
        from menu import push
        with patch.object(push, "_is_p1_menu_whatsapp", return_value=True), \
                patch("accounts.tasks.enqueue") as enq:
            push.push_new_order("p1schema", "1001", "A", "50", "MAD")
            push.push_sla_escalation("p1schema", "1001", 30)
        enq.assert_not_called()

    def test_push_new_order_sent_for_p2(self):
        from menu import push
        with patch.object(push, "_is_p1_menu_whatsapp", return_value=False), \
                patch("accounts.tasks.enqueue") as enq:
            push.push_new_order("p2schema", "1001", "A", "50", "MAD")
        enq.assert_called_once()

    def test_is_p1_helper(self):
        from menu.push import _is_p1_menu_whatsapp
        tenant = SimpleNamespace(schema_name="s1")
        with patch("tenancy.models.Tenant") as Tenant, \
                patch("tenancy.menu_only.tenant_product_code",
                      return_value="menu_whatsapp"):
            Tenant.objects.filter.return_value.first.return_value = tenant
            self.assertTrue(_is_p1_menu_whatsapp("s1"))
        with patch("tenancy.models.Tenant") as Tenant, \
                patch("tenancy.menu_only.tenant_product_code",
                      return_value="online_ordering"):
            Tenant.objects.filter.return_value.first.return_value = tenant
            self.assertFalse(_is_p1_menu_whatsapp("s1"))


class LoosenedGpsTests(SimpleTestCase):
    def _cust(self, lat=33.57, lng=-7.58, mins_ago=2):
        return SimpleNamespace(
            driver_lat=lat, driver_lng=lng,
            driver_position_updated_at=timezone.now() - timedelta(minutes=mins_ago))

    def test_constants_loosened_mock_still_refused(self):
        from accounts import views
        self.assertEqual(views.GPS_MAX_ACCURACY_M, 1000.0)
        self.assertEqual(views.GPS_MAX_SPEED_KMH, 250.0)
        self.assertEqual(views.GPS_TELEPORT_MIN_KM, 2.0)
        rej = views._gps_fix_rejection(
            self._cust(), 33.57, -7.58, 10, True, timezone.now())
        self.assertEqual(rej[0], "gps_mock_location")

    def test_accuracy_800m_now_accepted_1500_refused(self):
        from accounts import views
        now = timezone.now()
        self.assertIsNone(views._gps_fix_rejection(
            self._cust(), 33.57, -7.58, 800, False, now))
        rej = views._gps_fix_rejection(
            self._cust(), 33.57, -7.58, 1500, False, now)
        self.assertEqual(rej[0], "gps_accuracy_too_low")

    def test_short_fast_jump_now_accepted_big_teleport_refused(self):
        from accounts import views
        now = timezone.now()
        # ~1.5 km in 30 s = 180 km/h: refused under old caps
        # (160 km/h / 1 km), accepted under loosened caps.
        cust = self._cust(mins_ago=0)
        cust.driver_position_updated_at = now - timedelta(seconds=30)
        self.assertIsNone(views._gps_fix_rejection(
            cust, 33.5835, -7.58, 20, False, now))
        # Casablanca -> Tangier in 2 min is still a teleport.
        rej = views._gps_fix_rejection(
            self._cust(), 35.77, -5.81, 20, False, now)
        self.assertEqual(rej[0], "gps_teleport")


def _job(**over):
    base = dict(
        id=42, pk=42, driver_id=7, tenant_id=1, order_number="1001",
        driver_payout=Decimal("20.00"), tip_amount=Decimal("0"),
        earnings_hold_until=None, earnings_released_at=None,
        earnings_release_source="")
    base.update(over)
    return SimpleNamespace(**base)


class EarningsHoldTests(SimpleTestCase):
    def test_held_job_credits_nothing(self):
        from accounts.views import _credit_driver_earnings
        job = _job(earnings_hold_until=timezone.now() + timedelta(hours=47))
        with patch("accounts.wallet_service.credit_wallet") as credit:
            _credit_driver_earnings(job)
        credit.assert_not_called()
        self.assertIsNone(job.earnings_released_at)

    def test_expired_hold_auto_releases_and_credits(self):
        from accounts.views import _credit_driver_earnings
        job = _job(earnings_hold_until=timezone.now() - timedelta(minutes=1))
        with patch("accounts.wallet_service.credit_wallet") as credit, \
                patch("accounts.models.DeliveryJob") as DJ:
            DJ.objects.filter.return_value.update.return_value = 1
            _credit_driver_earnings(job)
        self.assertEqual(job.earnings_release_source, "expiry")
        self.assertIsNotNone(job.earnings_released_at)
        credit.assert_called_once()
        self.assertEqual(
            credit.call_args.kwargs["idempotency_key"], "earning:42")

    def test_owner_released_job_credits(self):
        from accounts.views import _credit_driver_earnings
        job = _job(
            earnings_hold_until=timezone.now() + timedelta(hours=47),
            earnings_released_at=timezone.now(),
            earnings_release_source="owner")
        with patch("accounts.wallet_service.credit_wallet") as credit, \
                patch("accounts.models.DeliveryJob") as DJ:
            DJ.objects.filter.return_value.update.return_value = 1
            _credit_driver_earnings(job)
        credit.assert_called_once()

    def test_wallet_off_release_mints_nothing(self):
        # Release recorded, but credit_wallet refuses while real money
        # is OFF: _credit swallows it, nothing is minted, reconcile
        # credits later once the licence flip happens.
        from accounts.views import _credit_driver_earnings
        from accounts.wallet_service import WalletRealMoneyDisabled
        job = _job(
            earnings_hold_until=timezone.now() - timedelta(minutes=1))
        with patch("accounts.wallet_service.credit_wallet",
                   side_effect=WalletRealMoneyDisabled("off")) as credit, \
                patch("accounts.models.DeliveryJob") as DJ:
            DJ.objects.filter.return_value.update.return_value = 1
            _credit_driver_earnings(job)  # must not raise
        credit.assert_called_once()
        self.assertEqual(job.earnings_release_source, "expiry")

    def test_earnings_held_helper_and_serializer_flag(self):
        from accounts.views import _earnings_held
        held = _job(earnings_hold_until=timezone.now() + timedelta(hours=1))
        released = _job(
            earnings_hold_until=timezone.now() + timedelta(hours=1),
            earnings_released_at=timezone.now())
        self.assertTrue(_earnings_held(held))
        self.assertFalse(_earnings_held(released))
        self.assertFalse(_earnings_held(_job()))
