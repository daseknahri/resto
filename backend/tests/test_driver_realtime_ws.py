"""Wave D-A — driver WebSocket channel + push seam (screen-off offer delivery).

DB-free (SimpleTestCase + mocks, in-memory channel layer), mirroring
test_realtime_consumer.py: the consumer's DB gate (_resolve_driver_id) is
patched for connect/group behaviour, and separately unit-tested for its
approved-driver rule with a mocked Customer queryset. Emit-point tests patch
the broadcast helpers; push tests capture _send_one calls.
"""
import asyncio
import json
import sys
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings
from django.utils import timezone

try:
    from channels.layers import get_channel_layer
    from channels.testing import WebsocketCommunicator

    from realtime import consumers as rt_consumers
    from realtime.consumers import DriverConsumer
    from realtime.groups import DRIVERS_POOL_GROUP, driver_group

    HAS_CHANNELS = True
except Exception:  # pragma: no cover
    HAS_CHANNELS = False


def _driver_app(session):
    app = DriverConsumer.as_asgi()

    async def application(scope, receive, send):
        scope = dict(scope)
        scope["session"] = session
        return await app(scope, receive, send)

    return application


@unittest.skipUnless(HAS_CHANNELS, "channels not installed")
class DriverConsumerTests(SimpleTestCase):
    def setUp(self):
        self._orig = rt_consumers._resolve_driver_id
        self._orig_online = rt_consumers._driver_is_online

        async def _allow(session_customer_id):
            return 7 if session_customer_id == 7 else None

        async def _online(driver_id):
            return driver_id == 7

        rt_consumers._resolve_driver_id = _allow
        # next2-C: offer_new frames re-check eligibility + online.
        rt_consumers._driver_is_online = _online

    def tearDown(self):
        rt_consumers._resolve_driver_id = self._orig
        rt_consumers._driver_is_online = self._orig_online

    def test_approved_driver_connects_gets_hello_and_offer(self):
        asyncio.run(self._ok())

    async def _ok(self):
        comm = WebsocketCommunicator(_driver_app({"customer_id": 7}), "/ws/driver/")
        connected, _ = await comm.connect()
        self.assertTrue(connected)
        hello = await comm.receive_json_from(timeout=2)
        self.assertEqual(hello["event"], "driver.connected")
        self.assertEqual(hello["payload"]["driver_id"], 7)
        await get_channel_layer().group_send(
            driver_group(7),
            {
                "type": "broadcast.message",
                "event": "offer_new",
                "payload": {"job_id": 42, "payout": "25.00", "cod_amount": "120.00"},
            },
        )
        msg = await comm.receive_json_from(timeout=2)
        self.assertEqual(msg["event"], "offer_new")
        self.assertEqual(msg["payload"]["job_id"], 42)
        self.assertEqual(msg["payload"]["payout"], "25.00")
        # Open-pool offers reach the same socket via the pool group.
        await get_channel_layer().group_send(
            DRIVERS_POOL_GROUP,
            {"type": "broadcast.message", "event": "offer_new", "payload": {"job_id": 43, "is_open_pool": True}},
        )
        msg = await comm.receive_json_from(timeout=2)
        self.assertEqual(msg["payload"]["job_id"], 43)
        await comm.disconnect()

    def test_other_drivers_offer_not_received(self):
        asyncio.run(self._isolation())

    async def _isolation(self):
        comm = WebsocketCommunicator(_driver_app({"customer_id": 7}), "/ws/driver/")
        connected, _ = await comm.connect()
        self.assertTrue(connected)
        await comm.receive_json_from(timeout=2)  # hello
        await get_channel_layer().group_send(
            driver_group(8),
            {"type": "broadcast.message", "event": "offer_new", "payload": {"job_id": 99}},
        )
        self.assertTrue(await comm.receive_nothing(timeout=1))
        await comm.disconnect()

    def test_anonymous_rejected(self):
        asyncio.run(self._rejected({}))

    def test_plain_customer_rejected(self):
        asyncio.run(self._rejected({"customer_id": 12345}))

    async def _rejected(self, session):
        comm = WebsocketCommunicator(_driver_app(session), "/ws/driver/")
        connected, _ = await comm.connect()
        self.assertFalse(connected)
        await comm.disconnect()


