"""Kepoli P1 fix C (21 Dec 2026): WS product gate, driver photo-proof /
COD cash, GPS spoofing, Darija push pools.

Unit-level (SimpleTestCase + mocks, no DB), mirroring test_driver_views.
"""
import asyncio
import unittest
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Customer
from accounts.views import DriverJobStatusUpdateView, DriverPositionUpdateView


def _noop_atomic(*args, **kwargs):
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


def _driver(**over):
    base = dict(
        id=1, name="Rider", phone="+212600000009", is_driver=True,
        driver_approved=True, is_driver_online=True,
        driver_verification_status="approved",
        driver_id_doc_url="https://x/id.jpg",
        driver_licence_url="https://x/lic.jpg",
        driver_insurance_url="https://x/ins.jpg",
        driver_registration_url="https://x/reg.jpg",
    )
    base.update(over)
    c = Customer(**base)
    c.save = MagicMock()
    return c


def _authed(req, customer):
    req.session = {}
    force_authenticate(req, user=customer)
    return req


# ── WS product gate ──────────────────────────────────────────────────────

class OwnerEventGateTests(SimpleTestCase):
    def test_order_pings_p2_plus_only_no_p1_pings(self):
        # Ruling 21 Dec 2026: P1 (menu_whatsapp) gets no pings, WhatsApp only.
        from realtime.consumers import owner_event_allowed
        self.assertFalse(owner_event_allowed("order.new", "menu_whatsapp"))
        self.assertFalse(owner_event_allowed("order.updated", "menu_whatsapp"))
        for product in ("online_ordering", "full_pos"):
            self.assertTrue(owner_event_allowed("order.new", product))
            self.assertTrue(owner_event_allowed("order.updated", product))

    def test_chat_and_waiter_blocked_below_p3(self):
        from realtime.consumers import owner_event_allowed
        for event in ("chat.message", "waiter.call", "waiter.call.ack"):
            self.assertFalse(owner_event_allowed(event, "menu_whatsapp"))
            self.assertFalse(owner_event_allowed(event, "online_ordering"))
            self.assertTrue(owner_event_allowed(event, "full_pos"))

    def test_unknown_event_fails_closed_below_p3(self):
        from realtime.consumers import owner_event_allowed
        self.assertFalse(owner_event_allowed("future.pos.event", "online_ordering"))
        self.assertFalse(owner_event_allowed(None, "menu_whatsapp"))


try:
    from channels.layers import get_channel_layer
    from channels.testing import WebsocketCommunicator
    from realtime import consumers as rt
    from realtime.consumers import OwnerConsumer
    from realtime.groups import tenant_group
    HAS_CHANNELS = True
except Exception:  # pragma: no cover
    HAS_CHANNELS = False


@unittest.skipUnless(HAS_CHANNELS, "channels not installed")
class OwnerConsumerProductGateTests(SimpleTestCase):
    def _run(self, product, events):
        async def main():
            tenant = SimpleNamespace(id=1, schema_name="resto_c")
            from accounts.models import User
            user = SimpleNamespace(
                is_authenticated=True, is_superuser=False, is_staff=False,
                is_platform_admin=False, tenant_id=1,
                role=User.Roles.TENANT_OWNER)
            app = OwnerConsumer.as_asgi()

            async def scoped(scope, receive, send):
                scope = dict(scope)
                scope.update({"tenant": tenant, "user": user})
                return await app(scope, receive, send)

            with patch.object(rt, "_tenant_product_code",
                              new=_async_value(product)):
                comm = WebsocketCommunicator(scoped, "/ws/owner/")
                connected, _ = await comm.connect()
                self.assertTrue(connected)
                got = []
                for event in events:
                    await get_channel_layer().group_send(
                        tenant_group("resto_c", "owner"),
                        {"type": "broadcast.message", "event": event,
                         "payload": {"body": "secret"}})
                    if await comm.receive_nothing(timeout=0.3):
                        got.append(None)
                    else:
                        got.append((await comm.receive_json_from(timeout=2))["event"])
                await comm.disconnect()
                return got
        return asyncio.run(main())

    def test_p2_socket_gets_order_ping_not_chat_or_waiter(self):
        got = self._run("online_ordering",
                        ["chat.message", "waiter.call", "order.new"])
        self.assertEqual(got, [None, None, "order.new"])

    def test_p3_socket_gets_chat_and_waiter(self):
        got = self._run("full_pos", ["chat.message", "waiter.call"])
        self.assertEqual(got, ["chat.message", "waiter.call"])


