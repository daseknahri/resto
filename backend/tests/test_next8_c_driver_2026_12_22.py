"""Kepoli next8 Track C (22 Dec 2026): driver/delivery/P1-gate.

Next7-C gated P1 (menu+WhatsApp) at accept + admin-create, but
three doors stayed open for a job predating a downgrade:
1. Manual assign (owner + admin share delivery_service) could
   assign/reassign a named driver to a P1 tenant's job.
2. The driver pool list still listed P1 jobs (payout/distance/
   quarter visible; accept then 409s).
3. Dispatch offer_to_next_driver returned early for P1 without
   closing a stale open pool / exclusive offer, so the job stayed
   pool-visible indefinitely.
Active (already-assigned) jobs are untouched: a downgrade mid-
delivery must not strand food with a driver.
Unit-level (SimpleTestCase + mocks, no DB). Wallet OFF.
"""
from contextlib import nullcontext
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from django.utils import timezone


def _driver(**over):
    base = dict(
        id=7, pk=7, is_driver=True, is_suspended=False,
        driver_approved=True, is_driver_online=True,
        driver_verification_status="approved",
        driver_vehicle_type="car", driver_car_approved=True,
        driver_lat=33.5, driver_lng=-7.6,
        driver_position_updated_at=timezone.now(),
        driver_position_accuracy_m=10,
        driver_rejected_at=None, name="Driver One",
        phone="0600000001", phone_verified=True,
        save=MagicMock(),
    )
    base.update(over)
    return SimpleNamespace(**base)


def _job(**over):
    base = dict(
        id=9, pk=9, status="searching", driver_id=None, tenant_id=3,
        order_number="1001", picked_up_at=None, is_terminal=False,
        expected_cash_due=Decimal("0"), declined_by=[],
        released_by_driver_id=None, release_exclusion_until=None,
        is_open_pool=True, offered_to_id=7,
        offer_expires_at=timezone.now(), save=MagicMock(),
    )
    base.update(over)
    return SimpleNamespace(**base)


class ManualAssignP1Tests(SimpleTestCase):
    def _run(self, product):
        from accounts.delivery_service import manual_assign_delivery_job

        job, driver = _job(), _driver()
        tenant = SimpleNamespace(id=3, plan=SimpleNamespace(code="starter"))
        with patch("django.db.transaction.atomic",
                   return_value=nullcontext()), \
                patch("accounts.models.DeliveryJob") as dj, \
                patch("accounts.models.Customer") as cust_m, \
                patch("accounts.models.RideRequest") as rr, \
                patch("accounts.delivery_service.job_noshow_paid",
                      return_value=False), \
                patch("accounts.dispatch._order_status",
                      return_value="confirmed"), \
                patch("accounts.dispatch._order_collects_cash",
                      return_value=False), \
                patch("accounts.dispatch._order_customer_id",
                      return_value=None), \
                patch("accounts.driver_gates.driver_can_work",
                      return_value=(True, "", {})), \
                patch("accounts.delivery_scale.active_jobs_for",
                      return_value=[]), \
                patch("accounts.delivery_scale.stack_compatibility",
                      return_value=(True, "", {})), \
                patch("tenancy.models.Tenant") as tenant_m, \
                patch("tenancy.menu_only.tenant_product_code",
                      return_value=product):
            for name in ("FROZEN", "ASSIGNED", "AT_RESTAURANT", "PICKED_UP",
                         "ARRIVED_AT_CUSTOMER", "RETURNING", "FAILED"):
                setattr(dj.Status, name, name.lower())
            dj.objects.select_for_update.return_value.filter.return_value \
                .first.return_value = job
            cust_m.objects.select_for_update.return_value.filter.return_value \
                .first.return_value = driver
            rr.objects.filter.return_value.exclude.return_value \
                .exists.return_value = False
            rr.TERMINAL_STATUSES = {"completed", "cancelled"}
            tenant_m.objects.filter.return_value.first.return_value = tenant
            return manual_assign_delivery_job(9, 7), job

    def test_manual_assign_p1_refused(self):
        from accounts.delivery_service import DeliveryActionError

        with self.assertRaises(DeliveryActionError) as ctx:
            self._run("menu_whatsapp")
        self.assertEqual(ctx.exception.code, "product_tier_blocked")

    def test_manual_assign_p2_still_assigns(self):
        (job, _prev), _ = self._run("online_ordering")
        self.assertEqual(job.status, "assigned")
        self.assertEqual(job.driver.id, 7)


