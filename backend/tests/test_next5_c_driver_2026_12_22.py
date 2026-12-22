"""Kepoli next5 Track C (22 Dec 2026): driver/security/privacy gaps.

1. History exact-address retention (30d) + replay old-contact expiry (2h)
2. Ride abandon -> same-driver re-accept exclusion; ride-accept GPS freshness
3. Cashout amount minimum; customer socket live ownership recheck
4. Ride/pool push busy+COD gates fail closed
5. Car approval cannot bless pending account; admin approve papers
   default fail-closed; rejected driver docs reviewable
6. Pagination page cap (OFFSET overflow)

Unit-level (SimpleTestCase + mocks, no DB).
"""
import asyncio
from contextlib import nullcontext
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from django.test import SimpleTestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate


def _driver(**over):
    now = timezone.now()
    base = dict(
        id=7, pk=7, is_driver=True, is_suspended=False,
        driver_approved=True, is_driver_online=True,
        driver_verification_status="approved",
        driver_vehicle_type="car", driver_car_approved=True,
        driver_lat=33.5, driver_lng=-7.6,
        driver_position_updated_at=now,
        driver_rejected_at=None, name="Driver One",
        phone="0600000001", phone_verified=True,
        driver_vehicle="Dacia", driver_plate="12345-A-6",
    )
    base.update(over)
    return SimpleNamespace(**base)


class HistoryRetentionTests(SimpleTestCase):
    def test_delivery_history_address_expires_after_30d(self):
        from accounts.views import _driver_history_address

        now = timezone.now()
        old = SimpleNamespace(
            delivery_address="12 Rue Secret",
            delivered_at=now - timedelta(days=31), failed_at=None,
            created_at=now - timedelta(days=31))
        recent = SimpleNamespace(
            delivery_address="12 Rue Secret",
            delivered_at=now - timedelta(days=2), failed_at=None,
            created_at=now - timedelta(days=2))
        self.assertEqual(_driver_history_address(old, now=now), "")
        self.assertEqual(
            _driver_history_address(recent, now=now), "12 Rue Secret")

    def test_delivery_history_unreadable_stamp_blanks(self):
        from accounts.views import _driver_history_address

        job = SimpleNamespace(
            delivery_address="12 Rue Secret", delivered_at=None,
            failed_at=None, created_at=None)
        self.assertEqual(_driver_history_address(job), "")

    def test_ride_history_addresses_expire_after_30d(self):
        from accounts.ride_views import _ride_history_addresses

        now = timezone.now()
        old = SimpleNamespace(
            pickup_address="Home", dropoff_address="Office",
            completed_at=now - timedelta(days=45), cancelled_at=None,
            created_at=now - timedelta(days=45))
        recent = SimpleNamespace(
            pickup_address="Home", dropoff_address="Office",
            completed_at=now - timedelta(hours=3), cancelled_at=None,
            created_at=now - timedelta(hours=3))
        self.assertEqual(_ride_history_addresses(old, now=now), ("", ""))
        self.assertEqual(
            _ride_history_addresses(recent, now=now), ("Home", "Office"))


class ReplayContactTests(SimpleTestCase):
    def _replay(self, job):
        from accounts.views import _serialize_driver_replay_job

        payload = {
            "id": 11, "status": job.status,
            "delivery_address": "12 Rue Secret",
            "customer_name": "Cust", "customer_phone": "0600000002",
            "amount_due": "100.00", "driver_payout": "15.00",
            "fee_breakdown": {"platform_cut": "5.00"},
        }
        with patch("accounts.views._serialize_driver_active_job",
                   return_value=dict(payload)):
            return _serialize_driver_replay_job(job)

    def test_old_delivered_replay_minimized(self):
        now = timezone.now()
        job = SimpleNamespace(
            status="delivered", is_terminal=True,
            delivered_at=now - timedelta(days=3), failed_at=None,
            returned_at=None)
        data = self._replay(job)
        self.assertNotIn("delivery_address", data)
        self.assertNotIn("customer_phone", data)
        self.assertNotIn("customer_name", data)
        self.assertTrue(data["contact_expired"])
        self.assertEqual(data["driver_payout"], "15.00")

    def test_recent_delivered_replay_keeps_contact(self):
        now = timezone.now()
        job = SimpleNamespace(
            status="delivered", is_terminal=True,
            delivered_at=now - timedelta(minutes=20), failed_at=None,
            returned_at=None)
        data = self._replay(job)
        self.assertEqual(data["delivery_address"], "12 Rue Secret")
        self.assertEqual(data["customer_phone"], "0600000002")

    def test_live_job_replay_unchanged(self):
        job = SimpleNamespace(
            status="picked_up", is_terminal=False, delivered_at=None,
            failed_at=None, returned_at=None)
        data = self._replay(job)
        self.assertEqual(data["customer_phone"], "0600000002")

    def test_terminal_without_stamp_expired(self):
        from accounts.views import _terminal_contact_expired

        job = SimpleNamespace(
            is_terminal=True, delivered_at=None, failed_at=None,
            returned_at=None)
        self.assertTrue(_terminal_contact_expired(job))