def _async_value(value):
    async def _fn(*args, **kwargs):
        return value
    return _fn


# ── Darija push pools ────────────────────────────────────────────────────

class DarijaPushPoolTests(SimpleTestCase):
    def test_ride_package_doc_pools_have_ary(self):
        from accounts import push
        self.assertIn("ary", push._RIDE_OFFER_MESSAGES)
        self.assertIn("ary", push._PACKAGE_OFFER_MESSAGES)
        self.assertIn("ary", push._DOC_EXPIRY_WARNING_MESSAGES)
        self.assertIn("ary", push._DOC_EXPIRED_MESSAGES)
        self.assertIn("ary", push._SHIFT_REMINDER_MESSAGES)
        for pool in (push._DOC_EXPIRY_WARNING_MESSAGES,
                     push._DOC_EXPIRED_MESSAGES):
            for kind in ("licence", "insurance"):
                self.assertTrue(pool["ary"][kind]["title"])
                self.assertTrue(pool["ary"][kind]["body"])

    def test_ary_driver_gets_darija_not_french(self):
        from accounts import push
        cust = SimpleNamespace(driver_locale="ary", locale="fr")
        loc = push._driver_push_locale(cust, push._RIDE_OFFER_MESSAGES)
        self.assertEqual(loc, "ary")
        title, body = push.shift_reminder_copy(cust, "08:00")
        self.assertIn("08:00", body)
        self.assertNotIn("Shift", title)


# ── GPS spoofing ─────────────────────────────────────────────────────────

class DriverPositionGateTests(SimpleTestCase):
    databases = {"default"}  # next3-C position row lock
    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.factory = APIRequestFactory()
        self.view = DriverPositionUpdateView.as_view()
        # Next3-C row lock: no locked row -> view judges the principal
        # (mock harness; a real pk=1 row in the test DB must not leak in).
        _lock_qs = MagicMock()
        _lock_qs.filter.return_value.first.return_value = None
        _patcher = patch.object(
            Customer.objects, "select_for_update", return_value=_lock_qs)
        _patcher.start()
        self.addCleanup(_patcher.stop)

    def _post(self, data, customer):
        req = self.factory.post("/api/driver/position/", data, format="json")
        return self.view(_authed(req, customer))

    def test_pending_driver_cannot_write_position(self):
        cust = _driver(driver_verification_status="pending")
        resp = self._post({"lat": 33.57, "lng": -7.58}, cust)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "pending_approval")
        cust.save.assert_not_called()

    def test_offline_driver_cannot_write_position(self):
        cust = _driver(is_driver_online=False)
        resp = self._post({"lat": 33.57, "lng": -7.58}, cust)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "driver_offline")

    def test_mock_and_bad_accuracy_refused(self):
        cust = _driver()
        resp = self._post({"lat": 33.57, "lng": -7.58, "is_mock": True}, cust)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "gps_mock_location")
        resp = self._post(
            {"lat": 33.57, "lng": -7.58, "accuracy_m": 2000}, cust)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "gps_accuracy_too_low")
        cust.save.assert_not_called()

    def test_teleport_refused_and_anchor_kept(self):
        cust = _driver()
        cust.driver_lat, cust.driver_lng = 33.57, -7.58  # Casablanca
        cust.driver_position_updated_at = timezone.now() - timedelta(minutes=2)
        resp = self._post({"lat": 35.77, "lng": -5.81}, cust)  # Tangier
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "gps_teleport")
        self.assertEqual(cust.driver_lat, 33.57)
        cust.save.assert_not_called()

    @patch("accounts.views._maybe_notify_restaurant_arrival")
    def test_plausible_fix_stored_with_accuracy(self, _arrival):
        cust = _driver()
        cust.driver_lat, cust.driver_lng = 33.57, -7.58
        cust.driver_position_updated_at = timezone.now() - timedelta(minutes=2)
        resp = self._post(
            {"lat": 33.58, "lng": -7.59, "accuracy_m": 12}, cust)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(cust.driver_position_accuracy_m, 12)


