"""
Tests for accounts.views._complete_delivered_order — when a delivery is marked
delivered, the underlying order is closed out (completed + paid).

Unit-level (SimpleTestCase + mocks — no real DB).
"""
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from accounts.views import _complete_delivered_order
from menu.models import Order


def _job(order_number="ORD-1", tenant_id=1):
    return MagicMock(order_number=order_number, tenant_id=tenant_id)


def _patched_order(order):
    """Patch Tenant + schema_context + Order so the helper operates on `order`."""
    T = patch("tenancy.models.Tenant")
    SC = patch("django_tenants.utils.schema_context")
    O = patch("menu.models.Order")
    return T, SC, O


class _NoOpAtomic:
    """Pass-through stand-in for transaction.atomic() in SimpleTestCase.

    R13-G3 (M-7) wrapped the completion unit in one atomic block; entering
    the real atomic raises DatabaseOperationForbidden under SimpleTestCase
    (no DB), so the helper aborts before flipping anything. The block is
    a pass-through here — the atomicity itself is pinned by the with-PG
    R10 dead-end test, not by these unit tests.
    """

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _noop_atomic(*args, **kwargs):
    return _NoOpAtomic()



class CompleteDeliveredOrderTests(SimpleTestCase):
    def test_marks_ready_order_completed_and_paid(self):
        # R12-M1: the helper reads the net strictly now — the unmocked real
        # read raises under SimpleTestCase, so the net is mocked to 0 here
        # (prepaid nothing collected, total 0 by default).
        from decimal import Decimal
        order = Order(status=Order.Status.READY, payment_status=Order.PaymentStatus.UNPAID, order_number="ORD-1")
        order.save = MagicMock()
        with patch("tenancy.models.Tenant") as T, \
             patch("django_tenants.utils.schema_context"), \
             patch("django.db.transaction.atomic", _noop_atomic), \
             patch("menu.models.Order") as O, \
             patch("menu.views._order_collected_net", return_value=Decimal("0")):
            T.objects.filter.return_value.first.return_value = MagicMock(schema_name="t1")
            O.objects.filter.return_value.first.return_value = order
            O.Status = Order.Status
            O.PaymentStatus = Order.PaymentStatus
            _complete_delivered_order(_job())
        self.assertEqual(order.status, Order.Status.COMPLETED)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertIsNotNone(order.paid_at)
        order.save.assert_called_once()

    def test_idempotent_when_already_completed_and_paid(self):
        # R12-M1: mock the strict net read (see above).
        from decimal import Decimal
        order = Order(status=Order.Status.COMPLETED, payment_status=Order.PaymentStatus.PAID, order_number="ORD-2")
        order.save = MagicMock()
        with patch("tenancy.models.Tenant") as T, \
             patch("django_tenants.utils.schema_context"), \
             patch("django.db.transaction.atomic", _noop_atomic), \
             patch("menu.models.Order") as O, \
             patch("menu.views._order_collected_net", return_value=Decimal("0")):
            T.objects.filter.return_value.first.return_value = MagicMock(schema_name="t1")
            O.objects.filter.return_value.first.return_value = order
            O.Status = Order.Status
            O.PaymentStatus = Order.PaymentStatus
            _complete_delivered_order(_job(order_number="ORD-2"))
        order.save.assert_not_called()  # nothing to change

    # ── D G2: COD cash ledger ───────────────────────────────────────────────

    _UNSET = object()

    def _run_completion(self, order, collected, cash_collected=_UNSET):
        """Drive _complete_delivered_order on `order` with the NET collected
        mocked to `collected`, and the driver-earning credit stubbed out.
        Returns the job. `cash_collected` is the driver-entered handover
        amount; _UNSET (default) means the client sent none, so the helper
        defaults to the outstanding. (R10-08: the helper reads the net, so
        the mock sits on _order_collected_net, not the old gross seam.)"""
        job = _job(order_number=order.order_number)
        with patch("tenancy.models.Tenant") as T, \
             patch("django_tenants.utils.schema_context"), \
             patch("django.db.transaction.atomic", _noop_atomic), \
             patch("menu.models.Order") as O, \
             patch("menu.views._order_collected_net", return_value=collected), \
             patch("menu.models.OrderPayment") as mock_op, \
             patch("accounts.views._credit_driver_earnings") as credit:
            self._mock_op = mock_op
            # R13-G3 (M-7): the ledger insert is guarded by an existence
            # pre-check on the drivercash: key — a bare MagicMock's
            # .exists() is truthy, which would skip the insert. No row
            # exists in these fresh-completion harnesses.
            mock_op.objects.filter.return_value.exists.return_value = False
            T.objects.filter.return_value.first.return_value = MagicMock(schema_name="t1")
            O.objects.filter.return_value.first.return_value = order
            O.Status = Order.Status
            O.PaymentStatus = Order.PaymentStatus
            if cash_collected is self._UNSET:
                _complete_delivered_order(job)
            else:
                _complete_delivered_order(job, cash_collected=cash_collected)
        return job

    # ── R6-10: driver-entered cash collection ──────────────────────────────────

    def test_cod_short_payment_stays_unpaid(self):
        """R6-10 (pack sketch): COD 150, driver collected 100 → the order is
        COMPLETED (the food was delivered) but stays UNPAID with the 50 shortfall
        visible, and the job records exactly the 100 that changed hands."""
        from decimal import Decimal
        order = Order(status=Order.Status.READY, payment_status=Order.PaymentStatus.UNPAID,
                      order_number="ORD-1", total=Decimal("150.00"),
                      wallet_amount_paid=Decimal("0"))
        order.save = MagicMock()
        job = self._run_completion(order, Decimal("0"), cash_collected=Decimal("100.00"))
        self.assertEqual(order.status, Order.Status.COMPLETED)
        self.assertEqual(order.payment_status, Order.PaymentStatus.UNPAID)
        self.assertIsNone(order.paid_at)
        self.assertEqual(job.cash_collected, Decimal("100.00"))
        job.save.assert_called_once_with(update_fields=["cash_collected"])

    def test_cod_full_payment_is_paid(self):
        """R6-10 (pack sketch): COD 150, driver collected 150 → PAID, 150 recorded."""
        from decimal import Decimal
        order = Order(status=Order.Status.READY, payment_status=Order.PaymentStatus.UNPAID,
                      order_number="ORD-1", total=Decimal("150.00"),
                      wallet_amount_paid=Decimal("0"))
        order.save = MagicMock()
        job = self._run_completion(order, Decimal("0"), cash_collected=Decimal("150.00"))
        self.assertEqual(order.status, Order.Status.COMPLETED)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertIsNotNone(order.paid_at)
        self.assertEqual(job.cash_collected, Decimal("150.00"))

    def test_cod_no_input_defaults_to_full_outstanding(self):
        """R6-10: old clients send no cash_collected → the helper defaults to the
        full outstanding (today's behaviour): PAID, 150 recorded."""
        from decimal import Decimal
        order = Order(status=Order.Status.READY, payment_status=Order.PaymentStatus.UNPAID,
                      order_number="ORD-1", total=Decimal("150.00"),
                      wallet_amount_paid=Decimal("0"))
        order.save = MagicMock()
        job = self._run_completion(order, Decimal("0"))
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(job.cash_collected, Decimal("150.00"))

    def test_cod_order_records_cash_collected(self):
        """D G2: a COD order (UNPAID, nothing collected) records the full total as
        the cash the driver collected on handover."""
        from decimal import Decimal
        order = Order(status=Order.Status.READY, payment_status=Order.PaymentStatus.UNPAID,
                      order_number="ORD-1", total=Decimal("100.00"),
                      wallet_amount_paid=Decimal("0"))
        order.save = MagicMock()
        job = self._run_completion(order, Decimal("0"))
        self.assertEqual(job.cash_collected, Decimal("100.00"))
        job.save.assert_called_once_with(update_fields=["cash_collected"])

    def test_prepaid_order_records_no_cash(self):
        """A prepaid order collects no cash — the field stays 0 and no job write happens."""
        from decimal import Decimal
        order = Order(status=Order.Status.READY, payment_status=Order.PaymentStatus.PAID,
                      order_number="ORD-2", total=Decimal("100.00"),
                      wallet_amount_paid=Decimal("100.00"))
        order.save = MagicMock()
        job = self._run_completion(order, Decimal("100.00"))
        # No ledger write at all for a prepaid order (the field stays at its 0 default).
        job.save.assert_not_called()

    def test_partial_payment_records_remainder(self):
        """A split order (40 already collected) records only the 60 the driver took."""
        from decimal import Decimal
        order = Order(status=Order.Status.READY, payment_status=Order.PaymentStatus.UNPAID,
                      order_number="ORD-3", total=Decimal("100.00"),
                      wallet_amount_paid=Decimal("40.00"))
        order.save = MagicMock()
        job = self._run_completion(order, Decimal("40.00"))
        self.assertEqual(job.cash_collected, Decimal("60.00"))
        job.save.assert_called_once_with(update_fields=["cash_collected"])

    def test_missing_tenant_is_safe(self):
        with patch("tenancy.models.Tenant") as T, \
             patch("django_tenants.utils.schema_context"), \
             patch("django.db.transaction.atomic", _noop_atomic), \
             patch("menu.models.Order") as O:
            T.objects.filter.return_value.first.return_value = None
            _complete_delivered_order(_job())
            O.objects.filter.assert_not_called()  # bailed out before touching orders