class ResolveDriverIdTests(SimpleTestCase):
    """The DB gate itself: approved + not suspended, fail-closed."""

    def _resolve(self, cust):
        # _resolve_driver_id is database_sync_to_async-wrapped; call the
        # underlying sync function through asyncio with a mocked queryset.
        mock_customer = MagicMock()
        mock_customer.objects.filter.return_value.first.return_value = cust
        with patch.dict(sys.modules, {}), patch(
            "accounts.models.Customer", mock_customer
        ), patch("django_tenants.utils.schema_context", MagicMock()):
            return asyncio.run(rt_consumers._resolve_driver_id(7))

    def test_approved_driver_resolves(self):
        # Vetted driver (21 Dec 2026): verification + papers authoritative.
        cust = SimpleNamespace(
            id=7, is_driver=True, driver_approved=True, is_suspended=False,
            driver_verification_status="approved",
            driver_id_doc_url="https://x/id.jpg",
            driver_licence_url="https://x/lic.jpg",
            driver_insurance_url="https://x/ins.jpg",
            driver_registration_url="https://x/reg.jpg",
            driver_licence_expiry=None, driver_insurance_expiry=None)
        self.assertEqual(self._resolve(cust), 7)

    def test_pending_revet_driver_rejected(self):
        cust = SimpleNamespace(
            id=7, is_driver=True, driver_approved=True, is_suspended=False,
            driver_verification_status="pending",
            driver_id_doc_url="https://x/id.jpg",
            driver_licence_url="https://x/lic.jpg",
            driver_insurance_url="https://x/ins.jpg",
            driver_registration_url="https://x/reg.jpg",
            driver_licence_expiry=None, driver_insurance_expiry=None)
        self.assertIsNone(self._resolve(cust))

    def test_unapproved_driver_rejected(self):
        cust = SimpleNamespace(id=7, is_driver=True, driver_approved=False, is_suspended=False)
        self.assertIsNone(self._resolve(cust))

    def test_non_driver_rejected(self):
        cust = SimpleNamespace(id=7, is_driver=False, driver_approved=False, is_suspended=False)
        self.assertIsNone(self._resolve(cust))

    def test_suspended_driver_rejected(self):
        cust = SimpleNamespace(id=7, is_driver=True, driver_approved=True, is_suspended=True)
        self.assertIsNone(self._resolve(cust))

    def test_missing_customer_rejected(self):
        self.assertIsNone(self._resolve(None))

    def test_no_session_customer_rejected_without_db(self):
        self.assertIsNone(asyncio.run(rt_consumers._resolve_driver_id(None)))


def _job(**kw):
    base = dict(
        id=42,
        tenant_id=1,
        order_number="ORD-42",
        driver_payout="25.00",
        delivery_fee="30.00",
        is_open_pool=False,
        offer_expires_at=timezone.now() + timedelta(seconds=60),
    )
    base.update(kw)
    return SimpleNamespace(**base)


class OfferPayloadTests(SimpleTestCase):
    def test_payload_shape_with_cod(self):
        from accounts.driver_realtime import offer_payload

        payload = offer_payload(_job(), restaurant_name="Chez Test", cod=(True, "120.00"))
        self.assertEqual(payload["job_id"], 42)
        self.assertEqual(payload["order_number"], "ORD-42")
        self.assertEqual(payload["restaurant_name"], "Chez Test")
        self.assertEqual(payload["payout"], "25.00")
        self.assertEqual(payload["delivery_fee"], "30.00")
        self.assertTrue(payload["collect_cash"])
        self.assertEqual(payload["cod_amount"], "120.00")
        self.assertFalse(payload["is_open_pool"])
        self.assertTrue(payload["offer_expires_at"])
        self.assertEqual(payload["deep_link"], "/driver?offer=42")

    def test_payload_prepaid_cod_zero_and_unknown_cod_none(self):
        from accounts.driver_realtime import offer_payload

        prepaid = offer_payload(_job(), cod=(False, "0"))
        self.assertFalse(prepaid["collect_cash"])
        self.assertEqual(prepaid["cod_amount"], "0")
        unknown = offer_payload(_job(), cod=(None, None))
        self.assertIsNone(unknown["collect_cash"])
        self.assertIsNone(unknown["cod_amount"])


