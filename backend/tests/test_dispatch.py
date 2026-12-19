"""Unit tests for accounts.dispatch — the ranked-offer dispatch loop.

SimpleTestCase + mocks (no DB): we patch DeliveryJob, transaction.atomic, the
nearest-driver picker, and the push side-effect, and assert the state machine
(offer → cascade → open-pool fallback) behaves.
"""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from django.utils import timezone


def _noop_atomic():
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


def _job(**kw):
    base = dict(
        id=1, tenant_id=1, status="searching",
        declined_by=[], offer_round=0, offered_to=None, offered_to_id=None,
        offer_expires_at=None, is_open_pool=False, save=MagicMock(),
    )
    base.update(kw)
    return SimpleNamespace(**base)


class OfferToNextDriverTests(SimpleTestCase):
    @patch("accounts.dispatch._do_push")
    @patch("accounts.dispatch.pick_nearest_driver")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_offers_to_nearest_driver(self, mock_dj, _atomic, mock_pick, mock_push):
        mock_dj.Status.SEARCHING = "searching"
        job = _job()
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        mock_pick.return_value = SimpleNamespace(id=7)

        from accounts.dispatch import offer_to_next_driver
        out = offer_to_next_driver(1)

        self.assertEqual(out.id, 7)
        self.assertEqual(job.offered_to.id, 7)
        self.assertIsNotNone(job.offer_expires_at)
        self.assertEqual(job.offer_round, 1)
        self.assertFalse(job.is_open_pool)
        job.save.assert_called_once()
        self.assertEqual(mock_push.call_args[0][0], ("offer", 7))

    @patch("accounts.dispatch._do_push")
    @patch("accounts.dispatch.pick_nearest_driver")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_opens_pool_when_no_driver(self, mock_dj, _atomic, mock_pick, mock_push):
        mock_dj.Status.SEARCHING = "searching"
        job = _job()
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        mock_pick.return_value = None

        from accounts.dispatch import offer_to_next_driver
        out = offer_to_next_driver(1)

        self.assertIsNone(out)
        self.assertTrue(job.is_open_pool)
        self.assertIsNone(job.offered_to)
        self.assertEqual(mock_push.call_args[0][0], ("broadcast",))

    @patch("accounts.dispatch._do_push")
    @patch("accounts.dispatch.pick_nearest_driver")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_max_rounds_opens_pool_without_offering(self, mock_dj, _atomic, mock_pick, mock_push):
        from accounts.dispatch import MAX_OFFER_ROUNDS
        mock_dj.Status.SEARCHING = "searching"
        job = _job(offer_round=MAX_OFFER_ROUNDS)
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        mock_pick.return_value = SimpleNamespace(id=9)  # should be ignored at the cap

        from accounts.dispatch import offer_to_next_driver
        offer_to_next_driver(1)

        mock_pick.assert_not_called()
        self.assertTrue(job.is_open_pool)

    @patch("accounts.dispatch._do_push")
    @patch("accounts.dispatch.pick_nearest_driver")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_noop_when_live_offer_exists(self, mock_dj, _atomic, mock_pick, mock_push):
        # Idempotency: a concurrent caller must not re-roll a job that already has a
        # live exclusive offer (would reset the current driver's window).
        mock_dj.Status.SEARCHING = "searching"
        job = _job(offered_to_id=5, offer_expires_at=timezone.now() + timedelta(seconds=30))
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        from accounts.dispatch import offer_to_next_driver
        out = offer_to_next_driver(1)
        self.assertIsNone(out)
        mock_pick.assert_not_called()
        mock_push.assert_not_called()
        job.save.assert_not_called()

    # ── R8-24: the cascade never offers a SCHEDULED order's job ───────────

    @patch("accounts.dispatch._order_is_scheduled", return_value=True)
    @patch("accounts.dispatch._do_push")
    @patch("accounts.dispatch.pick_nearest_driver")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_scheduled_order_job_is_never_offered(self, mock_dj, _atomic, mock_pick, mock_push, mock_sched):
        """R8-24: a SEARCHING job whose order is still SCHEDULED → offer returns
        None, no driver is ranked, no push fires, the job is NOT opened to the
        pool — it is offered for real at release time."""
        mock_dj.Status.SEARCHING = "searching"
        job = _job(order_number="ORD-1")
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        from accounts.dispatch import offer_to_next_driver
        out = offer_to_next_driver(1)
        self.assertIsNone(out)
        mock_sched.assert_called_once_with(1, "ORD-1")
        mock_pick.assert_not_called()
        mock_push.assert_not_called()
        job.save.assert_not_called()
        self.assertFalse(job.is_open_pool)

    @patch("accounts.dispatch._order_is_scheduled", return_value=False)
    @patch("accounts.dispatch._do_push")
    @patch("accounts.dispatch.pick_nearest_driver")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_live_order_job_is_offered_as_before(self, mock_dj, _atomic, mock_pick, mock_push, mock_sched):
        """R8-24 control: a live order's job → the cascade offers as today."""
        mock_dj.Status.SEARCHING = "searching"
        job = _job(order_number="ORD-1")
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        mock_pick.return_value = SimpleNamespace(id=7)
        from accounts.dispatch import offer_to_next_driver
        out = offer_to_next_driver(1)
        self.assertEqual(out.id, 7)
        self.assertEqual(job.offered_to.id, 7)

    # R12-D08: the reservation read must run under a lock on the live-offer
    # rows — two concurrent offerers must serialize instead of both reading
    # an empty reservation for one driver. The lock query (same predicate as
    # the `reserved` set in pick_nearest_driver) is issued BEFORE pick runs.
    @patch("accounts.dispatch._do_push")
    @patch("accounts.dispatch.pick_nearest_driver")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_offer_locks_live_offer_rows_before_pick(self, mock_dj, _atomic, mock_pick, mock_push):
        mock_dj.Status.SEARCHING = "searching"
        job = _job()
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job
        _seen_at_pick = {}

        def _pick(j, exclude):
            # Snapshot the lock queries issued so far: the live-offer-row lock
            # must already be held when the pick's reservation read runs.
            _seen_at_pick["filters"] = list(
                mock_dj.objects.select_for_update.return_value.filter.call_args_list
            )
            return SimpleNamespace(id=7)

        mock_pick.side_effect = _pick

        from accounts.dispatch import offer_to_next_driver
        out = offer_to_next_driver(1)

        self.assertEqual(out.id, 7)
        _lock_kwargs = [c[1] for c in _seen_at_pick["filters"]]
        _reservation_locks = [
            kw for kw in _lock_kwargs
            if kw.get("status") == "searching" and kw.get("is_open_pool") is False
        ]
        self.assertEqual(len(_reservation_locks), 1)
        self.assertIn("offer_expires_at__gt", _reservation_locks[0])
        # The offered job itself was locked first (pk filter before the
        # reservation lock) — lock order is job-first, offer-rows second.
        self.assertEqual(_lock_kwargs[0].get("pk"), 1)

    @patch("accounts.dispatch._do_push")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_noop_when_not_searching(self, mock_dj, _atomic, mock_push):
        mock_dj.Status.SEARCHING = "searching"
        job = _job(status="assigned")
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job

        from accounts.dispatch import offer_to_next_driver
        out = offer_to_next_driver(1)

        self.assertIsNone(out)
        job.save.assert_not_called()
        mock_push.assert_not_called()