class DriverCashLedgerRowTests(SimpleTestCase):
    _UNSET = object()

    # Same harness as CompleteDeliveredOrderTests._run_completion (a method of
    # that class, not a module helper): drive _complete_delivered_order with
    # the NET collected mocked to `collected` and driver earnings stubbed.
    # (R10-08: the mock sits on _order_collected_net, not the old gross seam.)
    def _run_completion(self, order, collected, cash_collected=_UNSET):
        job = _job(order_number=order.order_number)
        with patch("tenancy.models.Tenant") as T, \
             patch("django_tenants.utils.schema_context"), \
             patch("django.db.transaction.atomic", _noop_atomic), \
             patch("menu.models.Order") as O, \
             patch("menu.views._order_collected_net", return_value=collected), \
             patch("menu.models.OrderPayment") as mock_op, \
             patch("accounts.views._credit_driver_earnings") as credit:
            self._mock_op = mock_op
            # R13-G3 (M-7): the ledger insert is guarded by an existence
            # pre-check on the drivercash: key — a bare MagicMock's
            # .exists() is truthy, which would skip the insert. No row
            # exists in these fresh-completion harnesses.
            mock_op.objects.filter.return_value.exists.return_value = False
            T.objects.filter.return_value.first.return_value = MagicMock(schema_name="t1")
            O.objects.filter.return_value.first.return_value = order
            O.Status = Order.Status
            O.PaymentStatus = Order.PaymentStatus
            if cash_collected is self._UNSET:
                _complete_delivered_order(job)
            else:
                _complete_delivered_order(job, cash_collected=cash_collected)
        return job

    """R7-16: driver-collected COD cash writes a CASH OrderPayment row so
    _order_collected_net (and every guard built on it) sees the driver's collection."""

    def test_short_payment_writes_ledger_row_for_amount_collected(self):
        """COD 150, driver collected 100 → order UNPAID, ledger row 100."""
        from decimal import Decimal
        order = Order(status=Order.Status.READY, payment_status=Order.PaymentStatus.UNPAID,
                      order_number="ORD-1", total=Decimal("150.00"),
                      wallet_amount_paid=Decimal("0"))
        order.save = MagicMock()
        job = self._run_completion(order, Decimal("0"), cash_collected=Decimal("100.00"))
        self.assertEqual(order.payment_status, Order.PaymentStatus.UNPAID)
        self._mock_op.objects.create.assert_called_once()
        kwargs = self._mock_op.objects.create.call_args.kwargs
        self.assertEqual(kwargs["amount"], Decimal("100.00"))
        self.assertTrue(kwargs["idempotency_key"].startswith("drivercash:"))

    def test_full_payment_writes_ledger_row(self):
        from decimal import Decimal
        order = Order(status=Order.Status.READY, payment_status=Order.PaymentStatus.UNPAID,
                      order_number="ORD-1", total=Decimal("150.00"),
                      wallet_amount_paid=Decimal("0"))
        order.save = MagicMock()
        job = self._run_completion(order, Decimal("0"), cash_collected=Decimal("150.00"))
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        kwargs = self._mock_op.objects.create.call_args.kwargs
        self.assertEqual(kwargs["amount"], Decimal("150.00"))

    def test_prepaid_order_writes_no_ledger_row(self):
        from decimal import Decimal
        order = Order(status=Order.Status.READY, payment_status=Order.PaymentStatus.PAID,
                      order_number="ORD-2", total=Decimal("100.00"),
                      wallet_amount_paid=Decimal("100.00"))
        order.save = MagicMock()
        job = self._run_completion(order, Decimal("100.00"))
        self._mock_op.objects.create.assert_not_called()

    def test_over_entry_clamped_to_shrunk_outstanding(self):
        """R8-08: COD 150, driver enters 150 (the guard passed on the 150
        outstanding) — but a 50 void lands before this helper runs, so the
        fresh read sees outstanding 100. The helper completes with
        job.cash_collected == 100 (not the stale 150), ledger row 100, order
        PAID (50 already + 100 == 150), and no 50 phantom on the job."""
        from decimal import Decimal
        order = Order(status=Order.Status.READY, payment_status=Order.PaymentStatus.UNPAID,
                      order_number="ORD-1", total=Decimal("150.00"),
                      wallet_amount_paid=Decimal("0"))
        order.save = MagicMock()
        # _order_collected_net returns 50: the void already landed in the ledger
        # by the time the helper re-reads (outstanding is now 100).
        job = self._run_completion(order, Decimal("50.00"),
                                   cash_collected=Decimal("150.00"))
        self.assertEqual(job.cash_collected, Decimal("100.00"))
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        kwargs = self._mock_op.objects.create.call_args.kwargs
        self.assertEqual(kwargs["amount"], Decimal("100.00"))

    def test_ledger_row_replay_is_idempotent(self):
        """A replayed completion whose row already exists must not raise and
        must not double-book — the IntegrityError is swallowed."""
        from decimal import Decimal
        from django.db import IntegrityError
        order = Order(status=Order.Status.READY, payment_status=Order.PaymentStatus.UNPAID,
                      order_number="ORD-1", total=Decimal("150.00"),
                      wallet_amount_paid=Decimal("0"))
        order.save = MagicMock()
        job = _job(order_number=order.order_number)
        with patch("tenancy.models.Tenant") as T, \
             patch("django_tenants.utils.schema_context"), \
             patch("django.db.transaction.atomic", _noop_atomic), \
             patch("menu.models.Order") as O, \
             patch("menu.views._order_collected_net", return_value=Decimal("0")), \
             patch("menu.models.OrderPayment") as mock_op, \
             patch("accounts.views._credit_driver_earnings"):
            T.objects.filter.return_value.first.return_value = MagicMock(schema_name="t1")
            O.objects.filter.return_value.first.return_value = order
            O.Status = Order.Status
            O.PaymentStatus = Order.PaymentStatus
            mock_op.objects.create.side_effect = IntegrityError("dup key")
            # R13-G3 (M-7): the pre-check must NOT skip the insert here —
            # the point of this test is the swallowed duplicate-key error.
            mock_op.objects.filter.return_value.exists.return_value = False
            _complete_delivered_order(job, cash_collected=Decimal("150.00"))
        self.assertEqual(job.cash_collected, Decimal("150.00"))
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)


