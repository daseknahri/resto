"""P2 Glovo-online hunt 19 Dec: accept SLA defaults + stage-based cancel."""
from datetime import timedelta
from types import SimpleNamespace

from django.test import SimpleTestCase
from django.utils import timezone

from menu.management.commands.escalate_stale_pending_orders import (
    DEFAULT_PENDING_SLA_MINUTES,
)
from menu.models import Order
from menu.views import _customer_can_cancel
from tenancy.models import Profile


def _order(status, *, since_min=None, eta_min=None, fulfillment="delivery"):
    now = timezone.now()
    return SimpleNamespace(
        status=status,
        fulfillment_type=fulfillment,
        status_updated_at=(now - timedelta(minutes=since_min)) if since_min is not None else None,
        estimated_ready_at=(now + timedelta(minutes=eta_min)) if eta_min is not None else None,
    ), now


class AcceptSlaDefaultsTests(SimpleTestCase):
    def test_platform_sla_is_five_minutes(self):
        self.assertEqual(DEFAULT_PENDING_SLA_MINUTES, 5)

    def test_new_tenant_auto_cancel_default_15(self):
        field = Profile._meta.get_field("pending_auto_cancel_minutes")
        self.assertEqual(field.default, 15)
        self.assertGreater(field.default, DEFAULT_PENDING_SLA_MINUTES)

    def test_no_response_reason_exists(self):
        self.assertEqual(Order.CancelReason.NO_RESPONSE, "no_response")


class CustomerCancelPolicyTests(SimpleTestCase):
    def test_pending_and_scheduled_free(self):
        for st in ("pending", "scheduled"):
            o, now = _order(st)
            self.assertTrue(_customer_can_cancel(o, now=now), st)

    def test_confirmed_grace_two_minutes(self):
        o, now = _order("confirmed", since_min=1)
        self.assertTrue(_customer_can_cancel(o, now=now))
        o, now = _order("confirmed", since_min=3, eta_min=15)
        self.assertFalse(_customer_can_cancel(o, now=now))

    def test_preparing_not_cancellable_on_time(self):
        o, now = _order("preparing", since_min=10, eta_min=10)
        self.assertFalse(_customer_can_cancel(o, now=now))

    def test_very_late_order_cancellable(self):
        for st in ("confirmed", "preparing", "ready"):
            o, now = _order(st, since_min=60, eta_min=-21)
            self.assertTrue(_customer_can_cancel(o, now=now), st)
        o, now = _order("preparing", since_min=60, eta_min=-19)
        self.assertFalse(_customer_can_cancel(o, now=now))

    def test_out_for_delivery_and_table_never(self):
        o, now = _order("out_for_delivery", eta_min=-60)
        self.assertFalse(_customer_can_cancel(o, now=now))
        o, now = _order("pending", fulfillment="table")
        self.assertFalse(_customer_can_cancel(o, now=now))

    def test_legacy_confirmed_without_timestamp_allowed(self):
        o, now = _order("confirmed")
        self.assertTrue(_customer_can_cancel(o, now=now))