# ── Photo proof / COD cash / return lockout ─────────────────────────────

class PhotoProofCashTests(SimpleTestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.factory = APIRequestFactory()
        self.view = DriverJobStatusUpdateView.as_view()
        self._atomic = patch("django.db.transaction.atomic",
                             return_value=_noop_atomic())
        self._atomic.start()
        self.addCleanup(self._atomic.stop)

    def _job(self, **over):
        j = MagicMock()
        j.pk = j.id = 1
        j.status = over.get("status_val", "picked_up")
        j.tenant_id = 1
        j.order_number = "ORD-001"
        j.delivery_lat = over.get("delivery_lat", 33.5731)
        j.delivery_lng = over.get("delivery_lng", -7.5898)
        j.pickup_lat, j.pickup_lng = 33.58, -7.60
        j.pickup_handover_code = over.get("pickup_handover_code", "1234")
        j.pickup_code_attempts = over.get("pickup_code_attempts", 0)
        j.pickup_code_locked_until = over.get("pickup_code_locked_until")
        j.code_attempts = 0
        j.code_locked_until = None
        j.return_reason = "customer refused"
        j.business_type = "restaurant"
        j.cash_collected = Decimal("0")
        return j

    def _wire(self, mock_dj, job, reused=False):
        mock_dj.Status.PICKED_UP = "picked_up"
        mock_dj.Status.DELIVERED = "delivered"
        mock_dj.Status.FAILED = "failed"
        mock_dj.Status.AT_RESTAURANT = "at_restaurant"
        mock_dj.Status.RETURNING = "returning"
        mock_dj.Status.RETURNED = "returned"
        mock_dj.Status.ARRIVED_AT_CUSTOMER = "arrived_at_customer"
        mock_dj.Status.ASSIGNED = "assigned"
        mock_dj.Status.SEARCHING = "searching"
        mock_dj.FailureReason.CUSTOMER_NO_SHOW = "customer_no_show"
        mock_dj.objects.select_for_update.return_value.get.return_value = job
        mock_dj.objects.filter.return_value.exclude.return_value.exists.return_value = reused

    def _photo(self, data=b"\xff\xd8\xff\xe0proof-bytes"):
        from django.core.files.uploadedfile import SimpleUploadedFile
        return SimpleUploadedFile("proof.jpg", data, content_type="image/jpeg")

    def _patch(self, data, customer):
        req = self.factory.patch(
            "/api/driver/jobs/1/status/", data, format="multipart")
        return self.view(_authed(req, customer), job_id=1)

    def _delivered(self, data, job, customer, reused=False,
                   outstanding=Decimal("0")):
        """Run DELIVERED with tenant order stubbed to `outstanding` due."""
        with patch("accounts.models.DeliveryJob") as mock_dj, \
             patch("accounts.models.Customer.objects") as mock_cust, \
             patch("accounts.ride_views._save_driver_doc_image",
                   return_value="https://cdn.example/proof.jpg"), \
             patch("accounts.views._complete_delivered_order") as mock_done, \
             patch("accounts.views._order_delivery_code",
                   return_value=("code", "SECRET7")), \
             patch("accounts.views._serialize_delivery_job",
                   return_value={"id": 1, "status": "delivered"}), \
             patch("accounts.views._notify_customer_milestone"), \
             patch("tenancy.models.Tenant") as mock_tenant, \
             patch("menu.models.Order") as mock_order, \
             patch("menu.views._order_collected_net",
                   return_value=Decimal("0")), \
             patch("django_tenants.utils.schema_context"):
            self._wire(mock_dj, job, reused=reused)
            mock_cust.filter.return_value.exists.return_value = True
            mock_tenant.objects.filter.return_value.values_list.return_value.first.return_value = "schema1"
            mock_tenant.objects.filter.return_value.first.return_value = None
            order = MagicMock()
            order.total = outstanding
            mock_order.objects.filter.return_value.first.return_value = order
            resp = self._patch(data, customer)
            return resp, mock_done

    def test_photo_without_gps_refused_when_dropoff_pinned(self):
        cust = _driver()
        cust.driver_lat = cust.driver_lng = None
        cust.driver_position_updated_at = None
        resp, done = self._delivered(
            {"status": "delivered", "proof_photo": self._photo()},
            self._job(), cust)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "proof_photo_gps_required")
        done.assert_not_called()

    def test_photo_far_from_dropoff_refused(self):
        resp, done = self._delivered(
            {"status": "delivered", "proof_photo": self._photo(),
             "lat": "34.02", "lng": "-6.84"},  # Rabat, job in Casablanca
            self._job(), _driver())
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "proof_photo_gps_too_far")
        done.assert_not_called()

    def test_photo_reused_image_refused(self):
        resp, done = self._delivered(
            {"status": "delivered", "proof_photo": self._photo(),
             "lat": "33.5731", "lng": "-7.5898"},
            self._job(), _driver(), reused=True)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "proof_photo_reused")
        done.assert_not_called()

    def test_photo_at_door_completes_and_flags(self):
        job = self._job()
        resp, done = self._delivered(
            {"status": "delivered", "proof_photo": self._photo(),
             "lat": "33.5731", "lng": "-7.5898"},
            job, _driver())
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        done.assert_called_once()
        self.assertIn("photo_proof", job.delivery_review_flags)
        self.assertTrue(job.proof_photo_sha256)
        self.assertIsNotNone(job.proof_photo_at)

    def test_wrong_code_not_laundered_by_photo(self):
        resp, done = self._delivered(
            {"status": "delivered", "code": "WRONG9",
             "proof_photo": self._photo(),
             "lat": "33.5731", "lng": "-7.5898"},
            self._job(), _driver())
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "bad_delivery_code")
        done.assert_not_called()

    def test_short_cash_without_reason_refused(self):
        resp, done = self._delivered(
            {"status": "delivered", "code": "SECRET7",
             "cash_collected": "40"},
            self._job(), _driver(), outstanding=Decimal("100"))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "cash_short_reason_required")
        self.assertEqual(resp.data["cash_short_amount"], "60.00")
        done.assert_not_called()

    def test_short_cash_with_reason_completes_and_flags(self):
        job = self._job()
        resp, done = self._delivered(
            {"status": "delivered", "code": "SECRET7",
             "cash_collected": "40",
             "cash_short_reason": "customer had no change"},
            job, _driver(), outstanding=Decimal("100"))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        done.assert_called_once()
        self.assertEqual(job.cash_short_amount, Decimal("60.00"))
        self.assertIn("short_cash", job.delivery_review_flags)

    def test_return_code_shares_pickup_lockout(self):
        job = self._job(status_val="returning", pickup_code_attempts=4)
        with patch("accounts.models.DeliveryJob") as mock_dj, \
             patch("accounts.models.Customer.objects") as mock_cust:
            self._wire(mock_dj, job)
            mock_cust.filter.return_value.exists.return_value = True
            resp = self._patch(
                {"status": "returned", "return_code": "9999"}, _driver())
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "bad_return_code")
        self.assertEqual(job.pickup_code_attempts, 5)
        self.assertIsNotNone(job.pickup_code_locked_until)
        # Locked: even the right code now waits.
        job2 = self._job(
            status_val="returning",
            pickup_code_locked_until=timezone.now() + timedelta(minutes=5))
        with patch("accounts.models.DeliveryJob") as mock_dj, \
             patch("accounts.models.Customer.objects") as mock_cust:
            self._wire(mock_dj, job2)
            mock_cust.filter.return_value.exists.return_value = True
            resp = self._patch(
                {"status": "returned", "return_code": "1234"}, _driver())
        self.assertEqual(resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(resp.data["code"], "pickup_code_locked")