class CompleteDeliveredOrderNetTests(SimpleTestCase):
    """R9-02: delivery completion settles on the NET figure — after a
    void/comp wallet refund the driver must be able to collect the true
    outstanding, and the order must not flip PAID short."""

    _UNSET = object()

    def _run_completion_net(self, order, gross, refunds, ledger_wallet=None,
                            cash_collected=_UNSET):
        """Drive _complete_delivered_order with the ledger parts mocked to
        `gross` (ledger_paid) and `ledger_wallet` (default: the whole gross
        is the wallet leg — the voided-order story), the wallet counter read
        off the order itself, and prior void/comp refunds mocked to
        `refunds`, so the REAL _order_collected_net computes the net via
        _net_collected_from_parts. R10-08: only the refund NOT already
        reflected in the wallet counter is netted off — for the voided order
        (ledger 30W, counter 0, refunds 30) the unreflected part is the full
        30, so net is still gross - refunds here."""
        from decimal import Decimal as _Dec

        job = _job(order_number=order.order_number)
        if ledger_wallet is None:
            ledger_wallet = gross
        _counter = _Dec(str(order.wallet_amount_paid or "0"))
        with patch("tenancy.models.Tenant") as T, \
             patch("django_tenants.utils.schema_context"), \
             patch("django.db.transaction.atomic", _noop_atomic), \
             patch("menu.models.Order") as O, \
             patch("menu.views._order_collected_breakdown",
                   return_value=(gross, ledger_wallet, _counter)), \
             patch("menu.views._prior_wallet_refunds", return_value=refunds), \
             patch("menu.models.OrderPayment") as mock_op, \
             patch("accounts.views._credit_driver_earnings") as credit:
            self._mock_op = mock_op
            # R13-G3 (M-7): the ledger insert is guarded by an existence
            # pre-check on the drivercash: key — a bare MagicMock's
            # .exists() is truthy, which would skip the insert. No row
            # exists in these fresh-completion harnesses.
            mock_op.objects.filter.return_value.exists.return_value = False
            T.objects.filter.return_value.first.return_value = MagicMock(schema_name="t1")
            O.objects.filter.return_value.first.return_value = order
            O.Status = Order.Status
            O.PaymentStatus = Order.PaymentStatus
            if cash_collected is self._UNSET:
                _complete_delivered_order(job)
            else:
                _complete_delivered_order(job, cash_collected=cash_collected)
        return job

    def _voided_order(self):
        """Delivery order, total 100, prepaid 30 by wallet (ledger row);
        owner voids a 50 dish -> total 50, wallet refunded 30, counter 0.
        Gross collected is still 30; net collected is 0; true outstanding 50."""
        from decimal import Decimal
        order = Order(status=Order.Status.READY, payment_status=Order.PaymentStatus.UNPAID,
                      order_number="ORD-1", total=Decimal("50.00"),
                      wallet_amount_paid=Decimal("0"))
        order.save = MagicMock()
        return order

    def test_driver_collects_true_outstanding_after_void_refund(self):
        """R9-02: driver enters 50 (the true outstanding) -> job.cash_collected
        == 50, ledger row 50, order PAID. (Gross would cap the collection at
        20 and flip PAID 30 short.)"""
        from decimal import Decimal
        order = self._voided_order()
        job = self._run_completion_net(order, Decimal("30.00"), Decimal("30.00"),
                                       cash_collected=Decimal("50.00"))
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(job.cash_collected, Decimal("50.00"))
        kwargs = self._mock_op.objects.create.call_args.kwargs
        self.assertEqual(kwargs["amount"], Decimal("50.00"))

    def test_retry_with_recorded_cash_does_not_inflate(self):
        """R10-D D3: the stranded state — the first completion recorded a 50
        partial collection (ledger row 50, job.cash_collected 50) and then
        the order flip threw, so the order is still OUT_FOR_DELIVERY. The
        reconciler retries the helper WITH the recorded 50 (not None): the
        job field stays 50 instead of re-inflating to the fresh 100
        outstanding, the order still COMPLETES (food was delivered) and
        stays UNPAID (50 + 50 < 150), and the ledger row is attempted once
        with the drivercash:{job.id} key."""
        from decimal import Decimal
        order = Order(status=Order.Status.OUT_FOR_DELIVERY,
                      payment_status=Order.PaymentStatus.UNPAID,
                      order_number="ORD-1", total=Decimal("150.00"),
                      wallet_amount_paid=Decimal("0"))
        order.save = MagicMock()
        job = self._run_completion_net(order, Decimal("50.00"), Decimal("0"),
                                       cash_collected=Decimal("50.00"))
        self.assertEqual(order.status, Order.Status.COMPLETED)
        self.assertEqual(order.payment_status, Order.PaymentStatus.UNPAID)
        self.assertEqual(job.cash_collected, Decimal("50.00"))
        kwargs = self._mock_op.objects.create.call_args.kwargs
        self.assertEqual(kwargs["amount"], Decimal("50.00"))
        self.assertTrue(kwargs["idempotency_key"].startswith("drivercash:"))

    def test_retry_without_recorded_cash_recomputes_outstanding(self):
        """R10-D D3 control: the same stranded state, but the first attempt
        died before recording any cash (job field 0) — the retry with None
        correctly completes against the full fresh outstanding (100), which
        is exactly why the reconciler must pass the RECORDED amount when
        one exists and None only when none does."""
        from decimal import Decimal
        order = Order(status=Order.Status.OUT_FOR_DELIVERY,
                      payment_status=Order.PaymentStatus.UNPAID,
                      order_number="ORD-1", total=Decimal("150.00"),
                      wallet_amount_paid=Decimal("0"))
        order.save = MagicMock()
        job = self._run_completion_net(order, Decimal("50.00"), Decimal("0"))
        self.assertEqual(order.status, Order.Status.COMPLETED)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(job.cash_collected, Decimal("100.00"))

    def test_no_amount_defaults_to_net_outstanding_not_gross(self):
        """R9-02: driver sends no amount -> the helper defaults to the NET
        outstanding 50 (not the gross 20), ledger 50, PAID."""
        from decimal import Decimal
        order = self._voided_order()
        job = self._run_completion_net(order, Decimal("30.00"), Decimal("30.00"))
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(job.cash_collected, Decimal("50.00"))
        kwargs = self._mock_op.objects.create.call_args.kwargs
        self.assertEqual(kwargs["amount"], Decimal("50.00"))


