"""Kepoli next10 Track C: sweep P1 cycle (next9-C residual + fresh).

Next9-C closed owner/admin redispatch + driver release, but the
sweep still auto-redispatched a stale assigned P1 job: rule (c)
offline/stale and rule (c2) pickup-SLA both re-entered SEARCHING
(offer/pool/accept refuse it, owner-alert cycle). Fresh: the sweep
backfill created/resurrected SEARCHING jobs for a P1 tenant whose
profile flag stayed on after downgrade. Now sweep stand-down lands
FAILED (owner decision, same as driver release) with no offer, and
backfill skips P1 tenants. P2 controls unchanged. Wallet OFF.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings

from accounts.management.commands.sweep_delivery_jobs import Command

_NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)


@contextmanager
def _noop_cm(*args, **kwargs):
    yield


def _job(**over):
    j = MagicMock()
    j.id = 1
    j.pk = 1
    j.tenant_id = 3
    j.order_number = "ORD-1"
    j.status = "assigned"
    j.driver_id = 99
    j.redispatch_count = 0
    j.assigned_at = _NOW - timedelta(minutes=40)
    j.created_at = _NOW - timedelta(minutes=50)
    j.at_restaurant_at = None
    j.food_ready_at = None
    j.owner_alerted_at = None
    j.failure_reason = ""
    j.failure_note = ""
    j.failed_at = None
    for k, v in over.items():
        setattr(j, k, v)
    return j


class SweepSlaP1Tests(SimpleTestCase):
    def _run(self, job, is_p1):
        alert_owner = MagicMock()
        with patch("accounts.models.DeliveryJob") as DJ, \
                patch("accounts.dispatch.offer_to_next_driver") as offer, \
                patch("accounts.delivery_service.tenant_is_p1",
                      return_value=is_p1), \
                patch("accounts.tasks.enqueue") as enqueue, \
                patch("django.db.transaction.atomic", _noop_cm):
            for name, val in [("SEARCHING", "searching"),
                              ("ASSIGNED", "assigned"),
                              ("AT_RESTAURANT", "at_restaurant"),
                              ("FAILED", "failed")]:
                setattr(DJ.Status, name, val)
            DJ.FailureReason.OTHER = "other"
            DJ.objects.filter.return_value.select_related.return_value = [job]
            (DJ.objects.select_for_update.return_value
                .filter.return_value.first.return_value) = job
            with override_settings(DELIVERY_PICKUP_SLA_MINUTES=15):
                count = Command()._release_idle_assigned_jobs(_NOW, alert_owner)
        return count, alert_owner, offer, enqueue

    def test_sla_release_p1_lands_failed_no_offer(self):
        job = _job()
        count, alert_owner, offer, enqueue = self._run(job, is_p1=True)
        self.assertEqual(count, 1)
        self.assertIsNone(job.driver)
        self.assertEqual(job.status, "failed")
        self.assertEqual(job.failed_at, _NOW)
        self.assertEqual(job.failure_reason, "other")
        offer.assert_not_called()
        alert_owner.assert_called_once()
        enqueue.assert_called_once()  # stood-down driver told

    def test_sla_release_p2_still_searching(self):
        job = _job()
        count, alert_owner, offer, _ = self._run(job, is_p1=False)
        self.assertEqual(count, 1)
        self.assertEqual(job.status, "searching")
        offer.assert_called_once_with(job.id)


class BackfillP1Tests(SimpleTestCase):
    def test_backfill_skips_p1_tenant(self):
        from decimal import Decimal

        tenant = MagicMock()
        tenant.id = 3
        tenant.schema_name = "t3"
        tenant.profile.platform_delivery_enabled = True
        tenant.profile.address = "1 Rue"
        tenant.profile.lat = 35.7
        tenant.profile.lng = -5.8
        tenant.profile.business_type = "restaurant"
        order = MagicMock()
        order.order_number = "ORD-9"
        order.delivery_address = "2 Ave"
        order.delivery_fee = Decimal("15.00")
        with patch("tenancy.models.Tenant") as Tenant, \
                patch("accounts.models.DeliveryJob") as DJ, \
                patch("menu.models.Order") as OrderM, \
                patch("tenancy.delivery_pricing.split_delivery_fee",
                      return_value={"driver_payout": Decimal("15.00"),
                                    "platform_commission": Decimal("0"),
                                    "commission_pct": Decimal("0")}), \
                patch("accounts.dispatch.start_dispatch") as dispatch, \
                patch("django_tenants.utils.schema_context", _noop_cm), \
                patch("accounts.delivery_service.tenant_is_p1",
                      return_value=True):
            Tenant.LifecycleStatus.ACTIVE = "active"
            chain = Tenant.objects.filter.return_value.exclude.return_value
            chain.select_related.return_value = [tenant]
            DJ.Status.SEARCHING = "searching"
            DJ.Status.CANCELLED = "cancelled"
            (DJ.objects.filter.return_value.exclude.return_value
                .values_list.return_value) = []
            OrderM.FulfillmentType.DELIVERY = "delivery"
            (OrderM.objects.filter.return_value.exclude.return_value
                .exclude.return_value) = [order]
            DJ.objects.get_or_create.return_value = (MagicMock(), True)
            count = Command()._backfill_missing_jobs(_NOW)
        self.assertEqual(count, 0)
        DJ.objects.get_or_create.assert_not_called()
        dispatch.assert_not_called()