class EmitPointTests(SimpleTestCase):
    def test_emit_offer_new_exclusive_goes_to_driver_group(self):
        from accounts import driver_realtime

        with patch("realtime.broadcast.broadcast_driver_event", return_value=True) as send:
            self.assertTrue(driver_realtime.emit_offer_new(7, {"job_id": 42}))
        send.assert_called_once_with(7, "offer_new", {"job_id": 42})

    def test_emit_offer_new_pool_goes_to_pool_group(self):
        from accounts import driver_realtime

        with patch("realtime.broadcast.broadcast_drivers_pool_event", return_value=True) as send:
            self.assertTrue(driver_realtime.emit_offer_new(None, {"job_id": 42}))
        send.assert_called_once_with("offer_new", {"job_id": 42})

    def test_emit_offer_cancelled_and_job_cancelled_and_hand_in(self):
        from accounts import driver_realtime

        with patch("realtime.broadcast.broadcast_driver_event", return_value=True) as send:
            driver_realtime.emit_offer_cancelled(7, job_id=42, order_number="ORD-42", reason="expired")
            driver_realtime.emit_job_cancelled(7, order_number="ORD-42")
            driver_realtime.emit_hand_in_confirmed(7, "120.00")
        events = [c.args[1] for c in send.call_args_list]
        self.assertEqual(events, ["offer_cancelled", "job_cancelled", "hand_in_confirmed"])
        self.assertEqual(send.call_args_list[0].args[2]["reason"], "expired")
        self.assertEqual(send.call_args_list[2].args[2]["amount"], "120.00")

    def test_dispatch_do_push_emits_ws_then_push_with_payload(self):
        from accounts import dispatch

        payload = {"job_id": 42, "payout": "25.00"}
        with patch("accounts.dispatch._tenant_name", return_value="Chez Test"), patch(
            "accounts.driver_realtime.offer_payload_for_job", return_value=payload
        ), patch("accounts.driver_realtime.emit_offer_new") as emit, patch(
            "accounts.push.push_job_offer_to_driver"
        ) as push:
            dispatch._do_push(("offer", 7), tenant_id=1, job_id=42)
        emit.assert_called_once_with(7, payload)
        push.assert_called_once_with(7, "Chez Test", offer=payload)

    def test_dispatch_do_push_broadcast_emits_pool(self):
        from accounts import dispatch

        payload = {"job_id": 42, "is_open_pool": True}
        with patch("accounts.dispatch._tenant_name", return_value="Chez Test"), patch(
            "accounts.driver_realtime.offer_payload_for_job", return_value=payload
        ), patch("accounts.driver_realtime.emit_offer_new") as emit, patch(
            "accounts.push.push_new_job_to_drivers"
        ) as push:
            dispatch._do_push(("broadcast",), tenant_id=1, job_id=42)
        emit.assert_called_once_with(None, payload)
        push.assert_called_once_with("Chez Test", offer=payload)

    def test_cancelled_task_emits_ws_before_push(self):
        from accounts.tasks import driver_job_cancelled

        order = []
        with patch(
            "accounts.driver_realtime.emit_job_cancelled",
            side_effect=lambda *a, **k: order.append("ws"),
        ), patch(
            "accounts.push.notify_driver_job_cancelled_sync",
            side_effect=lambda *a, **k: order.append("push"),
        ):
            driver_job_cancelled.run(7, "ORD-42")
        self.assertEqual(order, ["ws", "push"])