class R12M1StrictReadTests(SimpleTestCase):
    """R12-M1: the completion helper reads the NET collected strictly and
    defers — leaves the order OUT_FOR_DELIVERY, records nothing — when the
    read fails. There is no wallet-counter fallback any more."""

    _UNSET = object()

    def _run(self, order, cash_collected=_UNSET):
        """Drive _complete_delivered_order with the net read raising."""
        job = _job(order_number=order.order_number)
        with patch("tenancy.models.Tenant") as T, \
             patch("django_tenants.utils.schema_context"), \
             patch("django.db.transaction.atomic", _noop_atomic), \
             patch("menu.models.Order") as O, \
             patch("menu.views._order_collected_net",
                   side_effect=Exception("ledger down")), \
             patch("menu.models.OrderPayment") as mock_op, \
             patch("accounts.views._credit_driver_earnings") as credit:
            T.objects.filter.return_value.first.return_value = MagicMock(schema_name="t1")
            O.objects.filter.return_value.first.return_value = order
            O.Status = Order.Status
            O.PaymentStatus = Order.PaymentStatus
            if cash_collected is self._UNSET:
                _complete_delivered_order(job)
            else:
                _complete_delivered_order(job, cash_collected=cash_collected)
            return job, mock_op, credit

    def _run_completion(self, order, collected, cash_collected=_UNSET):
        """Drive _complete_delivered_order with the NET collected mocked to
        `collected` (same shape as the other harnesses in this file)."""
        job = _job(order_number=order.order_number)
        with patch("tenancy.models.Tenant") as T, \
             patch("django_tenants.utils.schema_context"), \
             patch("django.db.transaction.atomic", _noop_atomic), \
             patch("menu.models.Order") as O, \
             patch("menu.views._order_collected_net", return_value=collected), \
             patch("menu.models.OrderPayment") as mock_op, \
             patch("accounts.views._credit_driver_earnings") as credit:
            self._mock_op = mock_op
            # R13-G3 (M-7): the ledger insert is guarded by an existence
            # pre-check on the drivercash: key — a bare MagicMock's
            # .exists() is truthy, which would skip the insert. No row
            # exists in these fresh-completion harnesses.
            mock_op.objects.filter.return_value.exists.return_value = False
            T.objects.filter.return_value.first.return_value = MagicMock(schema_name="t1")
            O.objects.filter.return_value.first.return_value = order
            O.Status = Order.Status
            O.PaymentStatus = Order.PaymentStatus
            if cash_collected is self._UNSET:
                _complete_delivered_order(job)
            else:
                _complete_delivered_order(job, cash_collected=cash_collected)
        return job

    def test_completion_net_read_failure_defers(self):
        """R12-M1: net read raises inside _complete_delivered_order → order
        stays OUT_FOR_DELIVERY (status and payment_status unchanged), no
        drivercash: row, no job.cash_collected stamp, no earnings credit;
        the sweep retry re-attempts on the next pass."""
        from decimal import Decimal
        order = Order(status=Order.Status.OUT_FOR_DELIVERY, payment_status=Order.PaymentStatus.UNPAID,
                      order_number="ORD-1", total=Decimal("150.00"),
                      wallet_amount_paid=Decimal("0"))
        order.save = MagicMock()
        job, mock_op, credit = self._run(order, cash_collected=Decimal("100.00"))
        self.assertEqual(order.status, Order.Status.OUT_FOR_DELIVERY)
        self.assertEqual(order.payment_status, Order.PaymentStatus.UNPAID)
        self.assertIsNone(order.paid_at)
        order.save.assert_not_called()
        job.save.assert_not_called()
        mock_op.objects.create.assert_not_called()
        credit.assert_not_called()

    def test_completion_sweep_recompute_failure_defers(self):
        """R12-M1: the sweep recompute path (_recorded_cash=None, no amount
        passed) fails the same way — the helper defers instead of
        completing on a guessed figure. The sweep's retry + hourly-alert
        shape is pinned by test_still_stranded_after_retry_alerts_once."""
        from decimal import Decimal
        order = Order(status=Order.Status.OUT_FOR_DELIVERY, payment_status=Order.PaymentStatus.UNPAID,
                      order_number="ORD-1", total=Decimal("150.00"),
                      wallet_amount_paid=Decimal("0"))
        order.save = MagicMock()
        job, mock_op, credit = self._run(order)
        self.assertEqual(order.status, Order.Status.OUT_FOR_DELIVERY)
        self.assertEqual(order.payment_status, Order.PaymentStatus.UNPAID)
        order.save.assert_not_called()
        job.save.assert_not_called()
        mock_op.objects.create.assert_not_called()
        credit.assert_not_called()

    def test_completion_staff_cash_partial_and_wallet(self):
        """R12-M1 regression (worked case): total 100, staff cash partial 30,
        wallet 50 → net collected 80, true outstanding 20. Driver enters
        20 → PAID, ledger row 20, job.cash_collected 20."""
        from decimal import Decimal
        order = Order(status=Order.Status.READY, payment_status=Order.PaymentStatus.UNPAID,
                      order_number="ORD-1", total=Decimal("100.00"),
                      wallet_amount_paid=Decimal("50.00"))
        order.save = MagicMock()
        job = self._run_completion(order, Decimal("80.00"), cash_collected=Decimal("20.00"))
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(job.cash_collected, Decimal("20.00"))
        kwargs = self._mock_op.objects.create.call_args.kwargs
        self.assertEqual(kwargs["amount"], Decimal("20.00"))
        self.assertTrue(kwargs["idempotency_key"].startswith("drivercash:"))

    def test_completion_over_entry_clamped_to_true_outstanding(self):
        """R12-M1 regression (R8-08 clamp): same 100/30/50 shape, driver
        enters 50 (above the true outstanding 20) → clamped to 20, PAID,
        ledger row 20, job.cash_collected 20."""
        from decimal import Decimal
        order = Order(status=Order.Status.READY, payment_status=Order.PaymentStatus.UNPAID,
                      order_number="ORD-1", total=Decimal("100.00"),
                      wallet_amount_paid=Decimal("50.00"))
        order.save = MagicMock()
        job = self._run_completion(order, Decimal("80.00"), cash_collected=Decimal("50.00"))
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertEqual(job.cash_collected, Decimal("20.00"))
        kwargs = self._mock_op.objects.create.call_args.kwargs
        self.assertEqual(kwargs["amount"], Decimal("20.00"))

    def test_completion_short_payment_stays_unpaid(self):
        """R12-M1 regression (R6-10): same shape, driver enters 10 (< 20
        outstanding) → order COMPLETED but UNPAID, shortfall visible."""
        from decimal import Decimal
        order = Order(status=Order.Status.READY, payment_status=Order.PaymentStatus.UNPAID,
                      order_number="ORD-1", total=Decimal("100.00"),
                      wallet_amount_paid=Decimal("50.00"))
        order.save = MagicMock()
        job = self._run_completion(order, Decimal("80.00"), cash_collected=Decimal("10.00"))
        self.assertEqual(order.status, Order.Status.COMPLETED)
        self.assertEqual(order.payment_status, Order.PaymentStatus.UNPAID)
        self.assertEqual(job.cash_collected, Decimal("10.00"))


