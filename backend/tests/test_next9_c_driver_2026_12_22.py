"""Kepoli next9 Track C (22 Dec 2026): driver/delivery/P1-gate.

Next8-C gated manual assign / pool list / dispatch offer for P1
(menu+WhatsApp, no platform delivery), but the redispatch cycle
stayed open: owner redispatch/unassign/confirm-return-redispatch
and admin redispatch/rejob re-entered SEARCHING for a P1 job that
pool+accept+dispatch then refuse/hide, so the row cycled until
refund-cancel. Driver release re-entered SEARCHING the same way.
Now: redispatch-shaped actions refuse 409 product_tier_blocked
before any mutation (refund_cancel / confirm_noshow / completing
an assigned delivery stay open), and a driver release on a P1 job
stands the driver down into FAILED (owner decision) instead of
SEARCHING. Unit-level mocks, no DB. Wallet OFF.
"""
from contextlib import nullcontext
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase


def _job(**over):
    base = dict(
        id=9, pk=9, status="failed", driver_id=None, driver=None,
        tenant_id=3, order_number="1001", picked_up_at=None,
        is_terminal=False, redispatch_count=0, resolution="",
        declined_by=[], is_open_pool=False, offered_to_id=None,
        offer_expires_at=None, return_confirmed_at=None,
        return_payout_amount=Decimal("10.00"), business_type="restaurant",
        save=MagicMock(),
    )
    base.update(over)
    return SimpleNamespace(**base)


def _p1_patches(product):
    tenant = SimpleNamespace(id=3, plan=SimpleNamespace(code="starter"))
    return (
        patch("tenancy.models.Tenant") ,
        patch("tenancy.menu_only.tenant_product_code", return_value=product),
        tenant,
    )


class OwnerRedispatchP1Tests(SimpleTestCase):
    def _run(self, action, product, job, data=None):
        from menu.views import OwnerDeliveryJobActionView

        order = SimpleNamespace(
            pk=1, id=1, status="ready", order_number="1001",
            payment_status="paid", save=MagicMock())
        req = SimpleNamespace(
            data={"action": action, **(data or {})},
            tenant=SimpleNamespace(id=3),
            user=SimpleNamespace(id=5))
        tenant_m, product_p, tenant = _p1_patches(product)
        with patch("menu.views._can_edit_tenant_order", return_value=True), \
                patch("menu.views._staff_clocked_in", return_value=True), \
                patch("menu.views._cross_branch_response", return_value=None), \
                patch("menu.views.Order") as order_m, \
                patch("accounts.models.DeliveryJob") as dj, \
                patch("django.db.transaction.atomic",
                      return_value=nullcontext()), \
                patch("accounts.delivery_service.job_noshow_paid",
                      return_value=False), \
                patch("accounts.dispatch.offer_to_next_driver"), \
                patch("accounts.delivery_service.should_restamp_food_ready_on_redispatch",
                      return_value=False), \
                patch("accounts.views._credit_driver_return") as credit_ret, \
                patch("accounts.tasks.enqueue"), \
                tenant_m as tm, product_p:
            for name in ("COMPLETED", "CANCELLED", "OUT_FOR_DELIVERY", "READY"):
                setattr(order_m.Status, name, name.lower())
            order_m.objects.filter.return_value.first.return_value = order
            order_m.objects.select_for_update.return_value.filter.return_value \
                .first.return_value = order
            for name in ("FAILED", "SEARCHING", "ASSIGNED", "AT_RESTAURANT",
                         "RETURNED"):
                setattr(dj.Status, name, name.lower())
            dj.Resolution.REDISPATCHED = "redispatched"
            dj.Resolution.RETURNED_REDISPATCHED = "returned_redispatched"
            dj.Resolution.RETURNED_REFUNDED = "returned_refunded"
            dj.objects.select_for_update.return_value.filter.return_value \
                .first.return_value = job
            tm.objects.filter.return_value.first.return_value = tenant
            resp = OwnerDeliveryJobActionView().post(req, 1)
            return resp, credit_ret

    def test_owner_redispatch_p1_refused_job_unchanged(self):
        job = _job()
        resp, _ = self._run("redispatch", "menu_whatsapp", job)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "product_tier_blocked")
        self.assertEqual(job.status, "failed")
        self.assertEqual(job.redispatch_count, 0)
        job.save.assert_not_called()

    def test_owner_unassign_p1_refused_driver_stays(self):
        job = _job(status="assigned", driver_id=7)
        resp, _ = self._run("unassign", "menu_whatsapp", job)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "product_tier_blocked")
        self.assertEqual(job.status, "assigned")
        self.assertEqual(job.driver_id, 7)

    def test_owner_confirm_return_redispatch_p1_refused_before_pay(self):
        job = _job(status="returned", driver_id=7)
        resp, credit_ret = self._run(
            "confirm_return", "menu_whatsapp", job,
            data={"outcome": "redispatch"})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "product_tier_blocked")
        self.assertEqual(job.status, "returned")
        credit_ret.assert_not_called()

    def test_owner_redispatch_p2_still_works(self):
        job = _job()
        resp, _ = self._run("redispatch", "online_ordering", job)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(job.status, "searching")