class AbandonExclusionTests(SimpleTestCase):
    def test_mark_and_read_exclusion(self):
        from accounts.ride_views import (
            _mark_ride_abandoned, _ride_abandon_excluded)

        store = {}
        fake = MagicMock()
        fake.set.side_effect = lambda k, v, timeout=None: store.__setitem__(k, v)
        fake.has_key.side_effect = lambda k: k in store
        with patch("django.core.cache.cache", fake), \
                patch("accounts.delivery_config.release_exclusion_minutes",
                      return_value=10):
            self.assertFalse(_ride_abandon_excluded(5, 7))
            _mark_ride_abandoned(5, 7)
            self.assertTrue(_ride_abandon_excluded(5, 7))
            self.assertFalse(_ride_abandon_excluded(5, 8))
            self.assertFalse(_ride_abandon_excluded(6, 7))
        fake.set.assert_called_once()
        self.assertEqual(fake.set.call_args.kwargs["timeout"], 600)

    def test_cache_outage_raises_for_fail_closed_accept(self):
        from accounts.cache_fail_closed import CacheUnavailable
        from accounts.ride_views import _ride_abandon_excluded

        fake = MagicMock()
        fake.has_key.return_value = None  # swallowed redis error
        with patch("django.core.cache.cache", fake):
            with self.assertRaises(CacheUnavailable):
                _ride_abandon_excluded(5, 7)


class RideAcceptGateTests(SimpleTestCase):
    def _accept(self, driver, excluded=False, excluded_exc=None):
        from accounts.ride_views import DriverRideAcceptView

        ride = SimpleNamespace(id=5, rider_id=99, kind="package")
        req = APIRequestFactory().post("/api/driver/rides/5/accept/", {},
                                       format="json")
        with patch("accounts.ride_views._vertical_gate", return_value=None), \
                patch("accounts.ride_views._get_driver",
                      return_value=(driver, None)), \
                patch("accounts.ride_views._tx") as tx, \
                patch("accounts.ride_views.Customer") as cust_model, \
                patch("accounts.ride_views.RideRequest") as ride_model, \
                patch("accounts.models.DeliveryJob") as job_model, \
                patch("accounts.ride_views._ride_abandon_excluded",
                      side_effect=excluded_exc, return_value=excluded):
            tx.atomic.return_value = nullcontext()
            cust_model.objects.select_for_update.return_value.filter.return_value.first.return_value = driver
            ride_model.TERMINAL_STATUSES = {"completed", "cancelled"}
            ride_model.Status.SEARCHING = "searching"
            ride_model.Kind.RIDE = "ride"
            ride_model.objects.filter.return_value.exclude.return_value.exists.return_value = False
            ride_model.objects.select_for_update.return_value.get.return_value = ride
            job_model.ACTIVE_STATUSES = ["assigned"]
            job_model.objects.filter.return_value.exists.return_value = False
            return DriverRideAcceptView.as_view()(req, ride_id=5)

    def test_stale_gps_refused(self):
        driver = _driver(
            driver_position_updated_at=timezone.now() - timedelta(hours=2))
        resp = self._accept(driver)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "stale_gps")

    def test_no_gps_refused(self):
        driver = _driver(driver_lat=None, driver_lng=None,
                         driver_position_updated_at=None)
        resp = self._accept(driver)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "stale_gps")

    def test_abandoned_driver_cannot_reaccept(self):
        resp = self._accept(_driver(), excluded=True)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "release_exclusion")

    def test_exclusion_cache_outage_fails_closed(self):
        resp = self._accept(_driver(), excluded_exc=RuntimeError("redis"))
        self.assertEqual(
            resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)


class CashoutMinimumTests(SimpleTestCase):
    def _create(self, amount):
        from accounts.driver_service import create_cashout_request

        cust = SimpleNamespace(driver_approved=True,
                               wallet_balance=Decimal("500"))
        with patch("accounts.driver_service.transaction") as tx, \
                patch("accounts.models.Customer") as cust_model, \
                patch("accounts.models.DriverCashoutRequest") as req_model, \
                patch("accounts.driver_service._raise_if_cashout_exceeds_net",
                      return_value=(Decimal("500"), Decimal("0"))):
            tx.atomic.return_value = nullcontext()
            cust_model.objects.select_for_update.return_value.filter.return_value.first.return_value = cust
            req_model.Status.PENDING = "pending"
            req_model.objects.filter.return_value.exists.return_value = True
            return create_cashout_request(7, amount)

    def test_dust_amount_refused_below_min(self):
        from accounts.driver_service import CashoutError

        with self.assertRaises(CashoutError) as ctx:
            self._create("0.01")
        self.assertEqual(ctx.exception.code, "below_min")
        with self.assertRaises(CashoutError) as ctx:
            self._create("99.99")
        self.assertEqual(ctx.exception.code, "below_min")

    def test_amount_at_min_passes_minimum_gate(self):
        from accounts.driver_service import CashoutError

        # Reaches the one-pending check: the minimum gate passed.
        with self.assertRaises(CashoutError) as ctx:
            self._create("100")
        self.assertEqual(ctx.exception.code, "already_pending")


