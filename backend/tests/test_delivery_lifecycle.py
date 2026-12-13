"""
Unit tests for the delivery unhappy-path lifecycle:
  - accounts.delivery_service.cancel_delivery_job_for_order (cancel cancels the job)
  - menu.views.OwnerDeliveryJobActionView guardrails (auth + action validation)

SimpleTestCase + mocks (no DB).
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate


def _noop_atomic():
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


class CancelDeliveryJobTests(SimpleTestCase):
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_terminal_job_is_noop(self, mock_dj, _atomic):
        from accounts.delivery_service import cancel_delivery_job_for_order
        job = SimpleNamespace(is_terminal=True, driver_id=5, status="delivered", save=MagicMock())
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        with patch("accounts.tasks.enqueue") as enq:
            cancel_delivery_job_for_order(1, "ORD-1")
        job.save.assert_not_called()
        enq.assert_not_called()

    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_active_job_cancelled_and_driver_notified(self, mock_dj, _atomic):
        from accounts.delivery_service import cancel_delivery_job_for_order
        mock_dj.Status.CANCELLED = "cancelled"
        job = SimpleNamespace(is_terminal=False, driver_id=5, status="assigned",
                              cancelled_at=None, save=MagicMock())
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        with patch("accounts.tasks.enqueue") as enq:
            cancel_delivery_job_for_order(1, "ORD-1")
        self.assertEqual(job.status, "cancelled")
        job.save.assert_called_once()
        enq.assert_called_once()  # driver told to stand down

    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_no_job_is_noop(self, mock_dj, _atomic):
        from accounts.delivery_service import cancel_delivery_job_for_order
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = None
        with patch("accounts.tasks.enqueue") as enq:
            out = cancel_delivery_job_for_order(1, "ORD-NONE")
        self.assertIsNone(out)
        enq.assert_not_called()


class CompleteDeliveryJobTests(SimpleTestCase):
    """complete_delivery_job_for_order: when the OWNER completes a delivery order, the job is closed
    (→ DELIVERED) and the driver is credited — closing the gap where owner-completion left the job
    dangling at picked_up (driver uncredited + soft-locked)."""

    @patch("accounts.views._credit_driver_earnings")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.Customer")
    @patch("accounts.models.DeliveryJob")
    def test_picked_up_job_delivered_and_driver_credited(self, mock_dj, mock_customer, _atomic, mock_credit):
        from accounts.delivery_service import complete_delivery_job_for_order
        mock_dj.Status.DELIVERED = "delivered"
        mock_dj.Status.PICKED_UP = "picked_up"  # R6-25: the gate compares against this
        mock_customer.objects.filter.return_value.exists.return_value = True  # OPS-5f: still approved
        job = SimpleNamespace(is_terminal=False, driver_id=5, status="picked_up",
                              delivered_at=None, save=MagicMock())
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        out = complete_delivery_job_for_order(1, "ORD-1")
        self.assertEqual(job.status, "delivered")
        self.assertIsNotNone(job.delivered_at)
        job.save.assert_called_once()
        mock_credit.assert_called_once_with(job)  # driver paid
        self.assertIs(out, job)

    @patch("accounts.views._credit_driver_earnings")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_terminal_job_is_noop(self, mock_dj, _atomic, mock_credit):
        # Already delivered (e.g. the driver also tapped delivered) → no re-close, no re-credit.
        from accounts.delivery_service import complete_delivery_job_for_order
        job = SimpleNamespace(is_terminal=True, driver_id=5, status="delivered", save=MagicMock())
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        complete_delivery_job_for_order(1, "ORD-1")
        job.save.assert_not_called()
        mock_credit.assert_not_called()

    @patch("accounts.views._credit_driver_earnings")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_driverless_searching_job_is_cancelled(self, mock_dj, _atomic, mock_credit):
        # R6-04/R6-25: a driverless (still-searching) job on a completed order is
        # CANCELLED so the sweep can't re-dispatch or auto-refund it — but never
        # marked delivered/credited (nobody to pay). The cancel now goes through
        # the shared cancel_delivery_job_for_order (same outcome, one path).
        from accounts.delivery_service import complete_delivery_job_for_order
        mock_dj.Status.SEARCHING = "searching"
        mock_dj.Status.CANCELLED = "cancelled"
        mock_dj.Status.PICKED_UP = "picked_up"
        mock_dj.Resolution.FULFILLED_BY_OWNER = "fulfilled_by_owner"
        job = SimpleNamespace(is_terminal=False, driver_id=None, status="searching",
                              cancelled_at=None, platform_commission=None, save=MagicMock())
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        complete_delivery_job_for_order(1, "ORD-1")
        self.assertEqual(job.status, "cancelled")
        self.assertIsNotNone(job.cancelled_at)
        # R7-31: the cancelled row also carries the fulfilment resolution.
        self.assertEqual(job.resolution, "fulfilled_by_owner")
        job.save.assert_called_once_with(
            update_fields=["status", "cancelled_at", "platform_commission", "resolution"])
        mock_credit.assert_not_called()

    @patch("accounts.views._credit_driver_earnings")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_assigned_job_is_cancelled_not_credited(self, mock_dj, _atomic, mock_credit):
        # R6-25 (pack sketch): the owner completes an order whose driver is merely
        # ASSIGNED (never picked up) → the job is CANCELLED (stand down, no payout),
        # never DELIVERED + credited for a delivery never made.
        from accounts.delivery_service import complete_delivery_job_for_order
        mock_dj.Status.CANCELLED = "cancelled"
        mock_dj.Status.PICKED_UP = "picked_up"
        job = SimpleNamespace(is_terminal=False, driver_id=5, status="assigned",
                              cancelled_at=None, platform_commission=None, save=MagicMock())
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        with patch("accounts.tasks.enqueue"):
            complete_delivery_job_for_order(1, "ORD-1")
        self.assertEqual(job.status, "cancelled")
        self.assertIsNotNone(job.cancelled_at)
        mock_credit.assert_not_called()

    @patch("accounts.views._credit_driver_earnings")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_assigned_job_cancelled_with_fulfilled_by_owner_resolution(self, mock_dj, _atomic, mock_credit):
        """R8-25: ASSIGNED job, order COMPLETED by owner → job CANCELLED with
        resolution == FULFILLED_BY_OWNER (was blank before this wave)."""
        from accounts.delivery_service import complete_delivery_job_for_order
        mock_dj.Status.CANCELLED = "cancelled"
        mock_dj.Status.PICKED_UP = "picked_up"
        mock_dj.Status.FAILED = "failed"
        mock_dj.Resolution.FULFILLED_BY_OWNER = "fulfilled_by_owner"
        job = SimpleNamespace(is_terminal=False, driver_id=5, status="assigned",
                              cancelled_at=None, platform_commission=None, save=MagicMock())
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        with patch("accounts.tasks.enqueue"):
            complete_delivery_job_for_order(1, "ORD-1")
        self.assertEqual(job.status, "cancelled")
        self.assertIsNotNone(job.cancelled_at)
        self.assertEqual(job.resolution, "fulfilled_by_owner")
        job.save.assert_called_once_with(
            update_fields=["status", "cancelled_at", "platform_commission", "resolution"])
        mock_credit.assert_not_called()

    @patch("accounts.views._credit_driver_earnings")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_at_restaurant_job_cancelled_with_fulfilled_by_owner_resolution(self, mock_dj, _atomic, mock_credit):
        """R8-25: same stamp for AT_RESTAURANT — every pre-pickup status, not
        just driverless SEARCHING."""
        from accounts.delivery_service import complete_delivery_job_for_order
        mock_dj.Status.CANCELLED = "cancelled"
        mock_dj.Status.PICKED_UP = "picked_up"
        mock_dj.Status.FAILED = "failed"
        mock_dj.Resolution.FULFILLED_BY_OWNER = "fulfilled_by_owner"
        job = SimpleNamespace(is_terminal=False, driver_id=5, status="at_restaurant",
                              cancelled_at=None, platform_commission=None, save=MagicMock())
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        with patch("accounts.tasks.enqueue"):
            complete_delivery_job_for_order(1, "ORD-1")
        self.assertEqual(job.status, "cancelled")
        self.assertEqual(job.resolution, "fulfilled_by_owner")
        mock_credit.assert_not_called()

    @patch("accounts.views._credit_driver_earnings")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_no_job_is_noop(self, mock_dj, _atomic, mock_credit):
        from accounts.delivery_service import complete_delivery_job_for_order
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = None
        out = complete_delivery_job_for_order(1, "ORD-NONE")
        self.assertIsNone(out)
        mock_credit.assert_not_called()

    @patch("accounts.views._credit_driver_earnings")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_failed_job_stamped_fulfilled_by_owner(self, mock_dj, _atomic, mock_credit):
        """R7-31: the owner completed an order whose job FAILED — the job stays
        FAILED but now carries resolution=FULFILLED_BY_OWNER, so the hourly
        re-alert scan (resolution="") stops nagging even if the cross-schema
        order read fails. The stamp runs BEFORE the terminal no-op (FAILED is
        terminal); no credit, no status change."""
        from accounts.delivery_service import complete_delivery_job_for_order
        mock_dj.Status.FAILED = "failed"
        mock_dj.Resolution.FULFILLED_BY_OWNER = "fulfilled_by_owner"
        job = SimpleNamespace(is_terminal=True, driver_id=5, status="failed",
                              resolution="", save=MagicMock())
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        out = complete_delivery_job_for_order(1, "ORD-1")
        self.assertIs(out, job)
        self.assertEqual(job.status, "failed")  # untouched
        self.assertEqual(job.resolution, "fulfilled_by_owner")
        job.save.assert_called_once_with(update_fields=["resolution"])
        mock_credit.assert_not_called()

    @patch("accounts.views._credit_driver_earnings")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_delivered_job_is_not_restamped(self, mock_dj, _atomic, mock_credit):
        """R7-31: a DELIVERED job already has its own outcome — owner completion
        must not re-stamp it as fulfilled-by-owner."""
        from accounts.delivery_service import complete_delivery_job_for_order
        mock_dj.Status.FAILED = "failed"
        mock_dj.Resolution.FULFILLED_BY_OWNER = "fulfilled_by_owner"
        job = SimpleNamespace(is_terminal=True, driver_id=5, status="delivered",
                              resolution="", save=MagicMock())
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        complete_delivery_job_for_order(1, "ORD-1")
        self.assertEqual(job.resolution, "")
        job.save.assert_not_called()
        mock_credit.assert_not_called()


class SetFoodReadyTests(SimpleTestCase):
    """accounts.delivery_service.set_delivery_job_food_ready mirrors the prep ETA
    onto the active delivery job so the driver knows when to be at the restaurant."""

    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_sets_food_ready_at_from_minutes(self, mock_dj, _atomic):
        from accounts.delivery_service import set_delivery_job_food_ready
        job = SimpleNamespace(is_terminal=False, food_ready_at=None, save=MagicMock())
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        set_delivery_job_food_ready(1, "ORD-1", 15)
        self.assertIsNotNone(job.food_ready_at)
        job.save.assert_called_once()

    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_none_minutes_clears_eta(self, mock_dj, _atomic):
        from accounts.delivery_service import set_delivery_job_food_ready
        job = SimpleNamespace(is_terminal=False, food_ready_at="something", save=MagicMock())
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        set_delivery_job_food_ready(1, "ORD-1", None)
        self.assertIsNone(job.food_ready_at)
        job.save.assert_called_once()

    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_terminal_job_is_noop(self, mock_dj, _atomic):
        from accounts.delivery_service import set_delivery_job_food_ready
        job = SimpleNamespace(is_terminal=True, food_ready_at=None, save=MagicMock())
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        set_delivery_job_food_ready(1, "ORD-1", 15)
        job.save.assert_not_called()

    @patch("accounts.models.DeliveryJob")
    def test_invalid_minutes_is_noop(self, mock_dj):
        from accounts.delivery_service import set_delivery_job_food_ready
        out = set_delivery_job_food_ready(1, "ORD-1", "bad")
        self.assertIsNone(out)
        mock_dj.objects.select_for_update.assert_not_called()


class SetFoodReadyAnchorTests(SimpleTestCase):
    """Wave M M-05: set_delivery_job_food_ready must not re-anchor the ready
    clock on a routine status tap / note edit (previous == new)."""

    def _job(self, *, ready_at):
        job = SimpleNamespace(is_terminal=False, food_ready_at=ready_at, save=MagicMock())
        return job

    def _run(self, job, minutes, previous):
        with patch("django.db.transaction.atomic", return_value=_noop_atomic()), \
                patch("accounts.models.DeliveryJob") as mock_dj:
            mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
            from accounts.delivery_service import set_delivery_job_food_ready
            return set_delivery_job_food_ready(1, "ORD-1", minutes, previous_minutes=previous)

    def test_same_minutes_keeps_anchor(self):
        from django.utils import timezone
        stamp = timezone.now()
        job = self._job(ready_at=stamp)
        self._run(job, 20, previous=20)
        job.save.assert_not_called()
        self.assertEqual(job.food_ready_at, stamp)

    def test_changed_minutes_restamps(self):
        from django.utils import timezone
        stamp = timezone.now() - timezone.timedelta(minutes=10)
        job = self._job(ready_at=stamp)
        self._run(job, 30, previous=20)
        job.save.assert_called_once()
        self.assertNotEqual(job.food_ready_at, stamp)

    def test_no_anchor_stamps_even_when_minutes_unchanged(self):
        job = self._job(ready_at=None)
        self._run(job, 20, previous=20)
        job.save.assert_called_once()
        self.assertIsNotNone(job.food_ready_at)

    def test_none_to_none_with_anchor_keeps_anchor(self):
        from django.utils import timezone
        stamp = timezone.now()
        job = self._job(ready_at=stamp)
        self._run(job, None, previous=None)
        job.save.assert_not_called()
        self.assertEqual(job.food_ready_at, stamp)


class ShouldRestampOnRedispatchTests(SimpleTestCase):
    """Wave M M-14(b): redispatch re-stamps the ready clock only when the ETA
    actually changed (or no ready time exists yet)."""

    def _order(self, *, eta=None, anchor=None):
        return SimpleNamespace(estimated_ready_minutes=eta, estimated_ready_at=anchor)

    def _job(self, *, ready_at):
        return SimpleNamespace(food_ready_at=ready_at)

    def test_no_ready_time_restamps(self):
        from accounts.delivery_service import should_restamp_food_ready_on_redispatch
        self.assertTrue(should_restamp_food_ready_on_redispatch(
            self._order(eta=20), self._job(ready_at=None)))

    def test_matching_anchors_do_not_restamp(self):
        from django.utils import timezone
        from accounts.delivery_service import should_restamp_food_ready_on_redispatch
        stamp = timezone.now()
        self.assertFalse(should_restamp_food_ready_on_redispatch(
            self._order(eta=20, anchor=stamp),
            self._job(ready_at=stamp + timezone.timedelta(seconds=5))))

    def test_edited_eta_restamps(self):
        from django.utils import timezone
        from accounts.delivery_service import should_restamp_food_ready_on_redispatch
        stamp = timezone.now()
        self.assertTrue(should_restamp_food_ready_on_redispatch(
            self._order(eta=45, anchor=stamp + timezone.timedelta(minutes=25)),
            self._job(ready_at=stamp)))

    def test_eta_set_but_no_order_anchor_restamps(self):
        from django.utils import timezone
        from accounts.delivery_service import should_restamp_food_ready_on_redispatch
        self.assertTrue(should_restamp_food_ready_on_redispatch(
            self._order(eta=20, anchor=None),
            self._job(ready_at=timezone.now())))

    def test_no_explicit_eta_does_not_restamp(self):
        from django.utils import timezone
        from accounts.delivery_service import should_restamp_food_ready_on_redispatch
        self.assertFalse(should_restamp_food_ready_on_redispatch(
            self._order(eta=None, anchor=None),
            self._job(ready_at=timezone.now())))


class BulkConfirmMirrorTests(SimpleTestCase):
    """Wave M M-04: bulk confirm stamps food_ready_at on the new delivery job."""

    def setUp(self):
        from menu.views import OwnerOrderBulkStatusView
        self.factory = APIRequestFactory()
        self.view = OwnerOrderBulkStatusView.as_view()

    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    def test_bulk_confirm_delivery_mirrors_ready_minutes(self, _mock_atomic):
        from decimal import Decimal
        order = SimpleNamespace(
            order_number="ORD-B1", status="confirmed", fulfillment_type="delivery",
            estimated_ready_minutes=None, customer=None, customer_name="A",
            total=Decimal("50"), currency="MAD", wallet_amount_paid=Decimal("0"),
            handled_by_user_id=None,
            save=MagicMock(), refresh_from_db=MagicMock(),
        )
        req = self.factory.post("/api/owner/orders/bulk-status/",
                                {"order_ids": [1], "status": "confirmed"}, format="json")
        force_authenticate(req, user=MagicMock(is_authenticated=True))
        req.tenant = SimpleNamespace(id=1, name="R")
        with patch("menu.views._can_edit_tenant_order", return_value=True), \
                patch("menu.views.Order.objects") as om, \
                patch("menu.views._broadcast_order_change") as bc, \
                patch("accounts.tasks.enqueue"), \
                patch("accounts.tasks.order_status_email"), \
                patch("accounts.delivery_service.set_delivery_job_food_ready") as mirror:
            om.select_for_update.return_value = om
            om.filter.return_value = om
            om.select_related.return_value = om
            om.__getitem__.return_value = [order]
            resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mirror.assert_called_once_with(1, "ORD-B1", 20)


class MirrorReadyMinutesTests(SimpleTestCase):
    """menu.views._delivery_job_ready_minutes (Wave L L-03)."""

    def _order(self, *, eta=None, status="confirmed"):
        return SimpleNamespace(estimated_ready_minutes=eta, status=status)

    def _tenant(self, *, default_prep=None, profile=True):
        if not profile:
            return SimpleNamespace(profile=None)
        return SimpleNamespace(profile=SimpleNamespace(default_prep_minutes=default_prep))

    def test_explicit_eta_wins(self):
        from menu.views import _delivery_job_ready_minutes
        self.assertEqual(_delivery_job_ready_minutes(
            self._order(eta=25), self._tenant(default_prep=30)), 25)

    def test_confirm_without_eta_uses_tenant_default(self):
        from menu.views import _delivery_job_ready_minutes
        self.assertEqual(_delivery_job_ready_minutes(
            self._order(eta=None), self._tenant(default_prep=30)), 30)

    def test_confirm_without_eta_no_profile_uses_platform_default(self):
        from menu.views import _delivery_job_ready_minutes
        self.assertEqual(_delivery_job_ready_minutes(
            self._order(eta=None), self._tenant(profile=False)), 20)
        self.assertEqual(_delivery_job_ready_minutes(
            self._order(eta=None), self._tenant(default_prep=None)), 20)

    def test_preparing_without_eta_uses_tenant_default(self):
        from menu.views import _delivery_job_ready_minutes
        self.assertEqual(_delivery_job_ready_minutes(
            self._order(eta=None, status="preparing"), self._tenant(default_prep=45)), 45)

    def test_ready_without_eta_is_now(self):
        from menu.views import _delivery_job_ready_minutes
        self.assertEqual(_delivery_job_ready_minutes(
            self._order(eta=None, status="ready"), self._tenant()), 0)

    def test_pending_without_eta_is_none(self):
        from menu.views import _delivery_job_ready_minutes
        self.assertIsNone(_delivery_job_ready_minutes(
            self._order(eta=None, status="pending"), self._tenant()))

    def test_ready_with_eta_is_now(self):
        """Wave M M-05(a): READY with a stale explicit ETA is 0, not the ETA —
        the status beats the stale number."""
        from menu.views import _delivery_job_ready_minutes
        self.assertEqual(_delivery_job_ready_minutes(
            self._order(eta=25, status="ready"), self._tenant()), 0)

    def test_out_for_delivery_with_eta_is_now(self):
        """Wave M M-05(a): same for OUT_FOR_DELIVERY."""
        from menu.views import _delivery_job_ready_minutes
        self.assertEqual(_delivery_job_ready_minutes(
            self._order(eta=40, status="out_for_delivery"), self._tenant()), 0)



class OwnerDeliveryActionGuardTests(SimpleTestCase):
    def setUp(self):
        from menu.views import OwnerDeliveryJobActionView
        self.factory = APIRequestFactory()
        self.view = OwnerDeliveryJobActionView.as_view()

    def _post(self, order_id, data, can_edit=True, tenant=True):
        req = self.factory.post(f"/api/owner/orders/{order_id}/delivery-action/", data, format="json")
        force_authenticate(req, user=MagicMock(is_authenticated=True))
        req.tenant = SimpleNamespace(id=1, name="R") if tenant else None
        with patch("menu.views._can_edit_tenant_order", return_value=can_edit):
            return self.view(req, order_id=order_id)

    def test_access_denied_when_not_owner(self):
        resp = self._post(1, {"action": "redispatch"}, can_edit=False)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_unknown_action_rejected(self):
        resp = self._post(1, {"action": "frobnicate"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data.get("code"), "bad_action")

    # ── No-show-paid job must not re-enter dispatch (double-pay guard) ────────────

    def _redispatch(self, *, job_resolution, ledger_exists, redispatch_count=0,
                    order_status="ready", fresh_status=None,
                    pickup_arrival_notified=False, return_job=False,
                    picked_up_at=None, fresh_save=None, return_fresh=False):
        """Drive a `redispatch` action on a FAILED job with the DB collaborators mocked.
        fresh_status: what the R7-28 under-lock re-read returns (defaults to the
        same order — pass a different status to model the race).
        fresh_save: a save mock attached to the fresh-order namespace (R13-G3
        C-3b: the READY revert now saves the LOCKED fresh row inside the atomic
        block — the harness must supply a save to observe it)."""
        import contextlib
        order = SimpleNamespace(order_number="ORD-1", status=order_status, pk=1)
        fresh_order = order if fresh_status is None else SimpleNamespace(
            order_number="ORD-1", status=fresh_status, pk=1)
        if fresh_save is not None:
            fresh_order.save = fresh_save
        job = MagicMock()
        job.id = 55
        job.status = "failed"
        job.redispatch_count = redispatch_count
        job.resolution = job_resolution
        job.pickup_arrival_notified = pickup_arrival_notified
        # R8-02: the picked-up stamp must be an explicit value — a bare
        # MagicMock's auto-stamp is truthy, so an unpinned job would read as
        # picked up and every existing redispatch test would 409.
        job.picked_up_at = picked_up_at
        req = self.factory.post("/api/owner/orders/1/delivery-action/", {"action": "redispatch"}, format="json")
        force_authenticate(req, user=MagicMock(is_authenticated=True))
        req.tenant = SimpleNamespace(id=1, name="R")
        with patch("menu.views._can_edit_tenant_order", return_value=True), \
             patch("menu.views.Order.objects") as om, \
             patch("django.db.transaction.atomic", lambda *a, **k: contextlib.nullcontext()), \
             patch("accounts.models.DeliveryJob") as DJ, \
             patch("accounts.models.WalletTransaction") as WT:
            om.filter.return_value.first.return_value = order
            # R7-28: the under-lock re-read chain must resolve to the fresh row.
            om.select_for_update.return_value.filter.return_value.first.return_value = fresh_order
            DJ.Status.FAILED = "failed"
            DJ.Status.SEARCHING = "searching"
            DJ.Resolution.NOSHOW_PAID = "noshow_paid"
            DJ.objects.select_for_update.return_value.filter.return_value.first.return_value = job
            WT.objects.filter.return_value.exists.return_value = ledger_exists
            resp = self.view(req, order_id=1)
            if return_job:
                return resp, job
            if return_fresh:
                return resp, fresh_order
            return resp

    def test_redispatch_after_noshow_paid_is_rejected(self):
        """A no-show that was already paid (resolution=NOSHOW_PAID) cannot be re-dispatched —
        otherwise a second driver would deliver and be credited too (two payouts, one fee)."""
        resp = self._redispatch(job_resolution="noshow_paid", ledger_exists=False)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "already_paid")

    def test_redispatch_on_completed_order_returns_409(self):
        """R6-05: a FAILED job whose order is already COMPLETED can't be re-dispatched —
        a second driver would be paid for a phantom delivery."""
        from menu.models import Order
        resp = self._redispatch(job_resolution="", ledger_exists=False,
                                order_status=Order.Status.COMPLETED)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "order_completed")

    def test_redispatch_resets_arrival_flag(self):
        """R7-29: an owner redispatch re-enters the pool — the arrival flag from
        the failed cycle must not silence the next driver's approach push."""
        resp, job = self._redispatch(job_resolution="", ledger_exists=False,
                                     pickup_arrival_notified=True, return_job=True)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(job.pickup_arrival_notified)
        _fields = job.save.call_args.kwargs.get("update_fields")
        self.assertIn("pickup_arrival_notified", _fields)

    # ── R13-G3 (C-3b): the READY revert is inside the atomic unit ─────────
    def test_redispatch_reverts_out_for_delivery_on_fresh_row(self):
        """The order was OUT_FOR_DELIVERY when the job failed; redispatch must
        flip it back to READY — on the LOCKED fresh row, inside the same atomic
        block as the job transition (not the stale snapshot, not a swallowed
        try/except in the tail). The snapshot here is stale ('ready') to prove
        the revert reads the fresh row."""
        from menu.models import Order

        fresh_save = MagicMock()
        resp, fresh_order = self._redispatch(
            job_resolution="", ledger_exists=False,
            order_status="ready", fresh_status=Order.Status.OUT_FOR_DELIVERY,
            fresh_save=fresh_save, return_fresh=True,
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(fresh_order.status, Order.Status.READY)
        fresh_save.assert_called_once()
        self.assertEqual(
            fresh_save.call_args.kwargs.get("update_fields"),
            ["status", "status_updated_at", "updated_at"],
        )

    def test_redispatch_revert_failure_propagates(self):
        """A save failure in the READY revert propagates now (it used to be
        swallowed by try/except: pass in the tail, silently leaving the order
        OUT_FOR_DELIVERY while the job was SEARCHING again). The atomic block
        rolls the job transition back with it — the DB rollback is pinned in
        test_platform_balance.RedispatchRevertAtomicityTests."""
        from menu.models import Order

        fresh_save = MagicMock(side_effect=RuntimeError("order save boom"))
        with self.assertRaises(RuntimeError):
            self._redispatch(
                job_resolution="", ledger_exists=False,
                order_status="ready", fresh_status=Order.Status.OUT_FOR_DELIVERY,
                fresh_save=fresh_save,
            )
        fresh_save.assert_called_once()

    def test_unassign_resets_arrival_flag(self):
        """R7-29: an owner unassign stands the driver down and re-opens the job —
        same reset as redispatch."""
        import contextlib
        order = SimpleNamespace(order_number="ORD-1", status="ready", pk=1)
        job = MagicMock()
        job.id = 55
        job.status = "assigned"
        job.driver_id = 7
        job.driver = MagicMock()
        job.redispatch_count = 0
        job.resolution = ""
        job.pickup_arrival_notified = True
        # R9-15: pin the stamp explicitly — a bare MagicMock's auto-stamp is
        # truthy, so an unpinned job would read as picked up (same trap as
        # _redispatch's R8-02 pin and the _unassign harness pin).
        job.picked_up_at = None
        req = self.factory.post("/api/owner/orders/1/delivery-action/", {"action": "unassign"}, format="json")
        force_authenticate(req, user=MagicMock(is_authenticated=True))
        req.tenant = SimpleNamespace(id=1, name="R")
        with patch("menu.views._can_edit_tenant_order", return_value=True), \
             patch("menu.views.Order.objects") as om, \
             patch("django.db.transaction.atomic", lambda *a, **k: contextlib.nullcontext()), \
             patch("accounts.models.DeliveryJob") as DJ:
            om.filter.return_value.first.return_value = order
            om.select_for_update.return_value.filter.return_value.first.return_value = order
            DJ.Status.ASSIGNED = "assigned"
            DJ.Status.AT_RESTAURANT = "at_restaurant"
            DJ.objects.select_for_update.return_value.filter.return_value.first.return_value = job
            resp = self.view(req, order_id=1)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(job.pickup_arrival_notified)
        _fields = job.save.call_args.kwargs.get("update_fields")
        self.assertIn("pickup_arrival_notified", _fields)

    def test_redispatch_on_cancelled_order_returns_409(self):
        """R6-05: same guard for a CANCELLED order."""
        from menu.models import Order
        resp = self._redispatch(job_resolution="", ledger_exists=False,
                                order_status=Order.Status.CANCELLED)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "order_cancelled")

    def test_refund_cancel_on_completed_order_returns_409(self):
        """R6-04: manual refund & cancel on a COMPLETED order → 409; the shared
        helper is never called (its COMPLETED guard is defence-in-depth)."""
        from menu.models import Order
        order = SimpleNamespace(order_number="ORD-1", status=Order.Status.COMPLETED, pk=1)
        req = self.factory.post("/api/owner/orders/1/delivery-action/",
                                {"action": "refund_cancel"}, format="json")
        force_authenticate(req, user=MagicMock(is_authenticated=True))
        req.tenant = SimpleNamespace(id=1, name="R")
        with patch("menu.views._can_edit_tenant_order", return_value=True), \
             patch("menu.views.Order.objects") as om, \
             patch("menu.views.refund_and_cancel_delivery_order") as helper:
            om.filter.return_value.first.return_value = order
            resp = self.view(req, order_id=1)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "order_completed")
        helper.assert_not_called()

    def test_refund_cancel_on_scheduled_order_calls_helper(self):
        """R12-D10/D11: a held SCHEDULED order refunds through the existing
        refund_cancel action — the shared helper runs (cancel + keyed wallet
        credit); PATCH-cancel is NOT the refund path. The wallet-credit-once
        behaviour itself is the helper's (test_sweep_auto_refund.py); the COD
        no-credit case is _refund_wallet_for_cancelled_order's own early
        return (test_ops5h_refund_logging.py::test_zero_wallet_paid_is_a_noop)."""
        from menu.models import Order
        order = SimpleNamespace(order_number="ORD-1", status=Order.Status.SCHEDULED,
                                pk=1, payment_status="paid")
        req = self.factory.post("/api/owner/orders/1/delivery-action/",
                                {"action": "refund_cancel"}, format="json")
        force_authenticate(req, user=MagicMock(is_authenticated=True))
        req.tenant = SimpleNamespace(id=1, name="R")

        def _flip(o, tenant_id, **kwargs):
            o.status = Order.Status.CANCELLED
            return True

        with patch("menu.views._can_edit_tenant_order", return_value=True), \
             patch("menu.views.Order.objects") as om, \
             patch("menu.views.refund_and_cancel_delivery_order",
                   side_effect=_flip) as helper:
            om.filter.return_value.first.return_value = order
            resp = self.view(req, order_id=1)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data.get("order_status"), "cancelled")
        helper.assert_called_once_with(order, 1, allow_failed_picked_up=True,
                                      allow_returned_picked_up=True)

    def test_redispatch_blocked_by_noshow_ledger_backstop(self):
        """Even if resolution was overwritten, a wallet noshow:{job.id} credit on the ledger
        blocks redispatch — money already left, so refund/cancel is the only safe path."""
        resp = self._redispatch(job_resolution="redispatched", ledger_exists=True)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "already_paid")

    # ── confirm_noshow must re-check driver approval before paying (OPS-5f) ───────

    def _confirm_noshow(self, *, driver_approved, driver_id=7, driver_payout=20,
                        order_status="failed", payment_status="paid",
                        wallet_amount_paid=None, order_obj=None, job_obj=None):
        """Drive a `confirm_noshow` action on a FAILED + CUSTOMER_NO_SHOW job with the DB
        collaborators mocked. `driver_approved` drives the Customer.exists() re-check.
        R12-D02: the order carries a save mock + payment fields so the close can be
        asserted (prepaid stays PAID, COD stays UNPAID); pass order_obj/job_obj to
        re-drive the same mocks (second-call test)."""
        import contextlib
        from decimal import Decimal
        if wallet_amount_paid is None:
            wallet_amount_paid = Decimal("50")
        if order_obj is not None:
            order = order_obj
        else:
            order = SimpleNamespace(order_number="ORD-1", status=order_status, pk=1,
                                    save=MagicMock(), payment_status=payment_status,
                                    wallet_amount_paid=wallet_amount_paid,
                                    review_prompt_sent_at=None, status_updated_at=None)
        if job_obj is not None:
            job = job_obj
        else:
            job = MagicMock()
        job.id = 55
        job.pk = 55
        job.status = "failed"
        job.failure_reason = "customer_no_show"
        job.driver_id = driver_id
        job.driver_payout = driver_payout
        # P1-3: owner confirm rechecks no-show evidence — arrived,
        # wait elapsed, >=2 qualifying customer attempts (counter
        # fallback; attempt rows mocked absent below).
        from datetime import timedelta

        from django.utils import timezone as _tz
        job.arrived_at_customer_at = _tz.now() - timedelta(minutes=11)
        job.contact_attempts_count = 2
        req = self.factory.post(
            "/api/owner/orders/1/delivery-action/", {"action": "confirm_noshow"}, format="json"
        )
        force_authenticate(req, user=MagicMock(is_authenticated=True))
        req.tenant = SimpleNamespace(id=1, name="R")
        with patch("menu.views._can_edit_tenant_order", return_value=True), \
             patch("menu.views.Order.objects") as om, \
             patch("django.db.transaction.atomic", lambda *a, **k: contextlib.nullcontext()), \
             patch("accounts.models.DeliveryJob") as DJ, \
             patch("accounts.models.DeliveryContactAttempt") as DCA, \
             patch("accounts.models.WalletTransaction"), \
             patch("accounts.models.Customer") as Cust, \
             patch("accounts.wallet_service.credit_wallet") as cw:
            om.filter.return_value.first.return_value = order
            # R7-28: the under-lock re-read chain must resolve to the same row.
            om.select_for_update.return_value.filter.return_value.first.return_value = order
            DJ.Status.FAILED = "failed"
            DJ.Status.ARRIVED_AT_CUSTOMER = "arrived_at_customer"
            DCA.objects.filter.return_value.exists.return_value = False
            DJ.FailureReason.CUSTOMER_NO_SHOW = "customer_no_show"
            DJ.Resolution.NOSHOW_PAID = "noshow_paid"
            DJ.objects.select_for_update.return_value.filter.return_value.first.return_value = job
            Cust.objects.filter.return_value.exists.return_value = driver_approved
            resp = self.view(req, order_id=1)
            return resp, cw, Cust, job, order

    def test_confirm_noshow_revoked_driver_rejected_and_not_credited(self):
        """Bug 3 regression: a driver approved when the job was created but SINCE revoked
        must not bank a no-show payout. The credit path re-checks driver_approved (like the
        two DELIVERED paths) and returns 409 driver_not_approved without crediting."""
        resp, cw, Cust, job, order = self._confirm_noshow(driver_approved=False)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "driver_not_approved")
        # The approval re-check is scoped to this driver AND driver_approved=True.
        Cust.objects.filter.assert_called_once_with(pk=7, driver_approved=True)
        # No money moved and the job was NOT stamped paid.
        cw.assert_not_called()
        job.save.assert_not_called()

    def test_confirm_noshow_on_completed_order_returns_409(self):
        """R6-05: paying a no-show on an already-COMPLETED order → 409; no money moves."""
        from menu.models import Order
        resp, cw, Cust, job, order = self._confirm_noshow(
            driver_approved=True, order_status=Order.Status.COMPLETED)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "order_completed")
        cw.assert_not_called()
        job.save.assert_not_called()

    def test_confirm_noshow_approved_driver_is_paid(self):
        """Control: an approved driver IS credited and the job is stamped NOSHOW_PAID.
        R12-D02: the order is ALSO closed here as COMPLETED (prepaid stays PAID)."""
        from menu.models import Order
        with patch("menu.views._broadcast_order_change") as bc:
            resp, cw, Cust, job, order = self._confirm_noshow(
                driver_approved=True, order_status=Order.Status.OUT_FOR_DELIVERY)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data.get("resolution"), "noshow_paid")
        cw.assert_called_once()
        self.assertEqual(job.resolution, "noshow_paid")
        job.save.assert_called_once_with(update_fields=["resolution", "noshow_payout_amount"])
        self.assertEqual(order.status, Order.Status.COMPLETED)
        self.assertIsNotNone(order.review_prompt_sent_at)
        order.save.assert_called_once()
        self.assertIn("status", order.save.call_args.kwargs["update_fields"])
        self.assertIn("review_prompt_sent_at", order.save.call_args.kwargs["update_fields"])
        self.assertEqual(order.payment_status, "paid")
        bc.assert_called_once_with(order)

    def test_confirm_noshow_closes_order_completed_no_refund(self):
        """R12-D02 (decision 1): post-pickup OUT_FOR_DELIVERY, prepaid → 200
        noshow_paid; the order closes COMPLETED, payment stays PAID, the wallet
        is untouched except the single driver payout, and no refund path runs."""
        from decimal import Decimal
        from menu.models import Order
        with patch("menu.views._broadcast_order_change") as bc, \
             patch("menu.views.refund_and_cancel_delivery_order") as helper:
            resp, cw, Cust, job, order = self._confirm_noshow(
                driver_approved=True, order_status=Order.Status.OUT_FOR_DELIVERY,
                payment_status="paid", wallet_amount_paid=Decimal("50"))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data.get("resolution"), "noshow_paid")
        self.assertEqual(order.status, Order.Status.COMPLETED)
        self.assertEqual(order.payment_status, "paid")
        self.assertEqual(order.wallet_amount_paid, Decimal("50"))
        self.assertIsNotNone(order.review_prompt_sent_at)
        # Exactly one wallet movement: the driver payout (noshow:{job.id}).
        cw.assert_called_once()
        self.assertEqual(cw.call_args.kwargs["idempotency_key"], "noshow:55")
        self.assertEqual(job.resolution, "noshow_paid")
        bc.assert_called_once_with(order)
        helper.assert_not_called()

    def test_confirm_noshow_cod_order_closes_unpaid(self):
        """R12-D02 (decision 1): COD order → COMPLETED + payment stays UNPAID
        (R6-10 chaseable outstanding); no cash ledger row is written."""
        from decimal import Decimal
        from menu.models import Order
        with patch("menu.views._broadcast_order_change") as bc, \
             patch("menu.views.OrderPayment") as mock_op:
            resp, cw, Cust, job, order = self._confirm_noshow(
                driver_approved=True, order_status=Order.Status.OUT_FOR_DELIVERY,
                payment_status="unpaid", wallet_amount_paid=Decimal("0"))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(order.status, Order.Status.COMPLETED)
        self.assertEqual(order.payment_status, "unpaid")
        self.assertEqual(order.wallet_amount_paid, Decimal("0"))
        cw.assert_called_once()
        mock_op.objects.create.assert_not_called()
        mock_op.objects.bulk_create.assert_not_called()
        bc.assert_called_once_with(order)

    def test_confirm_noshow_second_call_409_no_double_close(self):
        """R12-D02 (decision 1): a second confirm on the now-COMPLETED order →
        409 (R6-05 order_completed); no second payout, order stays COMPLETED."""
        from menu.models import Order
        with patch("menu.views._broadcast_order_change"):
            resp1, cw1, _, job, order = self._confirm_noshow(
                driver_approved=True, order_status=Order.Status.OUT_FOR_DELIVERY)
        self.assertEqual(resp1.status_code, status.HTTP_200_OK)
        self.assertEqual(order.status, Order.Status.COMPLETED)
        with patch("menu.views._broadcast_order_change"):
            resp2, cw2, _, _, _ = self._confirm_noshow(
                driver_approved=True, order_obj=order, job_obj=job)
        self.assertEqual(resp2.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp2.data.get("code"), "order_completed")
        cw2.assert_not_called()
        self.assertEqual(order.status, Order.Status.COMPLETED)

    # ── unassign: owner stands down an assigned-but-idle driver (D G5) ─────────

    def _unassign(self, *, job_status="assigned", driver_id=7, redispatch_count=0,
                    picked_up_at=None):
        """Drive an `unassign` action on a job with the DB collaborators mocked."""
        import contextlib
        order = SimpleNamespace(order_number="ORD-1", status="ready", pk=1)
        job = MagicMock()
        job.id = 55
        job.status = job_status
        job.driver_id = driver_id
        job.redispatch_count = redispatch_count
        # R9-15: pin the stamp explicitly — a bare MagicMock's auto-stamp is
        # truthy, so an unpinned job would read as picked up (same trap as
        # _redispatch's R8-02 pin).
        job.picked_up_at = picked_up_at
        req = self.factory.post("/api/owner/orders/1/delivery-action/", {"action": "unassign"}, format="json")
        force_authenticate(req, user=MagicMock(is_authenticated=True))
        req.tenant = SimpleNamespace(id=1, name="R")
        with patch("menu.views._can_edit_tenant_order", return_value=True), \
             patch("menu.views.Order.objects") as om, \
             patch("django.db.transaction.atomic", lambda *a, **k: contextlib.nullcontext()), \
             patch("accounts.models.DeliveryJob") as DJ, \
             patch("accounts.dispatch.offer_to_next_driver") as offer:
            om.filter.return_value.first.return_value = order
            DJ.Status.ASSIGNED = "assigned"
            DJ.Status.AT_RESTAURANT = "at_restaurant"
            DJ.Status.SEARCHING = "searching"
            DJ.Resolution.REDISPATCHED = "redispatched"
            DJ.objects.select_for_update.return_value.filter.return_value.first.return_value = job
            resp = self.view(req, order_id=1)
            return resp, offer, job

    def test_unassign_assigned_job_reoffers(self):
        """D G5: an ASSIGNED job's driver is stood down, the job re-enters the pool
        (SEARCHING, fresh offer cascade) and the redispatch count increments."""
        resp, offer, job = self._unassign(job_status="assigned", driver_id=7, redispatch_count=0)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data.get("resolution"), "unassigned")
        self.assertIsNone(job.driver)
        self.assertEqual(job.status, "searching")
        self.assertEqual(job.redispatch_count, 1)
        self.assertIsNone(job.assigned_at)
        job.save.assert_called_once()
        offer.assert_called_once_with(55)

    def test_unassign_at_restaurant_job_reoffers(self):
        resp, offer, job = self._unassign(job_status="at_restaurant", driver_id=7)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(job.status, "searching")
        offer.assert_called_once_with(55)

    def test_unassign_picked_up_job_is_rejected(self):
        """Once the driver has the food, unassigning would strand the order."""
        resp, offer, job = self._unassign(job_status="picked_up", driver_id=7)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "job_changed")
        offer.assert_not_called()
        job.save.assert_not_called()

    def test_unassign_searching_job_is_rejected(self):
        resp, offer, job = self._unassign(job_status="searching", driver_id=None)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "job_changed")
        offer.assert_not_called()

    def test_unassign_job_without_driver_is_rejected(self):
        resp, offer, job = self._unassign(job_status="assigned", driver_id=None)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "no_driver")
        offer.assert_not_called()

    def test_unassign_tells_stood_down_driver(self):
        """R12-D09: an owner unassign enqueues exactly one driver_job_cancelled
        push to the previous driver (same push cancel_delivery_job_for_order
        already sends)."""
        with patch("accounts.tasks.enqueue") as enqueue, \
                patch("accounts.tasks.driver_job_cancelled") as cancelled:
            resp, offer, job = self._unassign(job_status="assigned", driver_id=7)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        enqueue.assert_called_once_with(cancelled, 7, "ORD-1")

    def test_redispatch_does_not_tell_driver(self):
        """R12-D09 control: a redispatch is not a stand-down — the job is
        re-offered, so no driver_job_cancelled push is sent."""
        with patch("accounts.tasks.enqueue") as enqueue, \
                patch("accounts.tasks.driver_job_cancelled") as cancelled:
            resp = self._redispatch(job_resolution="", ledger_exists=False,
                                    redispatch_count=0)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        enqueue.assert_not_called()

    def test_redispatch_blocked_when_order_completed_between_fetch_and_lock(self):
        """R7-28: the view fetched the order as READY, but a peer completed it
        before the lock — the under-lock re-read must 409, not re-dispatch."""
        from menu.models import Order
        resp = self._redispatch(job_resolution="", ledger_exists=False,
                                order_status=Order.Status.READY,
                                fresh_status=Order.Status.COMPLETED)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "order_completed")

    # ── R8-02: post-pickup redispatch ─────────────────────────────────────

    def test_redispatch_picked_up_job_returns_409(self):
        """R8-02: PICKED_UP job → driver fails (no-show) → owner POST redispatch
        → 409 already_picked_up, job still FAILED, picked_up_at intact, no
        cascade push, no new offer."""
        from datetime import timedelta
        from django.utils import timezone as _tz
        picked = _tz.now() - timedelta(minutes=25)
        with patch("accounts.dispatch.offer_to_next_driver") as mock_offer:
            resp, job = self._redispatch(job_resolution="", ledger_exists=False,
                                         picked_up_at=picked, return_job=True)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "already_picked_up")
        self.assertEqual(job.status, "failed")
        self.assertEqual(job.picked_up_at, picked)  # evidence NOT cleared
        job.save.assert_not_called()
        mock_offer.assert_not_called()

    def test_redispatch_pre_pickup_failed_job_still_works(self):
        """R8-02 control: pre-pickup FAILED job (picked_up_at None) → redispatch
        → 200, job SEARCHING (existing behaviour preserved)."""
        with patch("accounts.dispatch.offer_to_next_driver") as mock_offer:
            resp, job = self._redispatch(job_resolution="", ledger_exists=False,
                                         picked_up_at=None, return_job=True)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(job.status, "searching")
        self.assertIsNone(job.picked_up_at)
        mock_offer.assert_called_once_with(55)

    # ── R9-03: owner refund_cancel on a post-pickup FAILED job ──

    def test_refund_cancel_failed_picked_up_job_proceeds(self):
        """R9-03: PICKED_UP job -> driver fails (bad_address) -> owner POST
        refund_cancel -> 200, order CANCELLED, wallet refunded, job CANCELLED
        with resolution REFUNDED_CANCELLED. Driven through the view with the
        REAL helper (DB collaborators mocked) to prove the view passes the
        owner-decision flag and the helper honours it."""
        from contextlib import contextmanager
        from datetime import datetime, timezone as _tz
        from decimal import Decimal

        @contextmanager
        def _noop_cm(*a, **k):
            yield

        from menu.models import Order
        _picked = datetime(2026, 8, 12, 12, 20, tzinfo=_tz.utc)
        order = MagicMock()
        order.order_number = "ORD-1"
        order.status = Order.Status.OUT_FOR_DELIVERY
        order.payment_status = "paid"
        order.pk = 1
        # R13-G3 (C-3a): the commission reversal now runs inside the cancel's
        # atomic unit, un-swallowed — so the mocks must carry a real Decimal
        # commission_captured like a real Order row (the old swallowed
        # try/except used to mask the MagicMock default). 0.00: nothing was
        # captured on this order, so the reversal is a no-op.
        order.commission_captured = Decimal("0.00")
        locked = MagicMock()
        locked.status = "pending"
        locked.wallet_amount_paid = 0
        locked.commission_captured = Decimal("0.00")
        _locked_job = MagicMock()
        _locked_job.status = "failed"
        _locked_job.picked_up_at = _picked
        req = self.factory.post("/api/owner/orders/1/delivery-action/",
                                {"action": "refund_cancel"}, format="json")
        force_authenticate(req, user=MagicMock(is_authenticated=True))
        req.tenant = SimpleNamespace(id=1, name="R")
        with patch("menu.views._can_edit_tenant_order", return_value=True), \
             patch("menu.views.Order.objects") as om, \
             patch("django.db.transaction.atomic", lambda *a, **k: _noop_cm()), \
             patch("accounts.models.DeliveryJob") as dj_m, \
             patch("accounts.delivery_service.cancel_delivery_job_for_order") as cancel_job_m, \
             patch("menu.views._broadcast_order_change") as broadcast_m, \
             patch("menu.views._restock_cancelled_order") as restock_m, \
             patch("menu.views._reverse_loyalty_for_cancelled_order") as loyalty_m, \
             patch("menu.views._refund_wallet_for_cancelled_order") as refund_m, \
             patch("accounts.delivery_service.is_job_picked_up", return_value=True), \
             patch("accounts.delivery_service.is_job_picked_up_locked", return_value=True), \
             patch("accounts.wallet_service.reverse_marketplace_commission") as reverse_m:
            om.filter.return_value.first.return_value = order
            om.select_for_update.return_value.filter.return_value.first.return_value = locked
            dj_m.Status.FAILED = "failed"
            dj_m.objects.filter.return_value.values_list.return_value.first.return_value = "failed"
            (dj_m.objects.select_for_update.return_value
                .filter.return_value.first.return_value) = _locked_job
            resp = self.view(req, order_id=1)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data.get("ok"))
        self.assertEqual(resp.data.get("order_status"), Order.Status.CANCELLED)
        self.assertEqual(resp.data.get("resolution"), "refunded_cancelled")
        self.assertEqual(order.status, Order.Status.CANCELLED)
        refund_m.assert_called_once_with(order, tenant_id=1)
        loyalty_m.assert_called_once_with(order)
        restock_m.assert_called_once_with(order)
        broadcast_m.assert_called_once_with(order)
        # R13-G3 (C-3a): the cancel now invokes the commission reversal inside
        # its atomic unit — the DB-touching service is patched at the seam
        # (its own behaviour is covered by the DB tests in
        # test_platform_balance.py).
        reverse_m.assert_called_once_with(
            order, tenant_id=1, amount=Decimal("0.00"),
            reason="cancel", reference_suffix="cancel",
        )
        cancel_job_m.assert_called_once_with(1, "ORD-1")
        # Returned jobs keep their returned_* resolution: the stamp now
        # excludes returned rows before updating.
        (dj_m.objects.filter.return_value.exclude.return_value
         .update.assert_called_once_with(
             resolution=dj_m.Resolution.REFUNDED_CANCELLED))

    def test_refund_cancel_live_picked_up_job_returns_409(self):
        """R9-03(b): the owner view returns the helper's refusal honestly — a
        live PICKED_UP job (not failed) -> 409 already_picked_up, order still
        OUT_FOR_DELIVERY, wallet untouched."""
        from menu.models import Order
        order = SimpleNamespace(order_number="ORD-1", status=Order.Status.OUT_FOR_DELIVERY, pk=1)
        req = self.factory.post("/api/owner/orders/1/delivery-action/",
                                {"action": "refund_cancel"}, format="json")
        force_authenticate(req, user=MagicMock(is_authenticated=True))
        req.tenant = SimpleNamespace(id=1, name="R")
        with patch("menu.views._can_edit_tenant_order", return_value=True), \
             patch("menu.views.Order.objects") as om, \
             patch("menu.views.refund_and_cancel_delivery_order", return_value=False) as helper:
            om.filter.return_value.first.return_value = order
            resp = self.view(req, order_id=1)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "already_picked_up")
        helper.assert_called_once_with(order, 1, allow_failed_picked_up=True,
                                      allow_returned_picked_up=True)

    def test_refund_cancel_already_cancelled_order_replays_ok(self):
        """R9-03(b) replay carve-out: an already-CANCELLED order is the
        idempotent replay (helper False, keyed wallet credit already ran) —
        the view still answers ok:true, not 409."""
        from menu.models import Order
        order = SimpleNamespace(order_number="ORD-1", status=Order.Status.CANCELLED,
                                payment_status="unpaid", pk=1)
        req = self.factory.post("/api/owner/orders/1/delivery-action/",
                                {"action": "refund_cancel"}, format="json")
        force_authenticate(req, user=MagicMock(is_authenticated=True))
        req.tenant = SimpleNamespace(id=1, name="R")
        with patch("menu.views._can_edit_tenant_order", return_value=True), \
             patch("menu.views.Order.objects") as om, \
             patch("menu.views.refund_and_cancel_delivery_order", return_value=False) as helper:
            om.filter.return_value.first.return_value = order
            resp = self.view(req, order_id=1)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data.get("ok"))
        helper.assert_called_once_with(order, 1, allow_failed_picked_up=True,
                                      allow_returned_picked_up=True)

    def test_unassign_at_restaurant_job_with_pickup_stamp_is_rejected(self):
        """R9-15 (defence in depth): an AT_RESTAURANT row carrying a
        picked_up_at stamp is a picked-up job, whatever the status says —
        unassign 409s already_picked_up, job untouched, stamp intact."""
        from datetime import timedelta
        from django.utils import timezone as _tz
        picked = _tz.now() - timedelta(minutes=25)
        resp, offer, job = self._unassign(job_status="at_restaurant", driver_id=7,
                                          picked_up_at=picked)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data.get("code"), "already_picked_up")
        self.assertEqual(job.status, "at_restaurant")  # untouched
        self.assertEqual(job.picked_up_at, picked)  # evidence NOT cleared
        job.save.assert_not_called()
        offer.assert_not_called()


