"""
Tests for advance/scheduled orders (Phase 3.1).

Covers the pure decision logic — no DB:
  - _validate_scheduled_for: ASAP passthrough, dine-in refusal, lead/horizon
    bounds, business-hours enforcement, and the happy path.
  - _within_business_hours: schedule-aware open/closed checks.
  - _customer_can_cancel: a SCHEDULED pickup/delivery order is cancellable.
  - OwnerOrderStatusUpdateView._allowed_transitions: SCHEDULED → {PENDING, CANCELLED}.

All unit-level (SimpleTestCase + lightweight stand-ins).
"""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch


def _sc_cm():
    """No-op schema_context for command tests."""
    import contextlib
    return contextlib.nullcontext()

from django.test import SimpleTestCase
from django.utils import timezone

from menu.models import Order
from menu.views import (
    _validate_scheduled_for,
    _within_business_hours,
    _customer_can_cancel,
    OwnerOrderStatusUpdateView,
)

PICKUP = Order.FulfillmentType.PICKUP
DELIVERY = Order.FulfillmentType.DELIVERY
TABLE = Order.FulfillmentType.TABLE

_ALWAYS_OPEN = {d: {"enabled": True, "open": "00:00", "close": "23:59"}
                for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}
_ALWAYS_CLOSED = {d: {"enabled": True, "open": "00:00", "close": "00:00"}
                  for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")}


def _profile(schedule=None, tz="UTC"):
    # No schedule configured → scheduling is unconstrained by hours.
    return SimpleNamespace(business_hours_schedule=schedule or {}, timezone=tz)


class ValidateScheduledForTests(SimpleTestCase):
    def setUp(self):
        # Hold the ClosureDate lookup neutral (no DB) — default "not a closure date".
        p = patch("menu.views.is_closure_date", return_value=False)
        self.closure = p.start()
        self.addCleanup(p.stop)

    def test_none_passes_through_as_asap(self):
        self.assertEqual(_validate_scheduled_for(_profile(), PICKUP, None), (None, None))

    def test_dine_in_is_refused(self):
        when = timezone.now() + timedelta(hours=2)
        dt, err = _validate_scheduled_for(_profile(), TABLE, when)
        self.assertIsNone(dt)
        self.assertEqual(err, "schedule_not_supported")

    def test_too_soon_is_refused(self):
        when = timezone.now() + timedelta(minutes=10)  # < 30 min lead
        dt, err = _validate_scheduled_for(_profile(), PICKUP, when)
        self.assertIsNone(dt)
        self.assertEqual(err, "schedule_too_soon")

    def test_too_far_is_refused(self):
        when = timezone.now() + timedelta(days=20)  # > 14 day horizon
        dt, err = _validate_scheduled_for(_profile(), DELIVERY, when)
        self.assertIsNone(dt)
        self.assertEqual(err, "schedule_too_far")

    def test_valid_when_no_schedule_configured(self):
        when = timezone.now() + timedelta(hours=3)
        dt, err = _validate_scheduled_for(_profile(), PICKUP, when)
        self.assertIsNone(err)
        self.assertEqual(dt, when)

    def test_refused_when_outside_business_hours(self):
        when = timezone.now() + timedelta(days=1)
        dt, err = _validate_scheduled_for(_profile(_ALWAYS_CLOSED), PICKUP, when)
        self.assertIsNone(dt)
        self.assertEqual(err, "schedule_closed")

    def test_valid_inside_business_hours(self):
        # Pick a midday instant so the always-open window safely contains it.
        when = (timezone.now() + timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
        dt, err = _validate_scheduled_for(_profile(_ALWAYS_OPEN), DELIVERY, when)
        self.assertIsNone(err)
        self.assertEqual(dt, when)

    # ── Holiday / closure dates ────────────────────────────────────────────────
    # The closed storefront steers customers to "Schedule for later"; a requested time on
    # an owner-declared closure day must be refused, or it would be accepted, prepaid, and
    # released to the kitchen on the holiday. Shared by the direct AND marketplace flows
    # (both call _validate_scheduled_for), so this is the single seam under test.

    def test_refused_on_a_closure_date_when_no_schedule_configured(self):
        self.closure.return_value = True
        when = timezone.now() + timedelta(days=2)
        dt, err = _validate_scheduled_for(_profile(), PICKUP, when)
        self.assertIsNone(dt)
        self.assertEqual(err, "schedule_closed")

    def test_refused_on_a_closure_date_even_inside_the_schedule_window(self):
        self.closure.return_value = True
        when = (timezone.now() + timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
        dt, err = _validate_scheduled_for(_profile(_ALWAYS_OPEN), DELIVERY, when)
        self.assertIsNone(dt)
        self.assertEqual(err, "schedule_closed")

    def test_closure_lookup_receives_the_scheduled_instants_tenant_local_date(self):
        # 23:30 UTC two days out is already the NEXT calendar day in Tokyo (UTC+9): the
        # closure lookup must use the tenant-local date of the SCHEDULED instant, not the
        # server/UTC date and not "today".
        when = (timezone.now() + timedelta(days=2)).replace(hour=23, minute=30, second=0, microsecond=0)
        dt, err = _validate_scheduled_for(_profile(tz="Asia/Tokyo"), PICKUP, when)
        self.assertIsNone(err)
        self.closure.assert_called_once_with(when.date() + timedelta(days=1))

    def test_open_day_with_no_closure_is_accepted(self):
        self.closure.return_value = False
        when = timezone.now() + timedelta(days=2)
        dt, err = _validate_scheduled_for(_profile(), PICKUP, when)
        self.assertIsNone(err)
        self.assertEqual(dt, when)

    def test_closure_lookup_skipped_when_an_earlier_check_already_refused(self):
        when = timezone.now() + timedelta(minutes=10)  # too soon
        dt, err = _validate_scheduled_for(_profile(), PICKUP, when)
        self.assertEqual(err, "schedule_too_soon")
        self.closure.assert_not_called()


class WithinBusinessHoursTests(SimpleTestCase):
    def test_no_schedule_is_always_within(self):
        self.assertTrue(_within_business_hours(_profile(), timezone.now() + timedelta(days=1)))

    def test_all_days_disabled_is_unconstrained(self):
        sched = {d: {"enabled": False, "open": "09:00", "close": "17:00"} for d in _ALWAYS_OPEN}
        self.assertTrue(_within_business_hours(_profile(sched), timezone.now() + timedelta(days=1)))

    def test_closed_window_rejects(self):
        when = (timezone.now() + timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
        self.assertFalse(_within_business_hours(_profile(_ALWAYS_CLOSED), when))


class CustomerCanCancelScheduledTests(SimpleTestCase):
    def test_scheduled_pickup_is_cancellable(self):
        o = Order(status=Order.Status.SCHEDULED, fulfillment_type=PICKUP)
        self.assertTrue(_customer_can_cancel(o))

    def test_scheduled_delivery_is_cancellable(self):
        o = Order(status=Order.Status.SCHEDULED, fulfillment_type=DELIVERY)
        self.assertTrue(_customer_can_cancel(o))

    def test_scheduled_dine_in_is_not_cancellable(self):
        o = Order(status=Order.Status.SCHEDULED, fulfillment_type=TABLE)
        self.assertFalse(_customer_can_cancel(o))


class ReleaseScheduledMirrorTests(SimpleTestCase):
    """Wave M M-04: scheduled release stamps food_ready_at on the job it
    creates for a released delivery order. R6-13: release honours the
    restaurant's auto-accept flag."""

    def _run(self, auto_accept, create_side_effect=None, existing_job=None):
        """Run the release command over one due delivery order; return the
        claim update kwargs, the ETA call kwargs, the food-ready mirror mock
        and the order mock."""
        from decimal import Decimal
        from django.utils import timezone
        from menu.management.commands.release_scheduled_orders import Command

        tenant = MagicMock()
        tenant.id = 7
        tenant.schema_name = "resto7"
        tenant.slug = "bistro"
        tenant.name = "Bistro"
        tenant.profile = MagicMock()
        tenant.profile.auto_accept_orders = auto_accept
        tenant.profile.whatsapp = ""
        tenant.profile.phone = ""

        order = MagicMock()
        order.pk = 11
        order.order_number = "ORD-S1"
        order.scheduled_for = timezone.now()
        order.status = "scheduled"
        order.fulfillment_type = "delivery"
        order.customer_name = "A"
        order.total = Decimal("50")
        order.currency = "MAD"
        order.delivery_address = "2 Ave"
        order.delivery_lat = 35.71
        order.delivery_lng = -5.81
        order.delivery_fee = Decimal("15")

        with patch("menu.management.commands.release_scheduled_orders.Tenant") as TenantM, \
                patch("menu.models.Order") as OrderM, \
                patch("menu.management.commands.release_scheduled_orders.schema_context", side_effect=lambda *a, **k: _sc_cm()), \
                patch("menu.views._placement_eta_minutes", return_value=25) as eta_mock, \
                patch("menu.views._delivery_job_ready_minutes", return_value=25), \
                patch("menu.views._broadcast_order_change"), \
                patch("menu.push.push_new_order"), \
                patch("accounts.models.DeliveryJob") as DJ, \
                patch("tenancy.delivery_pricing.split_delivery_fee", return_value={
                    "driver_payout": Decimal("10"), "platform_commission": Decimal("0"),
                    "commission_pct": Decimal("0")}), \
                patch("accounts.dispatch.start_dispatch") as sd_mock, \
                patch("accounts.delivery_service.set_delivery_job_food_ready") as mirror, \
                patch("accounts.tasks.enqueue") as enqueue_mock, \
                patch("accounts.notifications.record_notification") as record_mock:
            TenantM.LifecycleStatus.ACTIVE = "active"
            (TenantM.objects.filter.return_value.exclude.return_value
                .select_related.return_value) = [tenant]
            OrderM.Status.SCHEDULED = "scheduled"
            OrderM.Status.PENDING = "pending"
            OrderM.Status.CONFIRMED = "confirmed"
            OrderM.FulfillmentType.DELIVERY = "delivery"
            OrderM.objects.filter.return_value.order_by.return_value.__getitem__.return_value = [order]
            OrderM.objects.filter.return_value.update.return_value = 1
            DJ.Status.SEARCHING = "searching"
            DJ.Status.FAILED = "failed"
            if create_side_effect is not None:
                DJ.objects.create.side_effect = create_side_effect
            if existing_job is not None:
                DJ.objects.filter.return_value.first.return_value = existing_job
            cmd = Command()
            cmd.stdout = MagicMock()
            cmd.style = MagicMock()
            cmd.handle(dry_run=False)
            return {
                "update_kwargs": OrderM.objects.filter.return_value.update.call_args[1],
                "eta_kwargs": eta_mock.call_args[1],
                "mirror": mirror,
                "order": order,
                "start_dispatch": sd_mock,
                "enqueue": enqueue_mock,
                "record_notification": record_mock,
            }

    def test_release_delivery_stamps_food_ready(self):
        out = self._run(auto_accept=False)
        out["mirror"].assert_called_once_with(7, "ORD-S1", 25)

    def test_release_auto_accepts_when_flag_on(self):
        """R6-13: auto-accept restaurant → SCHEDULED releases straight to
        CONFIRMED with the ETA quoted up front (default_prep_minutes)."""
        out = self._run(auto_accept=True)
        self.assertEqual(out["update_kwargs"]["status"], "confirmed")
        self.assertEqual(out["update_kwargs"]["estimated_ready_minutes"], 25)
        self.assertEqual(out["eta_kwargs"], {"auto_accept": True})
        self.assertEqual(out["order"].status, "confirmed")

    def test_release_stays_pending_when_flag_off(self):
        """R6-13: flag off → exact current behaviour: PENDING, ETA quoted the
        placement way (no auto-accept bump)."""
        out = self._run(auto_accept=False)
        self.assertEqual(out["update_kwargs"]["status"], "pending")
        self.assertEqual(out["eta_kwargs"], {"auto_accept": False})
        self.assertEqual(out["order"].status, "pending")

    # ── R8-10: release IntegrityError path on a FAILED existing job ─────────

    def test_release_failed_job_is_reset_and_dispatched(self):
        """R8-10: SCHEDULED order with an existing FAILED job → release → job
        reset to SEARCHING like a redispatch (driver/failed_at/failure cleared,
        resolution blank, arrival flag reset, redispatch_count bumped) and then
        dispatched with a live offer + push; order released normally."""
        from datetime import timedelta
        from django.db import IntegrityError
        from django.utils import timezone
        existing = MagicMock()
        existing.id = 77
        existing.status = "failed"
        existing.driver = MagicMock()
        existing.redispatch_count = 0
        existing.picked_up_at = None
        existing.failed_at = timezone.now() - timedelta(minutes=10)
        existing.failure_reason = "customer_no_show"
        existing.failure_note = "No answer"
        existing.pickup_arrival_notified = True
        out = self._run(auto_accept=False,
                        create_side_effect=IntegrityError("duplicate key"),
                        existing_job=existing)
        self.assertEqual(existing.status, "searching")
        self.assertIsNone(existing.driver)
        self.assertIsNone(existing.failed_at)
        self.assertEqual(existing.failure_reason, "")
        self.assertEqual(existing.failure_note, "")
        self.assertEqual(existing.resolution, "")
        self.assertFalse(existing.pickup_arrival_notified)
        self.assertEqual(existing.redispatch_count, 1)
        existing.save.assert_called_once()
        _fields = existing.save.call_args[1]["update_fields"]
        for _f in ("status", "driver", "failed_at", "failure_reason",
                   "resolution", "redispatch_count", "pickup_arrival_notified"):
            self.assertIn(_f, _fields)
        out["start_dispatch"].assert_called_once_with(existing)
        out["mirror"].assert_called_once_with(7, "ORD-S1", 25)
        self.assertEqual(out["order"].status, "pending")

    def test_release_failed_job_at_cap_is_escalated_not_dispatched(self):
        """R8-10: existing FAILED job with redispatch_count=3 → NOT silently
        re-dispatched; the order still releases, but the owner is escalated
        (loud log + owner push) instead."""
        from django.db import IntegrityError
        existing = MagicMock()
        existing.id = 77
        existing.status = "failed"
        existing.redispatch_count = 3
        existing.picked_up_at = None
        with self.assertLogs("menu.management.commands.release_scheduled_orders",
                             level="ERROR") as _logs:
            out = self._run(auto_accept=False,
                            create_side_effect=IntegrityError("duplicate key"),
                            existing_job=existing)
        self.assertEqual(existing.status, "failed")  # untouched
        existing.save.assert_not_called()
        out["start_dispatch"].assert_not_called()
        out["mirror"].assert_not_called()
        self.assertEqual(out["order"].status, "pending")
        out["enqueue"].assert_called_once()
        self.assertIn("ORD-S1", str(_logs.output))

    def test_release_failed_job_picked_up_is_escalated_not_dispatched(self):
        """R8-10 + R8-02: existing FAILED job whose food already left
        (picked_up_at set) → never re-dispatched at release either; escalated
        to the owner instead."""
        from datetime import timedelta
        from django.db import IntegrityError
        from django.utils import timezone
        existing = MagicMock()
        existing.id = 77
        existing.status = "failed"
        existing.redispatch_count = 0
        existing.picked_up_at = timezone.now() - timedelta(minutes=25)
        with self.assertLogs("menu.management.commands.release_scheduled_orders",
                             level="ERROR"):
            out = self._run(auto_accept=False,
                            create_side_effect=IntegrityError("duplicate key"),
                            existing_job=existing)
        self.assertEqual(existing.status, "failed")  # untouched
        self.assertEqual(existing.picked_up_at is not None, True)
        existing.save.assert_not_called()
        out["start_dispatch"].assert_not_called()
        out["mirror"].assert_not_called()
        self.assertEqual(out["order"].status, "pending")
        out["enqueue"].assert_called_once()

    def test_release_existing_job_enters_cascade(self):
        """R7-14: the create hits the unique (tenant, order_number) because a job
        already exists for the order (admin-created, or a previous release crashed
        between create and start_dispatch) — the EXISTING job must enter the
        cascade instead of the order releasing with a never-dispatched job."""
        from django.db import IntegrityError
        existing = MagicMock()
        existing.id = 77
        existing.status = "searching"
        out = self._run(auto_accept=False,
                        create_side_effect=IntegrityError("duplicate key"),
                        existing_job=existing)
        out["start_dispatch"].assert_called_once_with(existing)
        out["mirror"].assert_called_once_with(7, "ORD-S1", 25)
        self.assertEqual(out["order"].status, "pending")


class ScheduledTransitionTests(SimpleTestCase):
    def test_scheduled_releases_to_pending_or_cancel(self):
        o = Order(status=Order.Status.SCHEDULED, fulfillment_type=PICKUP)
        allowed = {s.value for s in OwnerOrderStatusUpdateView._allowed_transitions(o)}
        self.assertEqual(allowed, {Order.Status.PENDING.value, Order.Status.CANCELLED.value})


class ReleaseHoldTests(SimpleTestCase):
    """R12-D10 (hold only -- disposition is decision 5) + R12-D11 (mechanism
    only -- N and disposition are decision 6, bound None by default).

    The release command is driven with the DB collaborators mocked, following
    ReleaseScheduledMirrorTests._run, except the Order filter is dispatched on
    its kwargs so the due query and the held-set query return different rows.
    The hold-alert throttle uses the real locmem cache, so each test uses a
    distinct order pk (throttle key is release_hold_alert:<tenant>:<pk>).
    """

    def _mk_order(self, pk, number, scheduled_for):
        from decimal import Decimal

        o = MagicMock()
        o.pk = pk
        o.order_number = number
        o.scheduled_for = scheduled_for
        o.status = "scheduled"
        o.fulfillment_type = "delivery"
        o.customer_name = "A"
        o.total = Decimal("50")
        o.currency = "MAD"
        o.delivery_address = "2 Ave"
        o.delivery_lat = 35.71
        o.delivery_lng = -5.81
        o.delivery_fee = Decimal("15")
        return o

    def _run_release(self, *, due, held=None, stale_hours=None,
                     within_hours=True, closure=False, dry_run=False):
        """Run the release command over mocked due/held orders.

        Returns (mocks, seen) where mocks carries enqueue / start_dispatch /
        mirror / claim_qs and seen carries the due/held filter kwargs.
        """
        from datetime import timezone as _dt_timezone
        from decimal import Decimal
        from menu.management.commands.release_scheduled_orders import Command

        tenant = MagicMock()
        tenant.id = 7
        tenant.schema_name = "resto7"
        tenant.slug = "bistro"
        tenant.name = "Bistro"
        tenant.profile = MagicMock()
        tenant.profile.auto_accept_orders = False
        tenant.profile.whatsapp = ""
        tenant.profile.phone = ""

        due_qs = MagicMock()
        due_qs.order_by.return_value.__getitem__.return_value = due
        held_qs = MagicMock()
        held_qs.order_by.return_value.__getitem__.return_value = held or []
        claim_qs = MagicMock()
        claim_qs.update.return_value = 1
        seen = {"due": None, "held": None}

        def _filter(*args, **kwargs):
            if "scheduled_for__gte" in kwargs:
                seen["due"] = kwargs
                return due_qs
            if "scheduled_for__lt" in kwargs:
                seen["held"] = kwargs
                return held_qs
            if "pk" in kwargs:
                return claim_qs
            seen["due"] = kwargs
            return due_qs

        with patch("menu.management.commands.release_scheduled_orders.Tenant") as TenantM, \
                patch("menu.models.Order") as OrderM, \
                patch("menu.management.commands.release_scheduled_orders.schema_context", side_effect=lambda *a, **k: _sc_cm()), \
                patch("menu.views._placement_eta_minutes", return_value=25), \
                patch("menu.views._delivery_job_ready_minutes", return_value=25), \
                patch("menu.views._broadcast_order_change"), \
                patch("menu.push.push_new_order"), \
                patch("accounts.models.DeliveryJob") as DJ, \
                patch("tenancy.delivery_pricing.split_delivery_fee", return_value={
                    "driver_payout": Decimal("10"), "platform_commission": Decimal("0"),
                    "commission_pct": Decimal("0")}), \
                patch("accounts.dispatch.start_dispatch") as sd_mock, \
                patch("accounts.delivery_service.set_delivery_job_food_ready") as mirror, \
                patch("accounts.tasks.enqueue") as enqueue_mock, \
                patch("accounts.notifications.record_notification") as record_mock, \
                patch("menu.views._within_business_hours", return_value=within_hours), \
                patch("menu.views.is_closure_date", return_value=closure), \
                patch("menu.views.tenant_timezone", return_value=_dt_timezone.utc), \
                patch("menu.views._SCHEDULE_STALE_AFTER_HOURS", stale_hours):
            TenantM.LifecycleStatus.ACTIVE = "active"
            (TenantM.objects.filter.return_value.exclude.return_value
                .select_related.return_value) = [tenant]
            OrderM.Status.SCHEDULED = "scheduled"
            OrderM.Status.PENDING = "pending"
            OrderM.Status.CONFIRMED = "confirmed"
            OrderM.FulfillmentType.DELIVERY = "delivery"
            OrderM.objects.filter.side_effect = _filter
            DJ.Status.SEARCHING = "searching"
            DJ.Status.FAILED = "failed"
            cmd = Command()
            cmd.stdout = MagicMock()
            cmd.style = MagicMock()
            cmd.handle(dry_run=dry_run)
            return {
                "enqueue": enqueue_mock,
                "record_notification": record_mock,
                "start_dispatch": sd_mock,
                "mirror": mirror,
                "claim_qs": claim_qs,
                "due_qs": due_qs,
                "held_qs": held_qs,
            }, seen

    def _titles(self, enqueue_mock):
        # _alert_owner enqueues (web_push_tenant, schema, title, body, url).
        return [c.args[2] for c in enqueue_mock.call_args_list]

    def test_release_closed_slot_holds(self):
        """R12-D10: closure declared after placement -- release run holds the
        order (stays SCHEDULED, no driver, no kitchen ping), owner alerted."""
        from django.utils import timezone
        order = self._mk_order(21, "ORD-H1", timezone.now())
        mocks, _ = self._run_release(due=[order], within_hours=False)
        self.assertEqual(order.status, "scheduled")
        mocks["claim_qs"].update.assert_not_called()
        mocks["start_dispatch"].assert_not_called()
        mocks["mirror"].assert_not_called()
        self.assertEqual(self._titles(mocks["enqueue"]),
                         ["Scheduled order held — shop closed"])

    def test_release_closure_date_holds(self):
        """R12-D10: inside the weekly window but on a closure date -- held."""
        from django.utils import timezone
        order = self._mk_order(22, "ORD-H2", timezone.now())
        mocks, _ = self._run_release(due=[order], within_hours=True, closure=True)
        self.assertEqual(order.status, "scheduled")
        mocks["claim_qs"].update.assert_not_called()
        self.assertEqual(self._titles(mocks["enqueue"]),
                         ["Scheduled order held — shop closed"])

    def test_release_closed_slot_alert_throttled_to_once_per_hour(self):
        """R12-D10: a second run inside the throttle does not re-alert."""
        from django.utils import timezone
        order = self._mk_order(23, "ORD-H3", timezone.now())
        mocks1, _ = self._run_release(due=[order], within_hours=False)
        self.assertEqual(len(self._titles(mocks1["enqueue"])), 1)
        mocks2, _ = self._run_release(due=[order], within_hours=False)
        mocks2["enqueue"].assert_not_called()
        mocks2["claim_qs"].update.assert_not_called()

    def test_release_open_slot_releases_unchanged(self):
        """R12-D10 regression: an open-hours order releases exactly as before."""
        from django.utils import timezone
        order = self._mk_order(24, "ORD-H4", timezone.now())
        mocks, _ = self._run_release(due=[order], within_hours=True, closure=False)
        self.assertEqual(order.status, "pending")
        mocks["claim_qs"].update.assert_called_once()
        mocks["start_dispatch"].assert_called_once()
        mocks["mirror"].assert_called_once()
        mocks["enqueue"].assert_not_called()

    def test_release_stale_order_held(self):
        """R12-D11 (bound overridden to 2h in-test only): a SCHEDULED order
        3h past its slot never enters `due` -- not released, no driver, no
        fresh ETA, owner alerted once with the stale reason."""
        from django.utils import timezone
        from datetime import timedelta
        order = self._mk_order(25, "ORD-S1", timezone.now() - timedelta(hours=3))
        mocks, seen = self._run_release(due=[], held=[order], stale_hours=2)
        self.assertEqual(order.status, "scheduled")
        mocks["claim_qs"].update.assert_not_called()
        mocks["start_dispatch"].assert_not_called()
        mocks["mirror"].assert_not_called()
        self.assertEqual(self._titles(mocks["enqueue"]),
                         ["Scheduled order held — stale slot"])
        # The due query carried the lower bound; the held query the upper one.
        self.assertIn("scheduled_for__gte", seen["due"])
        self.assertIn("scheduled_for__lt", seen["held"])

    def test_release_just_inside_bound_releases(self):
        """R12-D11 (bound 2h in-test only): an order 1h past its slot is late,
        not stale -- it releases normally with a fresh ETA + driver."""
        from django.utils import timezone
        from datetime import timedelta
        order = self._mk_order(26, "ORD-S2", timezone.now() - timedelta(hours=1))
        mocks, seen = self._run_release(due=[order], held=[], stale_hours=2)
        self.assertEqual(order.status, "pending")
        mocks["claim_qs"].update.assert_called_once()
        mocks["start_dispatch"].assert_called_once()
        self.assertIn("scheduled_for__gte", seen["due"])

    def test_release_both_closed_and_stale_alerts_once_stale_wins(self):
        """R12-D10+D11: an order both closed-slot AND stale gets ONE alert and
        ONE hold -- the stale reason wins (it never enters `due`, so the D10
        check never sees it)."""
        from django.utils import timezone
        from datetime import timedelta
        order = self._mk_order(27, "ORD-S3", timezone.now() - timedelta(hours=3))
        mocks, _ = self._run_release(due=[], held=[order], stale_hours=2,
                                     within_hours=False)
        self.assertEqual(order.status, "scheduled")
        mocks["claim_qs"].update.assert_not_called()
        self.assertEqual(self._titles(mocks["enqueue"]),
                         ["Scheduled order held — stale slot"])

    def test_release_no_bound_means_no_stale_filter(self):
        """R12-D11: with the bound None (shipped default) there is no lower
        bound on `due` and no held-set query -- a very stale order releases
        exactly as before (the mechanism is inert until N is decided)."""
        from django.utils import timezone
        from datetime import timedelta
        order = self._mk_order(28, "ORD-S4", timezone.now() - timedelta(hours=30))
        mocks, seen = self._run_release(due=[order], stale_hours=None)
        self.assertEqual(order.status, "pending")
        mocks["claim_qs"].update.assert_called_once()
        self.assertNotIn("scheduled_for__gte", seen["due"])
        self.assertIsNone(seen["held"])