class OfferPushTests(SimpleTestCase):
    def _offer(self, **kw):
        from accounts.driver_realtime import offer_payload

        return offer_payload(_job(**kw), restaurant_name="Chez Test", cod=(True, "120.00"))

    def _run_offer_push(self, offer):
        from accounts import push as push_mod

        sub = SimpleNamespace(id=1, customer_id=7, endpoint="https://push.example/x", p256dh="k", auth="a")
        cust = SimpleNamespace(
            id=7, locale="en", is_driver=True, is_suspended=False,
            driver_approved=True, is_driver_online=True,
            driver_verification_status="approved",
            driver_id_doc_url="id", driver_licence_url="lic",
            driver_insurance_url="ins", driver_registration_url="reg",
            driver_licence_expiry=None, driver_insurance_expiry=None)
        sent = {}

        def fake_send_one(endpoint, p256dh, auth, title, body, url, extra=None, ttl=120):
            sent.update(title=title, body=body, url=url, extra=extra, ttl=ttl)
            return "ok"

        mock_customer = MagicMock()
        mock_customer.objects.filter.return_value.first.return_value = cust
        mock_subs = MagicMock()
        mock_subs.objects.filter.return_value = [sub]
        mock_job = MagicMock()
        mock_job.Status.SEARCHING = "searching"
        mock_job.objects.filter.return_value.first.return_value = SimpleNamespace(
            status="searching", offered_to_id=7, driver_id=None)
        with patch("accounts.models.Customer", mock_customer), patch(
            "accounts.models.CustomerPushSubscription", mock_subs
        ), patch("accounts.models.DeliveryJob", mock_job), patch(
            "menu.push._send_one", fake_send_one), patch(
            "django_tenants.utils.schema_context", MagicMock()
        ), patch("accounts.notifications.record_notification", MagicMock()):
            result = push_mod.notify_driver_job_offer_sync(7, "Chez Test", offer=offer)
        return result, sent

    def test_offer_push_carries_payout_cod_expiry_deep_link(self):
        result, sent = self._run_offer_push(self._offer())
        self.assertEqual(result, 1)
        self.assertIn("25.00 MAD", sent["body"])
        self.assertIn("COD 120.00 MAD", sent["body"])
        self.assertEqual(sent["url"], "/driver?offer=42")
        self.assertEqual(sent["extra"]["tag"], "driver-job-ORD-42")
        self.assertTrue(sent["extra"]["require_interaction"])
        self.assertEqual(sent["extra"]["job_id"], 42)
        self.assertEqual(sent["extra"]["cod_amount"], "120.00")
        self.assertGreater(sent["ttl"], 0)
        self.assertLessEqual(sent["ttl"], 60)

    def test_stale_offer_push_dropped(self):
        stale = self._offer(offer_expires_at=timezone.now() - timedelta(seconds=5))
        result, sent = self._run_offer_push(stale)
        self.assertEqual(result, 0)
        self.assertEqual(sent, {})

    def test_send_one_merges_extra_and_ttl(self):
        from menu import push as menu_push

        captured = {}

        def fake_webpush(**kwargs):
            captured.update(kwargs)

        fake_module = SimpleNamespace(webpush=fake_webpush)
        with override_settings(
            VAPID_PRIVATE_KEY="private", VAPID_PUBLIC_KEY="public", VAPID_ADMIN_EMAIL="a@b.c"
        ), patch.dict(sys.modules, {"pywebpush": fake_module}):
            result = menu_push._send_one(
                "https://push.example/x", "k", "a", "T", "B", "/driver?offer=42",
                extra={"tag": "driver-job-ORD-42", "job_id": 42}, ttl=45,
            )
        self.assertEqual(result, "ok")
        data = json.loads(captured["data"])
        self.assertEqual(data["url"], "/driver?offer=42")
        self.assertEqual(data["tag"], "driver-job-ORD-42")
        self.assertEqual(data["job_id"], 42)
        self.assertEqual(captured["ttl"], 45)

    def test_send_one_without_vapid_keys_noops(self):
        from menu import push as menu_push

        with override_settings(VAPID_PRIVATE_KEY="", VAPID_PUBLIC_KEY=""):
            self.assertEqual(
                menu_push._send_one("https://push.example/x", "k", "a", "T", "B", "/driver"),
                "error",
            )


class VapidStatusViewTests(SimpleTestCase):
    def _get(self):
        from accounts.views import CustomerPushVapidKeyView

        view = CustomerPushVapidKeyView()
        return view.get(SimpleNamespace()).data

    def test_enabled_requires_both_keys(self):
        with override_settings(VAPID_PUBLIC_KEY="pub", VAPID_PRIVATE_KEY=""):
            self.assertFalse(self._get()["enabled"])
        with override_settings(VAPID_PUBLIC_KEY="", VAPID_PRIVATE_KEY="priv"):
            self.assertFalse(self._get()["enabled"])
        with override_settings(VAPID_PUBLIC_KEY="pub", VAPID_PRIVATE_KEY="priv"):
            data = self._get()
            self.assertTrue(data["enabled"])
            self.assertEqual(data["public_key"], "pub")
