"""Tests for OwnerWalletChargeView (wallet charge by pay-code). No DB."""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from accounts.models import WalletTransaction

from django.core import signing
from django.db import IntegrityError
from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.models import User
from accounts.views import _WALLET_PAY_SALT
from menu.models import Order, OrderPayment
from menu.views import (
    OwnerWalletChargeView,
    _settle_order_if_wallet_covers,
    _sync_charged_request_bills,
    _validate_wallet_charge_order,
)


class _RecordingAtomic:
    """Stand-in for transaction.atomic() that records whether the block ran and
    whether it exited with an exception (i.e. rolled back)."""
    def __init__(self):
        self.entered = 0
        self.exit_exceptions = []
    def __call__(self, *args, **kwargs):
        return self
    def __enter__(self):
        self.entered += 1
        return self
    def __exit__(self, exc_type, exc, tb):
        self.exit_exceptions.append(exc_type)
        return False


def _owner(tenant_id=1):
    u = MagicMock()
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.tenant_id = tenant_id
    u.role = User.Roles.TENANT_OWNER
    u.Roles = User.Roles
    return u


def _outsider():
    u = _owner(tenant_id=99)  # different tenant than the request tenant (id=1)
    return u


class OwnerWalletChargeViewTests(SimpleTestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        # R13 M-3: the instant-charge velocity cap is DB-backed now
        # (InstantChargeVelocity, one row per (customer, pay-token)); mock it
        # so these SimpleTestCase tests never touch the DB. The fake row is
        # an empty, unexpired bucket: count 0, total 0, expires in 5 min.
        from datetime import timedelta
        from django.utils import timezone

        _vel_row = MagicMock()
        _vel_row.count = 0
        _vel_row.total = Decimal("0")
        _vel_row.expires_at = timezone.now() + timedelta(seconds=300)
        _vel_row.save = MagicMock()
        # R13 M-3: the reservation runs inside transaction.atomic(); stub it
        # (the file's own _RecordingAtomic pattern) so SimpleTestCase never
        # touches the DB - the mock velocity row above stands in for the cap.
        self._atomic_patcher = patch("django.db.transaction.atomic", _RecordingAtomic())
        self._atomic_patcher.start()
        self.addCleanup(self._atomic_patcher.stop)
        self._vel_patcher = patch("accounts.models.InstantChargeVelocity")
        _mock_vel = self._vel_patcher.start()
        _mock_vel.objects.filter.return_value.delete.return_value = (0, {})
        _mock_vel.objects.select_for_update.return_value.get_or_create.return_value = (
            _vel_row,
            True,
        )
        _mock_vel.objects.select_for_update.return_value.filter.return_value.first.return_value = _vel_row
        self.addCleanup(self._vel_patcher.stop)
        self.factory = APIRequestFactory()
        self.view = OwnerWalletChargeView.as_view()
        # H-6: the view checks Customer for suspension — mock it so these
        # SimpleTestCase tests never touch the DB (not suspended). The view
        # imports Customer LOCALLY inside post(), so the patch target is
        # accounts.models.Customer (menu.views.Customer does not exist).
        self._cust_patcher = patch("accounts.models.Customer")
        mock_cust = self._cust_patcher.start()
        mock_cust.objects.filter.return_value.exists.return_value = False
        self.addCleanup(self._cust_patcher.stop)

    def _post(self, data, user=None, tenant=None):
        req = self.factory.post("/api/owner/wallet/charge/", data, format="json")
        req.user = user or _owner()
        req.tenant = tenant or SimpleNamespace(id=1)
        return self.view(req)

    def test_non_owner_403(self):
        self.assertEqual(self._post({"token": "x", "amount": "10"}, user=_outsider()).status_code, status.HTTP_403_FORBIDDEN)

    def test_missing_token_400(self):
        resp = self._post({"amount": "10"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "missing_token")

    def test_bad_token_400(self):
        resp = self._post({"token": "not-a-valid-token", "amount": "10"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid")

    def test_valid_token_but_bad_amount_400(self):
        token = signing.dumps({"cid": 5}, salt=_WALLET_PAY_SALT)
        resp = self._post({"token": token, "amount": "abc"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_above_threshold_creates_pending_request_without_charging(self):
        """Amount over the approval threshold (default 50) → 202 pending, no debit."""
        token = signing.dumps({"cid": 5}, salt=_WALLET_PAY_SALT)
        cr = MagicMock(id=7)
        cr.expires_at.isoformat.return_value = "2026-06-03T15:00:00+00:00"
        with patch("accounts.models.WalletChargeRequest.objects") as mock_cr, \
             patch("accounts.wallet_service.debit_wallet") as mock_debit:
            mock_cr.get_or_create.return_value = (cr, True)
            resp = self._post({"token": token, "amount": "100.00"})
        self.assertEqual(resp.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(resp.data["status"], "pending")
        self.assertEqual(resp.data["request_id"], 7)
        mock_debit.assert_not_called()

    def test_above_threshold_retry_without_key_reuses_fingerprint_key(self):
        """Gap-hunt 2026-11-22 (W P1-3): two identical above-threshold POSTs with no
        client idempotency_key must map to the SAME server fingerprint key, so the
        second is a replay of the first charge request instead of a second mint.
        """
        token = signing.dumps({"cid": 5}, salt=_WALLET_PAY_SALT)
        cr = MagicMock(id=7)
        cr.expires_at.isoformat.return_value = "2026-06-03T15:00:00+00:00"
        user = _owner()
        user.id = 3  # fixed actor id so the fingerprint is deterministic
        with patch("accounts.models.WalletChargeRequest.objects") as mock_cr, \
             patch("accounts.wallet_service.debit_wallet") as mock_debit:
            mock_cr.get_or_create.return_value = (cr, True)
            resp1 = self._post({"token": token, "amount": "100.00"}, user=user)
            resp2 = self._post({"token": token, "amount": "100.00"}, user=user)
        self.assertEqual(resp1.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(resp2.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(resp1.data["request_id"], resp2.data["request_id"])
        self.assertEqual(mock_cr.get_or_create.call_count, 2)
        keys = [c.kwargs["idempotency_key"] for c in mock_cr.get_or_create.call_args_list]
        self.assertEqual(keys[0], keys[1])  # same fingerprint, not a fresh random key
        self.assertIn(":fp:", keys[0])
        self.assertTrue(keys[0].startswith("ownercharge:"))
        mock_debit.assert_not_called()

    def test_at_or_below_threshold_charges_instantly(self):
        """Amount within the threshold → instant debit, 200 charged."""
        token = signing.dumps({"cid": 5}, salt=_WALLET_PAY_SALT)
        tx = MagicMock()
        tx.balance_after = "40.00"
        with patch("accounts.wallet_service.debit_wallet", return_value=tx) as mock_debit:
            resp = self._post({"token": token, "amount": "10.00"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "charged")
        mock_debit.assert_called_once()

    def test_order_tied_charge_writes_orderpayment_row(self):
        """S1: when order_number is supplied, the charge must be tied to that
        order as a real OrderPayment (method=wallet) row — not just an update to
        wallet_amount_paid — so OwnerOrderMarkPaidView's reconciliation guard has
        a real ledger figure to check the settle against."""
        token = signing.dumps({"cid": 5}, salt=_WALLET_PAY_SALT)
        tx = MagicMock()
        tx.id = 555
        tx.balance_after = "40.00"
        charged_order = MagicMock(id=77)
        # Real bill figures: the R9-13 strict recheck reads the net
        # outstanding off this row — a MagicMock total/wallet makes the
        # real _order_collected_net raise and the recheck 503.
        charged_order.total = Decimal("100.00")
        charged_order.wallet_amount_paid = Decimal("0.00")
        charged_order.status = Order.Status.PENDING
        charged_order.payment_status = Order.PaymentStatus.UNPAID
        with patch("accounts.wallet_service.debit_wallet", return_value=tx), \
             patch("django.db.transaction.atomic", _RecordingAtomic()), \
             patch("menu.views.Order.objects") as mock_order_objects, \
             patch("menu.views.OrderPayment.objects") as mock_op_objects, \
             patch("menu.views._order_collected_net", return_value=Decimal("0.00")), \
             patch("menu.views._settle_order_if_wallet_covers"):
            mock_order_objects.filter.return_value.update.return_value = 1
            mock_order_objects.filter.return_value.only.return_value.first.return_value = charged_order
            mock_order_objects.select_for_update.return_value.filter.return_value.only.return_value.first.return_value = charged_order
            resp = self._post({"token": token, "amount": "10.00", "order_number": "ORD-9"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mock_op_objects.create.assert_called_once()
        _, kwargs = mock_op_objects.create.call_args
        self.assertEqual(kwargs["order"], charged_order)
        self.assertEqual(kwargs["amount"], Decimal("10.00"))
        self.assertEqual(kwargs["method"], OrderPayment.Method.WALLET)
        # The ledger row is anchored on the stable wallet-tx id so a debit replay can't
        # write a duplicate (see the replay test below).
        self.assertEqual(kwargs["idempotency_key"], "ownercharge:555")
        # Fresh charge → the bill counter is incremented.
        mock_order_objects.filter.return_value.update.assert_called_once()

    def test_order_tied_charge_replay_does_not_double_apply(self):
        """Idempotency: a retry (dropped response / double-tap) re-runs the view with the same
        pay-code; debit_wallet returns the SAME tx (no second debit), so the OrderPayment insert
        hits the unique idempotency_key and raises IntegrityError. The bill counter increment
        MUST be skipped on that replay — otherwise wallet_amount_paid double-counts and
        _order_collected() over-reports, silently under-collecting real revenue."""
        token = signing.dumps({"cid": 5}, salt=_WALLET_PAY_SALT)
        tx = MagicMock()
        tx.id = 555
        tx.balance_after = "40.00"
        charged_order = MagicMock(id=77)
        # Real bill figures: the R9-13 strict recheck reads the net
        # outstanding off this row — a MagicMock total/wallet makes the
        # real _order_collected_net raise and the recheck 503.
        charged_order.total = Decimal("100.00")
        charged_order.wallet_amount_paid = Decimal("0.00")
        charged_order.status = Order.Status.PENDING
        charged_order.payment_status = Order.PaymentStatus.UNPAID
        with patch("accounts.wallet_service.debit_wallet", return_value=tx), \
             patch("django.db.transaction.atomic", _RecordingAtomic()), \
             patch("menu.views.Order.objects") as mock_order_objects, \
             patch("menu.views.OrderPayment.objects") as mock_op_objects, \
             patch("menu.views._order_collected_net", return_value=Decimal("0.00")), \
             patch("menu.views._settle_order_if_wallet_covers") as mock_settle:
            mock_order_objects.filter.return_value.only.return_value.first.return_value = charged_order
            mock_order_objects.select_for_update.return_value.filter.return_value.only.return_value.first.return_value = charged_order
            mock_op_objects.create.side_effect = IntegrityError("duplicate key")
            resp = self._post({"token": token, "amount": "10.00", "order_number": "ORD-9"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mock_op_objects.create.assert_called_once()
        # Replay: the wallet_amount_paid increment is NOT applied a second time.
        mock_order_objects.filter.return_value.update.assert_not_called()
        # The settle check still runs (it is idempotent).
        mock_settle.assert_called_once()

    def test_instant_retry_without_key_reuses_fingerprint_key(self):
        """Gap-hunt Wave B (W P2-9): two identical instant (sub-threshold) POSTs with no
        client idempotency_key must map to the SAME server fingerprint key, so the
        second is a debit replay (no second debit) instead of a fresh charge. A fresh
        scan (new pay-token) with the same amount is a NEW charge — the token is part
        of the fingerprint because the token IS the consent on the instant path."""
        token = signing.dumps({"cid": 5}, salt=_WALLET_PAY_SALT)
        tx = MagicMock()
        tx.balance_after = "40.00"
        user = _owner()
        user.id = 3  # fixed actor id so the fingerprint is deterministic
        with patch("accounts.wallet_service.debit_wallet", return_value=tx) as mock_debit:
            resp1 = self._post({"token": token, "amount": "10.00"}, user=user)
            resp2 = self._post({"token": token, "amount": "10.00"}, user=user)
            # A new scan (new token, same amount, same customer) is a new charge.
            token2 = signing.dumps({"cid": 5, "n": 1}, salt=_WALLET_PAY_SALT)
            resp3 = self._post({"token": token2, "amount": "10.00"}, user=user)
        self.assertEqual(resp1.status_code, status.HTTP_200_OK)
        self.assertEqual(resp2.status_code, status.HTTP_200_OK)
        self.assertEqual(resp3.status_code, status.HTTP_200_OK)
        self.assertEqual(mock_debit.call_count, 3)
        keys = [c.kwargs["idempotency_key"] for c in mock_debit.call_args_list]
        self.assertEqual(keys[0], keys[1])  # same scan → same fingerprint key
        self.assertIn(":fp:", keys[0])
        self.assertTrue(keys[0].startswith("ownercharge:"))
        self.assertNotEqual(keys[0], keys[2])  # new scan → new key → new charge

    def test_no_order_number_does_not_write_orderpayment(self):
        """The general (non-settle) wallet charge use — no order_number supplied —
        must be untouched: no OrderPayment row, only the wallet debit."""
        token = signing.dumps({"cid": 5}, salt=_WALLET_PAY_SALT)
        tx = MagicMock()
        tx.balance_after = "40.00"
        with patch("accounts.wallet_service.debit_wallet", return_value=tx), \
             patch("menu.views.OrderPayment.objects") as mock_op_objects:
            resp = self._post({"token": token, "amount": "10.00"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mock_op_objects.create.assert_not_called()


    # ── R6-03: order validation before any debit ────────────────────────────

    def _charge_order(self, status_val=Order.Status.PENDING,
                      payment_status_val=Order.PaymentStatus.UNPAID,
                      total="100.00", wallet_paid="0.00"):
        o = MagicMock()
        o.status = status_val
        o.payment_status = payment_status_val
        o.total = Decimal(total)
        o.wallet_amount_paid = Decimal(wallet_paid)
        return o

    def test_overpay_charge_refused_409_wallet_untouched(self):
        """R6-03: instant charge 150 against a 100 order (outstanding 100) →
        409 overpay, no debit, no ledger row."""
        token = signing.dumps({"cid": 5}, salt=_WALLET_PAY_SALT)
        tx = MagicMock()
        tx.balance_after = "40.00"
        order = self._charge_order()
        with patch("accounts.wallet_service.debit_wallet", return_value=tx) as mock_debit, \
             patch("menu.views.Order.objects") as mock_order_objects, \
             patch("menu.views._order_collected_net", return_value=Decimal("0.00")):
            mock_order_objects.filter.return_value.only.return_value.first.return_value = order
            resp = self._post({"token": token, "amount": "150.00", "order_number": "ORD-9"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "overpay")
        self.assertEqual(resp.data["outstanding"], "100.00")
        mock_debit.assert_not_called()

    def test_unknown_order_number_404_no_debit(self):
        """R6-03: a typo'd order number → 404, wallet untouched."""
        token = signing.dumps({"cid": 5}, salt=_WALLET_PAY_SALT)
        tx = MagicMock()
        tx.balance_after = "40.00"
        with patch("accounts.wallet_service.debit_wallet", return_value=tx) as mock_debit, \
             patch("menu.views.Order.objects") as mock_order_objects:
            mock_order_objects.filter.return_value.only.return_value.first.return_value = None
            resp = self._post({"token": token, "amount": "10.00", "order_number": "ORD-TYPO"})
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(resp.data["code"], "order_not_found")
        mock_debit.assert_not_called()

    def test_charge_on_paid_order_409_no_debit(self):
        """R6-03: charge against an already-PAID order → 409, wallet untouched."""
        token = signing.dumps({"cid": 5}, salt=_WALLET_PAY_SALT)
        tx = MagicMock()
        tx.balance_after = "40.00"
        order = self._charge_order(payment_status_val=Order.PaymentStatus.PAID)
        with patch("accounts.wallet_service.debit_wallet", return_value=tx) as mock_debit, \
             patch("menu.views.Order.objects") as mock_order_objects, \
             patch("menu.views._order_collected_net", return_value=Decimal("100.00")):
            mock_order_objects.filter.return_value.only.return_value.first.return_value = order
            resp = self._post({"token": token, "amount": "10.00", "order_number": "ORD-9"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "already_paid")
        mock_debit.assert_not_called()

    def test_charge_on_cancelled_order_409_no_debit(self):
        """R6-03: charge against a CANCELLED order → 409, wallet untouched."""
        token = signing.dumps({"cid": 5}, salt=_WALLET_PAY_SALT)
        tx = MagicMock()
        tx.balance_after = "40.00"
        order = self._charge_order(status_val=Order.Status.CANCELLED)
        with patch("accounts.wallet_service.debit_wallet", return_value=tx) as mock_debit, \
             patch("menu.views.Order.objects") as mock_order_objects, \
             patch("menu.views._order_collected_net", return_value=Decimal("0.00")):
            mock_order_objects.filter.return_value.only.return_value.first.return_value = order
            resp = self._post({"token": token, "amount": "10.00", "order_number": "ORD-9"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "order_cancelled")
        mock_debit.assert_not_called()

    def test_above_threshold_bad_order_creates_no_request(self):
        """R6-03: above-threshold charge against an order with 50 outstanding
        for 100 → 409 overpay, no charge request minted, no debit."""
        token = signing.dumps({"cid": 5}, salt=_WALLET_PAY_SALT)
        order = self._charge_order(total="50.00")
        with patch("accounts.models.WalletChargeRequest.objects") as mock_cr, \
             patch("accounts.wallet_service.debit_wallet") as mock_debit, \
             patch("menu.views.Order.objects") as mock_order_objects, \
             patch("menu.views._order_collected_net", return_value=Decimal("0.00")):
            mock_order_objects.filter.return_value.only.return_value.first.return_value = order
            resp = self._post({"token": token, "amount": "100.00", "order_number": "ORD-9"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "overpay")
        mock_cr.get_or_create.assert_not_called()
        mock_debit.assert_not_called()


# ── _sync_charged_request_bills (W P1-4) ──────────────────────────────────────

class SyncChargedRequestBillsTests(SimpleTestCase):
    """The claim (bill_synced flip) and the bill application must commit together in
    ONE atomic block — a crash between them must not lose the amount."""

    def _run(self, *, claim_rows=1, bill_side_effect=None, order=None):
        rec = _RecordingAtomic()
        with patch("accounts.models.WalletChargeRequest") as WCR, \
             patch("menu.views.Order") as O, \
             patch("menu.views.OrderPayment") as OP, \
             patch("menu.views._settle_order_if_wallet_covers") as settle, \
             patch("menu.views._order_collected_net", return_value=Decimal("0.00")), \
             patch("accounts.wallet_service.credit_wallet") as credit, \
             patch("django.db.transaction.atomic", rec):
            self._credit = credit
            WCR.Status.CHARGED = "charged"
            # R6-20: the sync now also reads wallet_tx_id for the ledger anchor.
            # R7-03: values_list now also carries customer_id for the orphan refund.
            WCR.objects.filter.return_value.values_list.return_value = [
                (1, "ORD-1", Decimal("25.00"), 555, None)
            ]
            WCR.objects.filter.return_value.update.return_value = claim_rows
            if order is None:
                order = MagicMock()
                order.status = Order.Status.PENDING
                order.payment_status = Order.PaymentStatus.UNPAID
                order.total = Decimal("100.00")
                order.wallet_amount_paid = Decimal("0.00")
            # Mock-harness note: Order itself is patched, so the enum members
            # the production code compares against are mock attributes, not the
            # real TextChoices members the test sets. Map any real enum member on
            # the mock order to the patched class's attribute of the same name so
            # the comparisons resolve (same mock object on both sides).
            for _attr, _enum_cls in (("status", Order.Status), ("payment_status", Order.PaymentStatus)):
                _v = getattr(order, _attr, None)
                if isinstance(_v, _enum_cls):
                    setattr(order, _attr, getattr(getattr(O, _enum_cls.__name__), _v.name))
            O.objects.filter.return_value.only.return_value.first.return_value = order
            if bill_side_effect is not None:
                O.objects.filter.return_value.update.side_effect = bill_side_effect
            result = _sync_charged_request_bills(1, ["ORD-1"])
        return result, rec, WCR, O, settle, OP

    def test_happy_path_applies_once_inside_one_atomic_block(self):
        result, rec, WCR, O, settle, OP = self._run()
        self.assertEqual(result, {"ORD-1": Decimal("25.00")})
        self.assertEqual(rec.entered, 1)  # claim + apply shared ONE atomic block
        self.assertEqual(rec.exit_exceptions, [None])  # clean commit
        WCR.objects.filter.return_value.update.assert_called_once()
        O.objects.filter.return_value.update.assert_called_once()
        settle.assert_called_once_with("ORD-1", tenant_id=1)
        # R6-20: the ledger row is created inside the same block, anchored on
        # the approved wallet tx id.
        OP.objects.create.assert_called_once()
        self.assertEqual(
            OP.objects.create.call_args.kwargs["idempotency_key"], "ownercharge:555"
        )

    def test_sync_skips_cancelled_order_and_marks_synced(self):
        """R6-03: a charge approved before the order was cancelled must NOT land
        on the bill — the request is marked synced (no infinite retry) and the
        amount is not applied."""
        cancelled = MagicMock()
        cancelled.status = Order.Status.CANCELLED
        cancelled.payment_status = Order.PaymentStatus.UNPAID
        cancelled.total = Decimal("100.00")
        cancelled.wallet_amount_paid = Decimal("0.00")
        result, rec, WCR, O, settle, OP = self._run(order=cancelled)
        self.assertEqual(result, {})
        O.objects.filter.return_value.update.assert_not_called()
        OP.objects.create.assert_not_called()
        settle.assert_not_called()
        # R7-03: the orphaned charge is refunded to the wallet inside the same
        # atomic block, and the request is marked synced + refunded in one update.
        self._credit.assert_called_once_with(
            None, Decimal("25.00"),
            tx_type=WalletTransaction.Type.REFUND,
            idempotency_key="chargeorphan:public:1",
            reference="ORD-1",
            note="Refund of orphaned wallet charge (order cancelled/settled before sync)",
            tenant_id=1,
            require_verified=False,
        )
        WCR.objects.filter.return_value.update.assert_called_once_with(
            bill_synced=True, charge_refunded=True
        )

    def test_sync_skips_overpay_and_marks_synced(self):
        """R6-03: a 25.00 charge against an order with only 10.00 outstanding
        must not be applied to the bill."""
        order = MagicMock()
        order.status = Order.Status.PENDING
        order.payment_status = Order.PaymentStatus.UNPAID
        order.total = Decimal("10.00")
        order.wallet_amount_paid = Decimal("0.00")
        result, rec, WCR, O, settle, OP = self._run(order=order)
        self.assertEqual(result, {})
        O.objects.filter.return_value.update.assert_not_called()
        OP.objects.create.assert_not_called()
        # R7-03: overpay skip also refunds the orphaned charge.
        self._credit.assert_called_once_with(
            None, Decimal("25.00"),
            tx_type=WalletTransaction.Type.REFUND,
            idempotency_key="chargeorphan:public:1",
            reference="ORD-1",
            note="Refund of orphaned wallet charge (order cancelled/settled before sync)",
            tenant_id=1,
            require_verified=False,
        )
        WCR.objects.filter.return_value.update.assert_called_once_with(
            bill_synced=True, charge_refunded=True
        )

    def test_failed_bill_update_rolls_the_claim_back(self):
        """W P1-4: if the bill update fails, the atomic block exits WITH the
        exception — the claim rolls back, the request stays unsynced, and nothing
        is counted as applied. Before the fix there was no atomic block at all, so
        the claim would have committed and the amount been lost."""
        result, rec, WCR, O, settle, OP = self._run(bill_side_effect=Exception("boom"))
        self.assertEqual(result, {})
        self.assertEqual(rec.entered, 1)
        self.assertEqual(len(rec.exit_exceptions), 1)
        self.assertIsNotNone(rec.exit_exceptions[0])  # exited with the exception
        settle.assert_not_called()

    def test_lost_claim_is_not_applied(self):
        """A concurrent caller already flipped bill_synced (claim returns 0): the
        bill is not applied a second time."""
        result, rec, WCR, O, settle, OP = self._run(claim_rows=0)
        self.assertEqual(result, {})
        O.objects.filter.return_value.update.assert_not_called()
        settle.assert_not_called()

# ═══════════════════════════════════════════════════════════════════════════════
# R8-03 — wallet-charge validation must allow exactly the NET outstanding:
# tab 100 (30W row + 20C row), void 50 -> total 50, wallet refunded 30,
# net collected 20, outstanding 30. A charge of 30.00 is allowed; 30.01
# 409s overpay with outstanding "30.00" (gross would 409 everything).
# ═══════════════════════════════════════════════════════════════════════════════

class ValidateWalletChargeOrderNettedTests(SimpleTestCase):
    """R8-03: _validate_wallet_charge_order reads the net outstanding."""

    def _order(self):
        order = Order(
            id=5,
            order_number="ORD-V",
            status=Order.Status.READY,
            total=Decimal("50.00"),
            wallet_amount_paid=Decimal("0"),
            payment_status=Order.PaymentStatus.UNPAID,
        )
        order.save = MagicMock()
        return order

    def _rows(self):
        w = MagicMock()
        w.amount = Decimal("30.00")
        w.method = OrderPayment.Method.WALLET
        c = MagicMock()
        c.amount = Decimal("20.00")
        c.method = OrderPayment.Method.CASH
        return [w, c]

    def test_charge_of_exactly_net_outstanding_allowed(self):
        order = self._order()
        with (
            patch("menu.models.OrderPayment") as mock_op,
            patch("menu.views._prior_wallet_refunds", return_value=Decimal("30.00")),
        ):
            mock_op.objects.filter.return_value = self._rows()
            mock_op.Method.WALLET = "wallet"
            self.assertIsNone(
                _validate_wallet_charge_order(
                    "ORD-V", Decimal("30.00"), order=order, tenant_id=1
                )
            )

    def test_charge_above_net_outstanding_409s_with_net_figure(self):
        order = self._order()
        with (
            patch("menu.models.OrderPayment") as mock_op,
            patch("menu.views._prior_wallet_refunds", return_value=Decimal("30.00")),
        ):
            mock_op.objects.filter.return_value = self._rows()
            mock_op.Method.WALLET = "wallet"
            resp = _validate_wallet_charge_order(
                "ORD-V", Decimal("30.01"), order=order, tenant_id=1
            )
        self.assertIsNotNone(resp)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "overpay")
        self.assertEqual(resp.data["outstanding"], "30.00")


# ═══════════════════════════════════════════════════════════════════════════════
# R9-01 — _settle_order_if_wallet_covers must read the NET figure: after a
# void-refund + append the gross figure can clear the total while net money
# is still owed, flipping the bill PAID short (W8-A dismissal overturned).
# R9-13 — _validate_wallet_charge_order fails CLOSED in the instant-charge
# recheck only (strict=True): an unreadable outstanding returns 503
# order_unreadable instead of None; the pre-debit path stays fail-open.
# ═══════════════════════════════════════════════════════════════════════════════

class SettleOrderIfWalletCoversNetTests(SimpleTestCase):
    """R9-01: the settle helper flips only on net cover."""

    def _order(self, total):
        order = Order(
            id=9,
            order_number="ORD-9",
            status=Order.Status.READY,
            total=Decimal(total),
            wallet_amount_paid=Decimal("0"),
            payment_status=Order.PaymentStatus.UNPAID,
        )
        order.save = MagicMock()
        return order

    def _rows(self, amounts):
        # amounts: [(amount, method)] — ledger rows as _order_collected sees them.
        rows = []
        for amount, method in amounts:
            row = MagicMock()
            row.amount = Decimal(amount)
            row.method = method
            rows.append(row)
        return rows

    def _ledger_ctx(self, order, rows, refunds):
        """Context driving the REAL _order_collected_net on `order` with the
        ledger mocked to `rows` and prior void/comp refunds mocked to
        `refunds`; the order lookup returns `order` and the settle side
        effects (broadcast, referral) are stubbed."""
        from contextlib import ExitStack

        stack = ExitStack()
        mock_objects = stack.enter_context(patch("menu.views.Order.objects"))
        mock_op = stack.enter_context(patch("menu.models.OrderPayment"))
        stack.enter_context(
            patch("menu.views._prior_wallet_refunds", return_value=Decimal(refunds))
        )
        stack.enter_context(patch("menu.views._broadcast_order_change"))
        stack.enter_context(patch("menu.views._maybe_award_referral_on_paid"))
        mock_objects.filter.return_value.only.return_value.first.return_value = order
        mock_op.objects.filter.return_value = rows
        mock_op.Method.WALLET = "wallet"
        return stack

    def test_net_short_after_void_refund_and_append_does_not_flip(self):
        """R9-01 chain, net terms: tab 100 (20W + 80C), void 50 -> wallet
        refunded 20, append 40 -> total 90, instant charge 5 -> gross 105,
        net 85 < 90. The settle must NOT flip the bill PAID (gross would)."""
        from menu.views import _order_collected_net

        order = self._order("90.00")
        rows = self._rows([
            ("20.00", "wallet"), ("80.00", "cash"), ("5.00", "wallet"),
        ])
        with self._ledger_ctx(order, rows, "20.00"):
            # Guard against a vacuous pass: the harness really computes net 85.
            self.assertEqual(_order_collected_net(order, 1), Decimal("85.00"))
            _settle_order_if_wallet_covers("ORD-9", tenant_id=1)
        self.assertEqual(order.payment_status, Order.PaymentStatus.UNPAID)
        order.save.assert_not_called()

    def test_exact_net_cover_flips_paid(self):
        """R9-01 control: same tab with an exact-cover charge (10 after the
        append) -> net 90 == total 90 -> PAID, as before."""
        order = self._order("90.00")
        rows = self._rows([
            ("20.00", "wallet"), ("80.00", "cash"), ("10.00", "wallet"),
        ])
        with self._ledger_ctx(order, rows, "20.00"):
            _settle_order_if_wallet_covers("ORD-9", tenant_id=1)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)
        self.assertIsNotNone(order.paid_at)
        order.save.assert_called_once_with(
            update_fields=["payment_status", "paid_at", "updated_at"]
        )

    def test_tenant_id_reaches_the_net_read(self):
        """The tenant_id the callers pass must reach _order_collected_net —
        it scopes the void/comp refund netting to this tenant."""
        order = self._order("90.00")
        with (
            patch("menu.views.Order.objects") as mock_objects,
            patch("menu.views._order_collected_net", return_value=Decimal("90.00")) as mock_net,
            patch("menu.views._broadcast_order_change"),
            patch("menu.views._maybe_award_referral_on_paid"),
        ):
            mock_objects.filter.return_value.only.return_value.first.return_value = order
            _settle_order_if_wallet_covers("ORD-9", tenant_id=7)
        mock_net.assert_called_once_with(order, 7, strict=True)
        self.assertEqual(order.payment_status, Order.PaymentStatus.PAID)


class ValidateWalletChargeOrderStrictTests(SimpleTestCase):
    """R9-13: the instant-charge recheck fails closed (strict=True)."""

    def _order(self):
        order = Order(
            id=5,
            order_number="ORD-V",
            status=Order.Status.READY,
            total=Decimal("50.00"),
            wallet_amount_paid=Decimal("0"),
            payment_status=Order.PaymentStatus.UNPAID,
        )
        order.save = MagicMock()
        return order

    def test_unreadable_outstanding_503s_when_strict_none_when_not(self):
        """_order_collected_net raises inside the recheck: strict=True ->
        503 order_unreadable (the caller reverses the debit); the default
        pre-debit path stays fail-open (None) so a transient read failure
        still degrades to the sync-time check."""
        order = self._order()
        with patch("menu.views._order_collected_net", side_effect=Exception("ledger down")):
            strict_resp = _validate_wallet_charge_order(
                "ORD-V", Decimal("60.00"), order=order, tenant_id=1, strict=True
            )
            open_resp = _validate_wallet_charge_order(
                "ORD-V", Decimal("60.00"), order=order, tenant_id=1
            )
        self.assertIsNotNone(strict_resp)
        self.assertEqual(strict_resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(strict_resp.data["code"], "order_unreadable")
        self.assertIsNone(open_resp)

    def test_healthy_read_still_409s_overpay_when_strict(self):
        """Same setup with the read healthy -> the strict recheck still 409s
        overpay exactly as the R7-10 recheck does today."""
        order = self._order()
        with patch("menu.views._order_collected_net", return_value=Decimal("40.00")):
            resp = _validate_wallet_charge_order(
                "ORD-V", Decimal("60.00"), order=order, tenant_id=1, strict=True
            )
        self.assertIsNotNone(resp)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "overpay")
        self.assertEqual(resp.data["outstanding"], "10.00")

# ═════════════════════════════════════════════════════════════════════════════
# R13 M-3 — instant-charge velocity cap is DB-backed (not cache-only).
# DB-backed; appended by the round-13 fix wave, 9 Dec 2026.
# ═════════════════════════════════════════════════════════════════════════════
import itertools as _itertools_m3

import pytest as _pytest_m3

import _dbprobe as _dbprobe_m3

from decimal import Decimal as _DecimalM3
from django.core import signing as _signing_m3
from django.core.cache import cache as _cache_m3
from django.db import connection as _connection_m3
from django.db import OperationalError as _OperationalErrorM3
from django.test import TransactionTestCase as _TransactionTestCaseM3
from django_tenants.utils import schema_context as _schema_context_m3
from rest_framework.test import APIRequestFactory as _APIRequestFactoryM3
from rest_framework.test import force_authenticate as _force_authenticate_m3
from unittest.mock import patch as _patch_m3

from accounts.models import (
    Customer as _CustomerM3,
    InstantChargeVelocity as _ICVM3,
    User as _UserM3,
)
from accounts.views import _WALLET_PAY_SALT as _SALT_M3
from menu.views import OwnerWalletChargeView as _OwnerWalletChargeViewM3
from tenancy.models import Plan as _PlanM3
from tenancy.models import Tenant as _TenantM3

_DB_AVAILABLE_M3 = _dbprobe_m3.db_available()

_phone_seq_m3 = _itertools_m3.count(600910010)


def _uphone_m3():
    return "+212" + str(next(_phone_seq_m3))


@_pytest_m3.mark.skipif(not _DB_AVAILABLE_M3, reason="Postgres not available locally")
class TestInstantChargeVelocityDbBacked(_TransactionTestCaseM3):
    """R13 M-3: the instant-charge cap (5 charges / 100 MAD per pay-token)
    is a DB row now, not a cache entry — it survives a cache flush, and a
    failed charge never burns a slot. Follows the _MoneyRailDBBase pattern
    (real tenant schema, dropped in tearDownClass)."""

    SCHEMA = "h1_owner_charge"
    PLAN_CODE = "h1-owner-charge"

    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with _connection_m3.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{cls.SCHEMA}" CASCADE')
        _TenantM3.objects.filter(schema_name=cls.SCHEMA).delete()
        _PlanM3.objects.filter(code=cls.PLAN_CODE).delete()
        cls._plan = _PlanM3.objects.create(name="H1 owner charge plan", code=cls.PLAN_CODE)
        tenant = _TenantM3(
            schema_name=cls.SCHEMA,
            name="H1 Owner Charge Tenant",
            slug="h1-owner-charge",
            plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

    @classmethod
    def tearDownClass(cls):
        try:
            with _connection_m3.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{cls.SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            _PlanM3.objects.filter(code=cls.PLAN_CODE).delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        _cache_m3.clear()
        self.addCleanup(_cache_m3.clear)
        # _fixture_teardown is overridden (no stock TRUNCATE), so public-schema
        # rows from earlier tests persist — reset per test.
        with _connection_m3.cursor() as cur:
            cur.execute("DELETE FROM accounts_instantchargevelocity")
            cur.execute("DELETE FROM accounts_wallettransaction")
            cur.execute("DELETE FROM accounts_tenantcustomerlink")
            cur.execute(
                "DELETE FROM sales_adminauditlog WHERE actor_id IN "
                "(SELECT id FROM accounts_user WHERE username = 'owner_h1c')"
            )
            cur.execute("DELETE FROM accounts_user WHERE username = 'owner_h1c'")
            cur.execute("DELETE FROM accounts_customer")
        self.owner = _UserM3.objects.create_user(
            username="owner_h1c",
            # No password: force_authenticate() signs the requests in.
            role=_UserM3.Roles.TENANT_OWNER,
            tenant=self.tenant_row,
        )
        self.factory = _APIRequestFactoryM3()
        self.view = _OwnerWalletChargeViewM3.as_view()

    def _customer(self, balance="500.00"):
        return _CustomerM3.objects.create(
            phone=_uphone_m3(),
            phone_verified=True,
            wallet_balance=_DecimalM3(balance),
        )

    def _token(self, customer):
        # Same-second tokens are identical — one token = one cap bucket,
        # which is exactly what the cap keys on.
        return _signing_m3.dumps({"cid": customer.id}, salt=_SALT_M3)

    def _charge(self, customer, amount, key=None, token=None):
        body = {"token": token or self._token(customer), "amount": str(amount)}
        if key is not None:
            body["idempotency_key"] = key
        req = self.factory.post("/api/owner/wallet/charge/", body, format="json")
        req.tenant = self.tenant_row
        _force_authenticate_m3(req, user=self.owner)
        with _schema_context_m3(self.SCHEMA):
            return self.view(req)

    def test_five_charges_then_sixth_is_429_after_cache_flush(self):
        """M-3 (DB): 5 instant charges of 10.00 succeed; cache.clear() in
        between (the old cache-only cap would reset here); the 6th is still
        429 instant_cap and no money moves on it."""
        cust = self._customer()
        token = self._token(cust)
        for i in range(5):
            r = self._charge(cust, "10.00", key=f"m3-count-{i}", token=token)
            self.assertEqual(r.status_code, 200, r.data)
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, _DecimalM3("450.00"))
        _cache_m3.clear()  # the old cache cap would reset here — the DB row must not
        r = self._charge(cust, "10.00", key="m3-count-5", token=token)
        self.assertEqual(r.status_code, 429, r.data)
        self.assertEqual(r.data.get("code"), "instant_cap")
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, _DecimalM3("450.00"))
        vel = _ICVM3.objects.get(customer_id=cust.id)
        self.assertEqual(vel.count, 5)
        self.assertEqual(vel.total, _DecimalM3("50.00"))

    def test_total_cap_blocks_third_40_charge(self):
        """M-3 (DB): cumulative total 100 MAD trips the cap even though the
        count (2) is under 5."""
        cust = self._customer()
        token = self._token(cust)
        self.assertEqual(
            self._charge(cust, "40.00", key="m3-total-0", token=token).status_code,
            200,
        )
        self.assertEqual(
            self._charge(cust, "40.00", key="m3-total-1", token=token).status_code,
            200,
        )
        r = self._charge(cust, "40.00", key="m3-total-2", token=token)
        self.assertEqual(r.status_code, 429, r.data)
        self.assertEqual(r.data.get("code"), "instant_cap")
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, _DecimalM3("420.00"))

    def test_failed_charge_does_not_burn_a_slot(self):
        """M-3 (DB): a 402 (insufficient funds) releases its reserved slot,
        so funding the customer afterwards still allows 5 full charges."""
        cust = self._customer(balance="30.00")
        token = self._token(cust)
        r = self._charge(cust, "40.00", key="m3-fail-0", token=token)
        self.assertEqual(r.status_code, 402, r.data)
        self.assertEqual(_ICVM3.objects.filter(customer_id=cust.id).count(), 1)
        vel = _ICVM3.objects.get(customer_id=cust.id)
        self.assertEqual((vel.count, vel.total), (0, _DecimalM3("0.00")))
        cust.wallet_balance = _DecimalM3("500.00")
        cust.save(update_fields=["wallet_balance"])
        for i in range(5):
            r = self._charge(cust, "10.00", key=f"m3-fail-{i}", token=token)
            self.assertEqual(r.status_code, 200, r.data)
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, _DecimalM3("450.00"))

    def test_cap_store_unavailable_fails_closed_503(self):
        """M-3 (DB): if the velocity counter itself is unreadable the charge
        is REFUSED (503) instead of proceeding uncapped."""
        cust = self._customer()
        with _patch_m3("accounts.models.InstantChargeVelocity") as mock_vel:
            mock_vel.objects.filter.side_effect = _OperationalErrorM3("boom")
            r = self._charge(cust, "10.00", key="m3-503", token=self._token(cust))
        self.assertEqual(r.status_code, 503, r.data)
        self.assertEqual(r.data.get("code"), "instant_cap_unavailable")
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, _DecimalM3("500.00"))