class DriverHeldCashLedgerTests(SimpleTestCase):
    """R12-M1 (preferred variant): the drawer derives driver-held cash from
    the idempotent drivercash: ledger rows, not the separately-stamped
    DeliveryJob.cash_collected field — so a ledger-row-without-job-stamp
    split can no longer make the drawer count driver cash as till cash."""

    def test_drawer_held_cash_reads_ledger_rows_not_job_field(self):
        from decimal import Decimal

        from menu.views import _driver_held_cash_checked
        with patch("menu.views.OrderPayment") as mock_op:
            mock_op.objects.filter.return_value.aggregate.return_value = {"_s": Decimal("20.00")}
            amount, unverified = _driver_held_cash_checked(1, ["ORD-1"])
        self.assertEqual(amount, Decimal("20.00"))
        self.assertFalse(unverified)
        _args, kwargs = mock_op.objects.filter.call_args
        self.assertEqual(kwargs["order__order_number__in"], ["ORD-1"])
        self.assertEqual(kwargs["idempotency_key__startswith"], "drivercash:")

    def test_drawer_held_cash_unreadable_is_flagged(self):
        """R8-16: a ledger read failure is retried once, then flagged — never
        silently read as 0."""
        from decimal import Decimal

        from menu.views import _driver_held_cash_checked
        with patch("menu.views.OrderPayment") as mock_op:
            mock_op.objects.filter.side_effect = Exception("ledger down")
            amount, unverified = _driver_held_cash_checked(1, ["ORD-1"])
        self.assertEqual(amount, Decimal("0"))
        self.assertTrue(unverified)