class DispatchP1PoolCloseTests(SimpleTestCase):
    def test_offer_closes_stale_pool_for_p1(self):
        from accounts.dispatch import offer_to_next_driver

        job = _job()
        tenant = SimpleNamespace(id=3, plan=SimpleNamespace(code="starter"))
        with patch("django.db.transaction.atomic",
                   return_value=nullcontext()), \
                patch("accounts.models.DeliveryJob") as dj, \
                patch("tenancy.models.Tenant") as tenant_m, \
                patch("tenancy.menu_only.tenant_product_code",
                      return_value="menu_whatsapp"):
            dj.Status.SEARCHING = "searching"
            dj.objects.select_for_update.return_value.filter.return_value \
                .first.return_value = job
            tenant_m.objects.filter.return_value.first.return_value = tenant
            result = offer_to_next_driver(9)
        self.assertIsNone(result)
        self.assertFalse(job.is_open_pool)
        self.assertIsNone(job.offered_to)
        self.assertIsNone(job.offer_expires_at)
        job.save.assert_called()


class PoolListP1Tests(SimpleTestCase):
    def test_pool_list_hides_p1_pending_keeps_active(self):
        from accounts.views import DriverJobListView
        from rest_framework.test import APIRequestFactory

        driver = _driver()
        p1_job = _job(id=9, pk=9, tenant_id=3, offered_to_id=None,
                      is_open_pool=True)
        p2_job = _job(id=10, pk=10, tenant_id=4, order_number="1002",
                      offered_to_id=None, is_open_pool=True)
        active_job = _job(id=11, pk=11, tenant_id=3, status="assigned",
                          driver_id=7, order_number="1003")

        def _qs(rows):
            qs = MagicMock()
            qs.select_related.return_value = rows
            qs.filter.return_value = qs
            qs.exclude.return_value = qs
            qs.__getitem__ = lambda self, sl: rows[sl]
            return qs

        req = APIRequestFactory().get("/api/driver/jobs/")
        req.user = driver  # direct get(): IsCustomer needs a real row
        with patch("accounts.models.DeliveryJob") as dj, \
                patch("accounts.driver_gates.driver_can_work",
                      return_value=(True, "", {})), \
                patch("accounts.views._tenant_is_p1",
                      side_effect=lambda tid: tid == 3), \
                patch("accounts.views._job_order_summaries",
                      return_value={}), \
                patch("accounts.views._batch_business_types",
                      return_value={}), \
                patch("accounts.views._batch_restaurant_phones",
                      return_value={}), \
                patch("accounts.views._serialize_delivery_job",
                      side_effect=lambda j, **kw: {"id": j.id}), \
                patch("accounts.views._driver_cash_payload",
                      return_value={}), \
                patch("accounts.views._driver_scale_payload",
                      return_value={}), \
                patch("accounts.delivery_config.load_config",
                      return_value={}), \
                patch("accounts.delivery_config.delivery_config_payload",
                      return_value={}), \
                patch("accounts.delivery_scale.driver_rating_map",
                      return_value={}), \
                patch("accounts.delivery_scale.shift_windows_for",
                      return_value=[]), \
                patch("accounts.delivery_scale.shift_blocks_online",
                      return_value=False), \
                patch("accounts.delivery_scale.dispatch_eligibility",
                      return_value=(True, "", {})):
            for name in ("ASSIGNED", "AT_RESTAURANT", "PICKED_UP",
                         "ARRIVED_AT_CUSTOMER", "RETURNING", "FROZEN",
                         "SEARCHING"):
                setattr(dj.Status, name, name.lower())
            # filter() calls: active, exclusive, rest (in order).
            dj.objects.filter.side_effect = [
                _qs([active_job]), _qs([]), _qs([p1_job, p2_job])]
            resp = DriverJobListView().get(req)
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", None))
        pending_ids = [row["id"] for row in resp.data["pending"]]
        active_ids = [row["id"] for row in resp.data["active"]]
        self.assertEqual(pending_ids, [10])
        self.assertEqual(active_ids, [11])