class PickNearestDriverReservationTests(SimpleTestCase):
    """R6-12: a live exclusive offer reserves the driver — pick_nearest_driver
    must not hand the same driver to a second cascade while the first offer is
    still inside its window."""

    def _wire(self, mock_cust, mock_dj, busy_ids, offered_ids):
        mock_dj.Status.SEARCHING = "searching"
        mock_dj.ACTIVE_STATUSES = ("assigned", "at_restaurant", "picked_up")
        driver = SimpleNamespace(id=7, driver_lat=35.70, driver_lng=-5.81)
        mock_cust.objects.filter.return_value.exclude.return_value.exclude.return_value.exclude.return_value.only.return_value = [driver]
        mock_dj.objects.filter.return_value.values_list.side_effect = [busy_ids, offered_ids]
        return driver

    @patch("accounts.cash_service.cash_held_map", return_value={})
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer")
    def test_free_driver_is_picked(self, mock_cust, mock_dj, _held):
        driver = self._wire(mock_cust, mock_dj, [], [])
        from accounts.dispatch import pick_nearest_driver
        out = pick_nearest_driver(SimpleNamespace(pickup_lat=35.71, pickup_lng=-5.80), [])
        self.assertIs(out, driver)

    @patch("accounts.cash_service.cash_held_map", return_value={})
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer")
    def test_driver_with_live_offer_elsewhere_is_reserved(self, mock_cust, mock_dj, _held):
        self._wire(mock_cust, mock_dj, [], [7])
        from accounts.dispatch import pick_nearest_driver
        out = pick_nearest_driver(SimpleNamespace(pickup_lat=35.71, pickup_lng=-5.80), [])
        self.assertIsNone(out)
        # The reservation query only matches live offers on SEARCHING jobs.
        _kwargs = mock_dj.objects.filter.call_args_list[1][1]
        self.assertEqual(_kwargs["status"], "searching")
        self.assertFalse(_kwargs["is_open_pool"])
        self.assertEqual(_kwargs["offered_to_id__in"], [7])
        self.assertIn("offer_expires_at__gt", _kwargs)

    @patch("accounts.cash_service.cash_held_map", return_value={})
    @patch("accounts.models.DeliveryJob")
    @patch("accounts.models.Customer")
    def test_busy_driver_still_excluded(self, mock_cust, mock_dj, _held):
        # Control: a driver at stacking capacity is still excluded.
        self._wire(mock_cust, mock_dj, [7], [])
        mock_dj.objects.filter.return_value.exclude.return_value = [
            SimpleNamespace(driver_id=7), SimpleNamespace(driver_id=7)]
        from accounts.dispatch import pick_nearest_driver
        out = pick_nearest_driver(SimpleNamespace(pickup_lat=35.71, pickup_lng=-5.80), [])
        self.assertIsNone(out)