class CustomerSocketRecheckTests(SimpleTestCase):
    def _broadcast(self, allowed):
        from realtime.consumers import CustomerOrderConsumer

        consumer = CustomerOrderConsumer.__new__(CustomerOrderConsumer)
        consumer.tenant = SimpleNamespace(schema_name="t1", id=1)
        consumer.order_number = "ORD-1"
        consumer.session_customer_id = 99
        consumer.tracking_token_claim = None
        consumer.send_json = AsyncMock()
        with patch("realtime.consumers._check_order_ownership",
                   new=AsyncMock(return_value=allowed)) as check:
            asyncio.run(consumer.broadcast_message(
                {"event": "order.updated", "payload": {"status": "ready"}}))
        return consumer, check

    def test_frame_dropped_when_ownership_lost(self):
        consumer, check = self._broadcast(False)
        check.assert_awaited_once()
        consumer.send_json.assert_not_awaited()

    def test_frame_sent_when_ownership_holds(self):
        consumer, _check = self._broadcast(True)
        consumer.send_json.assert_awaited_once()


class PushFailClosedTests(SimpleTestCase):
    def test_ride_push_busy_read_failure_sends_nothing(self):
        from accounts.push import notify_car_drivers_new_ride_sync

        ride = SimpleNamespace(
            id=5, status="searching", kind="package", rider_id=99,
            pickup_lat=33.5, pickup_lng=-7.6)
        cand = SimpleNamespace(id=7, driver_lat=33.5, driver_lng=-7.6,
                               driver_position_updated_at=timezone.now())
        with patch("django_tenants.utils.schema_context",
                   return_value=nullcontext()), \
                patch("accounts.models.RideRequest") as ride_model, \
                patch("accounts.models.Customer") as cust_model, \
                patch("accounts.models.DeliveryJob") as job_model, \
                patch("accounts.driver_gates.can_work_qs") as can_work, \
                patch("menu.push._fan_out") as fan_out:
            ride_model.Status.SEARCHING = "searching"
            ride_model.Kind.PACKAGE = "package"
            ride_model.TERMINAL_STATUSES = {"completed", "cancelled"}
            ride_model.objects.get.return_value = ride
            ride_model.objects.filter.return_value.exclude.return_value.values_list.side_effect = RuntimeError("db")
            cust_model.VEHICLE_TYPE_CAR = "car"
            can_work.return_value.filter.return_value = [cand]
            result = notify_car_drivers_new_ride_sync(5)
        self.assertEqual(result, 0)
        fan_out.assert_not_called()

    def test_pool_push_cod_gate_failure_sends_nothing(self):
        from accounts.push import notify_online_drivers_new_job_sync

        job = SimpleNamespace(
            id=11, status="searching", driver_id=None, tenant_id=1,
            order_number="ORD-1", declined_by=[],
            released_by_driver_id=None, release_exclusion_until=None,
            pickup_lat=33.5, pickup_lng=-7.6)
        cand = SimpleNamespace(id=7, locale="fr", driver_locale="fr",
                               driver_lat=33.5, driver_lng=-7.6,
                               driver_position_updated_at=timezone.now())
        with patch("django_tenants.utils.schema_context",
                   return_value=nullcontext()), \
                patch("accounts.models.DeliveryJob") as job_model, \
                patch("accounts.models.RideRequest") as ride_model, \
                patch("accounts.driver_gates.can_work_qs") as can_work, \
                patch("accounts.dispatch._order_customer_id",
                      return_value=None), \
                patch("accounts.cash_service.cod_blocked_map",
                      side_effect=RuntimeError("db")), \
                patch("menu.push._fan_out") as fan_out:
            job_model.Status.SEARCHING = "searching"
            job_model.ACTIVE_STATUSES = ["assigned"]
            job_model.objects.filter.return_value.first.return_value = job
            job_model.objects.filter.return_value.values_list.return_value = []
            ride_model.TERMINAL_STATUSES = {"completed", "cancelled"}
            ride_model.objects.filter.return_value.exclude.return_value.values_list.return_value = []
            can_work.return_value.filter.return_value.only.return_value = [cand]
            result = notify_online_drivers_new_job_sync(
                "Resto", offer={"job_id": 11, "collect_cash": True})
        self.assertEqual(result, 0)
        fan_out.assert_not_called()