class AdminRedispatchP1Tests(SimpleTestCase):
    def _run(self, data, product, job):
        from accounts.views import AdminDeliveryJobActionView

        req = SimpleNamespace(
            data=data, user=SimpleNamespace(id=5))
        tenant_m, product_p, tenant = _p1_patches(product)
        with patch("accounts.models.DeliveryJob") as dj, \
                patch("django.db.transaction.atomic",
                      return_value=nullcontext()), \
                patch("accounts.views._read_admin_order_status",
                      return_value="ready"), \
                patch("accounts.delivery_service.job_noshow_paid",
                      return_value=False), \
                patch("accounts.dispatch.offer_to_next_driver"), \
                patch("sales.audit.log_admin_action"), \
                patch("accounts.views._serialize_delivery_job",
                      return_value={"id": 9}), \
                tenant_m as tm, product_p:
            for name in ("FAILED", "SEARCHING", "PICKED_UP",
                         "ARRIVED_AT_CUSTOMER", "RETURNING", "FROZEN",
                         "CANCELLED"):
                setattr(dj.Status, name, name.lower())
            dj.Resolution.FULFILLED_BY_OWNER = "fulfilled_by_owner"
            dj.Resolution.REDISPATCHED = "redispatched"
            dj.Resolution.ADMIN_CANCELLED = "admin_cancelled"
            dj.objects.select_for_update.return_value.get.return_value = job
            tm.objects.filter.return_value.first.return_value = tenant
            resp = AdminDeliveryJobActionView().post(req, 9)
            return resp

    def test_admin_redispatch_p1_refused(self):
        job = _job()
        resp = self._run({"action": "redispatch"}, "menu_whatsapp", job)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "product_tier_blocked")
        self.assertEqual(job.status, "failed")
        job.save.assert_not_called()

    def test_admin_rejob_p1_refused(self):
        job = _job(status="assigned", driver_id=7)
        resp = self._run(
            {"action": "cancel", "order_resolution": "rejob"},
            "menu_whatsapp", job)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "product_tier_blocked")
        self.assertEqual(job.status, "assigned")
        self.assertEqual(job.driver_id, 7)


class DriverReleaseP1Tests(SimpleTestCase):
    def _run(self, product):
        from accounts.delivery_service import release_delivery_job

        job = _job(status="assigned", driver_id=7)
        tenant_m, product_p, tenant = _p1_patches(product)
        with patch("django.db.transaction.atomic",
                   return_value=nullcontext()), \
                patch("accounts.models.DeliveryJob") as dj, \
                patch("accounts.delivery_config.release_exclusion_minutes",
                      return_value=15), \
                tenant_m as tm, product_p:
            dj.Status.ASSIGNED = "assigned"
            dj.Status.AT_RESTAURANT = "at_restaurant"
            dj.Status.SEARCHING = "searching"
            dj.Status.FAILED = "failed"
            dj.FailureReason.OTHER = "other"
            dj.objects.select_for_update.return_value.filter.return_value \
                .first.return_value = job
            tm.objects.filter.return_value.first.return_value = tenant
            result = release_delivery_job(9, 7, reason="too far")
            return result

    def test_release_p1_lands_failed_not_searching(self):
        job = self._run("menu_whatsapp")
        self.assertEqual(job.status, "failed")
        self.assertIsNone(job.driver)
        self.assertIsNotNone(job.failed_at)

    def test_release_p2_still_searching(self):
        job = self._run("online_ordering")
        self.assertEqual(job.status, "searching")
        self.assertIsNone(job.driver)