class DeclineOfferTests(SimpleTestCase):
    @patch("accounts.dispatch.offer_to_next_driver")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_decline_records_and_cascades(self, mock_dj, _atomic, mock_offer):
        mock_dj.Status.SEARCHING = "searching"
        job = _job(offered_to_id=5)
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job

        from accounts.dispatch import decline_offer
        decline_offer(1, 5)

        self.assertIn(5, job.declined_by)
        self.assertIsNone(job.offered_to)
        job.save.assert_called_once()
        mock_offer.assert_called_once_with(1)

    @patch("accounts.dispatch.offer_to_next_driver")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_decline_ignored_when_not_your_offer(self, mock_dj, _atomic, mock_offer):
        mock_dj.Status.SEARCHING = "searching"
        job = _job(offered_to_id=99)  # offered to someone else
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job

        from accounts.dispatch import decline_offer
        out = decline_offer(1, 5)

        self.assertIs(out, job)
        job.save.assert_not_called()
        mock_offer.assert_not_called()


class ExpireStaleOffersTests(SimpleTestCase):
    @patch("accounts.dispatch.offer_to_next_driver")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_expired_offer_is_cascaded(self, mock_dj, _atomic, mock_offer):
        mock_dj.Status.SEARCHING = "searching"
        past = timezone.now() - timedelta(minutes=5)
        job = _job(offered_to_id=5, offer_expires_at=past)
        mock_dj.objects.filter.return_value.values_list.return_value = [(1, 5)]
        mock_dj.objects.select_for_update.return_value.filter.return_value.first.return_value = job

        from accounts.dispatch import expire_and_cascade_stale_offers
        advanced = expire_and_cascade_stale_offers()

        self.assertEqual(advanced, 1)
        self.assertIn(5, job.declined_by)
        self.assertIsNone(job.offered_to)
        mock_offer.assert_called_once_with(1)