class CarApprovalPendingTests(SimpleTestCase):
    def _car_approve(self, driver):
        from accounts.ride_views import AdminCarApprovalView

        req = APIRequestFactory().post(
            "/api/admin/drivers/7/car-approve/", {}, format="json")
        force_authenticate(req, user=SimpleNamespace(
            id=1, is_authenticated=True, is_superuser=True,
            is_platform_admin=True))
        with patch("accounts.ride_views._tx") as tx, \
                patch("accounts.ride_views.Customer") as cust_model:
            tx.atomic.return_value = nullcontext()
            cust_model.VEHICLE_TYPE_CAR = "car"
            cust_model.objects.get.return_value = driver
            cust_model.objects.select_for_update.return_value.filter.return_value.first.return_value = driver
            return AdminCarApprovalView.as_view()(req, driver_id=7)

    def test_pending_account_cannot_be_car_approved(self):
        driver = _driver(driver_approved=False,
                         driver_verification_status="pending")
        resp = self._car_approve(driver)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "driver_not_approved")

    def test_suspended_account_still_refused_first(self):
        driver = _driver(is_suspended=True,
                         driver_verification_status="suspended")
        resp = self._car_approve(driver)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "driver_suspended")


class AdminApprovePapersDefaultTests(SimpleTestCase):
    def test_missing_setting_still_requires_papers(self):
        from accounts.views import AdminDriverApprovalView

        driver = _driver(driver_approved=False,
                         driver_verification_status="pending")
        req = APIRequestFactory().post(
            "/api/admin/drivers/7/approve/", {}, format="json")
        force_authenticate(req, user=SimpleNamespace(
            id=1, is_authenticated=True, is_superuser=True,
            is_platform_admin=True))
        with patch("accounts.models.Customer") as cust_model, \
                patch("django.db.transaction.atomic",
                      return_value=nullcontext()), \
                patch("django.conf.settings", SimpleNamespace()), \
                patch("accounts.views._driver_papers_state",
                      return_value={"id": False, "licence": True,
                                    "insurance": True,
                                    "registration": True}):
            cust_model.objects.get.return_value = driver
            cust_model.objects.select_for_update.return_value.filter.return_value.first.return_value = driver
            resp = AdminDriverApprovalView.as_view()(req, driver_id=7)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "papers_incomplete")
        self.assertFalse(driver.driver_approved)


class RejectedDocsViewableTests(SimpleTestCase):
    def test_admin_can_mint_rejected_driver_doc(self):
        from accounts.private_media import AdminDriverDocViewUrlView

        driver = SimpleNamespace(
            id=7, is_driver=False,
            driver_licence_url="/media/uploads/private/driver-docs/x.jpg")
        req = APIRequestFactory().get("/api/admin/drivers/7/docs/licence/view/")
        with patch("accounts.models.Customer") as cust_model, \
                patch("accounts.private_media.mint_signed_url",
                      return_value="https://x/api/private-media/tok/") as mint:
            cust_model.objects.filter.return_value.first.return_value = driver
            resp = AdminDriverDocViewUrlView().get(req, 7, "licence")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mint.assert_called_once()

    def test_own_doc_mint_for_rejected_applicant(self):
        from accounts.private_media import DriverOwnDocViewUrlView

        driver = SimpleNamespace(
            id=7, is_driver=False, is_suspended=False,
            driver_licence_url="/media/uploads/private/driver-docs/x.jpg")
        req = APIRequestFactory().get("/api/driver/docs/licence/view/")
        req.session = {"customer_id": 7}
        with patch("accounts.models.Customer") as cust_model, \
                patch("accounts.private_media.mint_signed_url",
                      return_value="https://x/api/private-media/tok/"):
            cust_model.objects.filter.return_value.first.return_value = driver
            resp = DriverOwnDocViewUrlView().get(req, "licence")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)


class PaginationCapTests(SimpleTestCase):
    def test_driver_deliveries_huge_page_capped(self):
        from accounts.views import DriverDeliveriesView

        req = APIRequestFactory().get(
            "/api/driver/deliveries/?page=99999999999999999999")
        req.user = _driver()
        req.query_params = req.GET
        with patch("accounts.models.DeliveryJob") as job_model:
            job_model.Status.DELIVERED = "delivered"
            job_model.Status.FAILED = "failed"
            qs = job_model.objects.filter.return_value.order_by.return_value
            qs.__getitem__.return_value = []
            resp = DriverDeliveriesView().get(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["page"], 1000)
        self.assertEqual(resp.data["results"], [])