class CancelDeliveryJobPickedUpTests(SimpleTestCase):
    """R7-06: cancel_delivery_job_for_order never stands down a driver who
    already holds the food."""

    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_picked_up_job_is_returned_unchanged(self, mock_dj, _atomic):
        from accounts.delivery_service import cancel_delivery_job_for_order
        mock_dj.Status.PICKED_UP = "picked_up"
        job = SimpleNamespace(is_terminal=False, driver_id=5, status="picked_up",
                              cancelled_at=None, save=MagicMock())
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        with patch("accounts.tasks.enqueue") as enq:
            out = cancel_delivery_job_for_order(1, "ORD-1")
        self.assertIs(out, job)
        self.assertEqual(job.status, "picked_up")  # untouched
        job.save.assert_not_called()
        enq.assert_not_called()  # driver NOT told to stand down


class CompleteDeliveredOrderAtomicityTests(SimpleTestCase):
    """R13-G3 (M-7): _complete_delivered_order (accounts/views.py, the driver
    DELIVERED tap) must land the order save, the CASH ledger row and the
    job.cash_collected stamp in ONE atomic unit, with the broadcast +
    referral after the commit. A ledger failure used to be swallowed with a
    warning, leaving the order COMPLETED with no cash row — now it aborts
    the unit (no job stamp, no broadcast) and the sweep retries."""

    def _tracking_atomic(self, events):
        """Re-entrant tracking context manager: the ledger create runs in a
        nested savepoint atomic(), so depth (not a boolean) tracks nesting."""

        class _TrackingAtomic:
            def __init__(self):
                self.depth = 0

            def __enter__(self):
                self.depth += 1
                events.append(("atomic_enter", self.depth))
                return self

            def __exit__(self, exc_type, exc, tb):
                events.append(("atomic_exit", self.depth, exc_type is not None))
                self.depth -= 1
                return False

        return _TrackingAtomic()

    def _run(self, *, ledger_create=None, cash_collected="100.00"):
        """Drive _complete_delivered_order with the DB collaborators mocked.
        Returns (events, order, job, mocks)."""
        import contextlib
        from decimal import Decimal

        from accounts.views import _complete_delivered_order
        from menu.models import Order

        events = []
        tracking = self._tracking_atomic(events)

        tenant = SimpleNamespace(id=7, schema_name="t7", profile=None)
        order = Order(
            id=5, order_number="ORD-1",
            status=Order.Status.OUT_FOR_DELIVERY,
            fulfillment_type=Order.FulfillmentType.DELIVERY,
            payment_status=Order.PaymentStatus.UNPAID,
            total=Decimal("100.00"), wallet_amount_paid=Decimal("0.00"),
        )
        order.save = MagicMock()
        job = SimpleNamespace(
            id=55, tenant_id=7, order_number="ORD-1",
            cash_collected=Decimal("0.00"), save=MagicMock(),
        )

        def _save_rec(*a, **k):
            events.append(("order_save", tracking.depth, tuple(k.get("update_fields", ()))) )
            return MagicMock()

        order.save.side_effect = _save_rec

        def _job_save_rec(*a, **k):
            events.append(("job_save", tracking.depth, tuple(k.get("update_fields", ()))) )
            return MagicMock()

        job.save.side_effect = _job_save_rec

        mocks = {}
        with (
            patch("tenancy.models.Tenant.objects") as tenant_objects,
            patch("django_tenants.utils.schema_context", lambda *a, **k: contextlib.nullcontext()),
            patch("menu.models.Order.objects") as order_objects,
            patch("menu.models.OrderPayment.objects") as op_objects,
            patch("menu.views._order_collected_net", return_value=Decimal("0.00")),
            patch("menu.views._broadcast_order_change") as mock_broadcast,
            patch("menu.views._maybe_award_referral_on_paid") as mock_referral,
            patch("accounts.views._credit_driver_earnings") as mock_credit,
            patch("django.db.transaction.atomic", return_value=tracking),
        ):
            tenant_objects.filter.return_value.first.return_value = tenant
            order_objects.filter.return_value.first.return_value = order
            op_objects.filter.return_value.exists.return_value = False
            if ledger_create is not None:
                op_objects.create.side_effect = ledger_create
            else:
                def _create_rec(*a, **k):
                    events.append(("ledger_create", tracking.depth))
                    return MagicMock()

                op_objects.create.side_effect = _create_rec
            mocks.update(
                broadcast=mock_broadcast, referral=mock_referral,
                credit=mock_credit, op_objects=op_objects,
            )
            _complete_delivered_order(
                job, cash_collected=Decimal(cash_collected)
            )
        return events, order, job, mocks

    def test_order_save_ledger_and_job_stamp_share_one_atomic_unit(self):
        from menu.models import Order

        events, order, job, mocks = self._run()
        self.assertEqual(order.status, Order.Status.COMPLETED)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        # All three money writes happened inside the atomic unit (depth >= 1).
        saves = [e for e in events if e[0] == "order_save"]
        self.assertTrue(saves, f"no order saves recorded: {events}")
        self.assertTrue(all(e[1] >= 1 for e in saves), events)
        ledger = [e for e in events if e[0] == "ledger_create"]
        self.assertEqual(len(ledger), 1, events)
        self.assertGreaterEqual(ledger[0][1], 1, events)
        job_saves = [e for e in events if e[0] == "job_save"]
        self.assertEqual(len(job_saves), 1, events)
        self.assertGreaterEqual(job_saves[0][1], 1, events)
        self.assertEqual(job_saves[0][2], ("cash_collected",))
        # The ledger create ran inside the nested savepoint (depth 2), so a
        # duplicate-key failure there rolls back only the insert.
        self.assertEqual(ledger[0][1], 2, events)
        # The broadcast + referral ran AFTER the commit (depth 0).
        mocks["broadcast"].assert_called_once()
        mocks["referral"].assert_called_once()
        # The driver earning credit still runs at the end.
        mocks["credit"].assert_called_once_with(job)

    def test_ledger_failure_aborts_the_unit_without_job_stamp_or_broadcast(self):
        events, order, job, mocks = self._run(
            ledger_create=RuntimeError("ledger boom")
        )
        # The helper logs the failure and returns (outer try) — it does not
        # raise — but the atomic unit exited via exception (rollback), so
        # the job stamp and the broadcast never ran.
        job.save.assert_not_called()
        mocks["broadcast"].assert_not_called()
        mocks["referral"].assert_not_called()
        exits_with_exc = [e for e in events if e[0] == "atomic_exit" and e[2]]
        self.assertEqual(len(exits_with_exc), 2, events)  # savepoint + outer
        # The driver earning credit still runs (the job IS delivered; the
        # sweep retries the completion).
        mocks["credit"].assert_called_once_with(job)
