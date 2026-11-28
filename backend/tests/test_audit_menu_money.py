"""Regression tests for three verified money defects in menu/views.py
(branch fix/audit-menu-money). All mock-based SimpleTestCase — no DB.

  BUG 1 (HIGH — silent revenue loss): the void/comp "Case B" settle predicate on an
        UNPAID order summed the OrderPayment ledger AND wallet_amount_paid. A split-bill
        wallet payment lands in BOTH (StaffOrderPaymentView / OwnerWalletChargeView write
        a WALLET OrderPayment row AND bump wallet_amount_paid), so wallet money was counted
        twice — an order 60-wallet-paid of 100, after voiding a 10 item (new_total 90),
        computed 60+60=120 >= 90 and flipped to PAID, collecting 60 for a 90 order and
        writing off 30. Fixed by using the reconciling _order_collected() helper (each
        wallet payment counted once) minus what the void/comp just refunded.

  BUG 2 (MED — referral double-grant): the referral reward read the stale request-time
        referral_reward_given and issued both credits unconditionally, so two concurrent
        first orders double-credited referrer AND referee. Fixed with an atomic
        compare-and-set (extracted to _award_referral_reward): the referee credit is one
        UPDATE gated on referral_reward_given=False; the referrer is credited only when
        that UPDATE claimed the row (rowcount 1).

  BUG 3 (LOW — stale over-refund): refund_and_cancel_delivery_order re-reads the order
        under the lock into `locked` but refunded order.wallet_amount_paid from the
        pre-lock snapshot. A concurrent void/comp that decremented wallet_amount_paid in
        the window caused an over-refund. Fixed by refunding the post-lock value.
"""
from contextlib import contextmanager
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from menu.models import Order
from menu.views import (
    StaffVoidOrderItemView,
    StaffCompOrderItemView,
    _award_referral_reward,
    _maybe_award_referral_on_paid,
    _staff_order_payload,
    refund_and_cancel_delivery_order,
)
from accounts.models import User


# ── Shared harness for the void/comp settle-predicate tests ────────────────────

class _FakeAtomic:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _user(role=User.Roles.TENANT_OWNER, tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = role
    u.tenant_id = tenant_id
    u.id = 42
    u.get_full_name = MagicMock(return_value="")
    u.username = "owner"
    u.email = "owner@example.com"
    return u


def _item(item_id=901, dish_slug="burger", dish_name="Burger", qty=1,
          subtotal=Decimal("10.00"), is_voided=False, is_comped=False):
    it = MagicMock()
    it.id = item_id
    it.pk = item_id
    it.dish_slug = dish_slug
    it.dish_name = dish_name
    it.qty = qty
    it.unit_price = subtotal
    it.subtotal = subtotal
    it.options = []
    it.note = ""
    it.is_ready = False
    it.is_voided = is_voided
    it.is_comped = is_comped
    it.combo_components = []
    it.save = MagicMock()
    return it


def _wallet_payment(amount, method="wallet"):
    """A stand-in OrderPayment row. _order_collected reads .amount and compares .method
    against OrderPayment.Method.WALLET (patched to "wallet"); _staff_order_payload also
    serializes created_at / recorded_by_name / note, so provide those too."""
    return SimpleNamespace(
        amount=Decimal(str(amount)), method=method,
        created_at="2026-06-12T10:00:00+00:00", recorded_by_name="", note="",
    )


def _order(*, order_id=10, source="direct", commission_rate="0.00",
           commission_amount="0.00", status_val=Order.Status.PENDING,
           payment_status=Order.PaymentStatus.UNPAID, total=Decimal("100.00"),
           wallet_amount_paid=Decimal("0"), customer_id=None, points_earned=0,
           items=None, payment_rows=None):
    o = MagicMock()
    o.id = order_id
    o.pk = order_id
    o.order_number = "ORD-M001"
    o.source = source
    o.commission_rate_applied = Decimal(commission_rate)
    o.commission_amount = Decimal(commission_amount)
    o.status = status_val
    o.fulfillment_type = Order.FulfillmentType.TABLE
    o.payment_status = payment_status
    o.total = total
    o.delivery_fee = Decimal("0")
    o.tip_amount = Decimal("0")
    o.promotion_discount = Decimal("0")
    o.loyalty_discount = Decimal("0")
    o.wallet_amount_paid = wallet_amount_paid
    o.customer_id = customer_id
    o.points_earned = points_earned
    o.redeemed_loyalty_points = 0
    o.table_label = ""
    o.customer_name = "Alice"
    o.customer_note = ""
    o.owner_note = ""
    o.estimated_ready_minutes = None
    o.currency = "MAD"
    o.scheduled_for = None
    o.save = MagicMock()
    o.mark_paid = MagicMock()
    o.created_at = MagicMock()
    o.created_at.isoformat.return_value = "2026-06-12T10:00:00+00:00"
    o.updated_at = MagicMock()
    o.updated_at.isoformat.return_value = "2026-06-12T10:00:00+00:00"

    _items = items or []
    items_qs = MagicMock()
    items_qs.all.return_value = _items
    items_qs.filter.return_value.first.return_value = _items[0] if _items else None
    o.items = items_qs

    # order.payments is NOT used by the fixed predicate (it now uses _order_collected /
    # OrderPayment.objects), but we still stub it with the WALLET row so a REGRESSION to
    # the old sum(order.payments)+wallet_amount_paid predicate would double-count and
    # visibly fail these tests.
    payments_qs = MagicMock()
    payments_qs.all.return_value = payment_rows or []
    o.payments = payments_qs
    return o


class _VoidCompSettleHarness(SimpleTestCase):
    """Drives the real StaffVoidOrderItemView / StaffCompOrderItemView with the DB
    collaborators mocked, controlling only what the settle predicate depends on:
    the locked order's recomputed total (via its item list), wallet_amount_paid, and
    the OrderPayment ledger _order_collected() reads."""

    view = None            # set by subclass
    is_comp = False        # comp CAS filters on is_comped as well

    def setUp(self):
        self.factory = APIRequestFactory()

    def _post(self, order_id=10, item_id=901):
        path = "comp" if self.is_comp else "void"
        req = self.factory.post(
            f"/api/staff/orders/{order_id}/items/{item_id}/{path}/",
            {"reason": "customer changed mind"}, format="json",
        )
        force_authenticate(req, user=_user())
        req.tenant = SimpleNamespace(id=1)
        return self.view(req, order_id=order_id, item_id=item_id)

    def _run(self, initial, locked, payment_rows):
        with patch("menu.views._can_void_order_item", return_value=True), \
                patch("menu.views._can_access_order", return_value=True), \
                patch("menu.views.transaction") as tx_mock, \
                patch("menu.views.Order.objects") as order_om, \
                patch("menu.views.OrderItem") as oi_mock, \
                patch("menu.views.Dish.objects") as dish_om, \
                patch("menu.views._broadcast_order_change"), \
                patch("menu.models.OrderPayment") as op_mock:
            tx_mock.atomic.return_value = _FakeAtomic()
            order_om.prefetch_related.return_value.filter.return_value.first.return_value = initial
            order_om.select_for_update.return_value.prefetch_related.return_value.get.return_value = locked
            order_om.filter.return_value.update.return_value = 1
            oi_mock.objects.filter.return_value.update.return_value = 1  # CAS won
            dish_om.select_for_update.return_value.filter.return_value = []
            op_mock.Method.WALLET = "wallet"
            op_mock.objects.filter.return_value = payment_rows
            return self._post(order_id=initial.id, item_id=901)


class VoidCaseBSettleTests(_VoidCompSettleHarness):
    view = staticmethod(StaffVoidOrderItemView.as_view())
    is_comp = False

    def test_partial_wallet_payment_not_double_counted_stays_unpaid(self):
        """The core HIGH regression. UNPAID order, 60 wallet-paid of 100 with a WALLET
        OrderPayment ledger row of 60 (StaffOrderPaymentView writes BOTH signals). Void a
        10 line → new_total 90. _order_collected counts the 60 ONCE, so 60 < 90 and the
        order is NOT flipped to PAID. The old predicate computed 60+60=120 >= 90 and
        silently wrote off 30."""
        to_void = _item(item_id=901, subtotal=Decimal("10.00"))
        initial = _order(items=[to_void], payment_status=Order.PaymentStatus.UNPAID,
                         wallet_amount_paid=Decimal("60.00"), customer_id=7)
        locked = _order(
            wallet_amount_paid=Decimal("60.00"), customer_id=7,
            payment_status=Order.PaymentStatus.UNPAID,
            items=[_item(item_id=901, subtotal=Decimal("10.00"), is_voided=True),
                   _item(item_id=902, dish_slug="fries", subtotal=Decimal("90.00"))],
            payment_rows=[_wallet_payment("60.00")],
        )
        resp = self._run(initial, locked, payment_rows=[_wallet_payment("60.00")])
        self.assertIn(resp.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))
        # new_total after recompute = 90; collected (wallet counted once) = 60 < 90.
        self.assertEqual(locked.total, Decimal("90.00"))
        locked.mark_paid.assert_not_called()
        self.assertNotEqual(locked.payment_status, Order.PaymentStatus.PAID)

    def test_fully_collected_order_still_flips_to_paid(self):
        """The fix must not OVER-correct: an order genuinely covered after the void must
        still auto-settle. UNPAID order with a WALLET row 60 (== wallet_amount_paid 60)
        plus a CASH row 30 = 90 collected; void a 10 line → new_total 90 → PAID.
        _order_collected reconciles to 60 (wallet once) + 30 (cash) = 90, never 150."""
        to_void = _item(item_id=901, subtotal=Decimal("10.00"))
        initial = _order(items=[to_void], payment_status=Order.PaymentStatus.UNPAID,
                         wallet_amount_paid=Decimal("60.00"), customer_id=7)
        rows = [_wallet_payment("60.00"), _wallet_payment("30.00", method="cash")]
        locked = _order(
            wallet_amount_paid=Decimal("60.00"), customer_id=7,
            payment_status=Order.PaymentStatus.UNPAID,
            items=[_item(item_id=901, subtotal=Decimal("10.00"), is_voided=True),
                   _item(item_id=902, dish_slug="fries", subtotal=Decimal("90.00"))],
            payment_rows=rows,
        )
        resp = self._run(initial, locked, payment_rows=rows)
        self.assertIn(resp.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))
        self.assertEqual(locked.total, Decimal("90.00"))
        locked.mark_paid.assert_called_once_with(save=False)


class CompCaseBSettleTests(_VoidCompSettleHarness):
    view = staticmethod(StaffCompOrderItemView.as_view())
    is_comp = True

    def test_partial_wallet_payment_not_double_counted_stays_unpaid(self):
        """Identical HIGH regression for the comp path (shared bug, shared fix)."""
        to_comp = _item(item_id=901, subtotal=Decimal("10.00"))
        initial = _order(items=[to_comp], payment_status=Order.PaymentStatus.UNPAID,
                         wallet_amount_paid=Decimal("60.00"), customer_id=7)
        locked = _order(
            wallet_amount_paid=Decimal("60.00"), customer_id=7,
            payment_status=Order.PaymentStatus.UNPAID,
            items=[_item(item_id=901, subtotal=Decimal("10.00"), is_comped=True),
                   _item(item_id=902, dish_slug="fries", subtotal=Decimal("90.00"))],
            payment_rows=[_wallet_payment("60.00")],
        )
        resp = self._run(initial, locked, payment_rows=[_wallet_payment("60.00")])
        self.assertIn(resp.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))
        self.assertEqual(locked.total, Decimal("90.00"))
        locked.mark_paid.assert_not_called()
        self.assertNotEqual(locked.payment_status, Order.PaymentStatus.PAID)

    def test_fully_collected_order_still_flips_to_paid(self):
        to_comp = _item(item_id=901, subtotal=Decimal("10.00"))
        initial = _order(items=[to_comp], payment_status=Order.PaymentStatus.UNPAID,
                         wallet_amount_paid=Decimal("60.00"), customer_id=7)
        rows = [_wallet_payment("60.00"), _wallet_payment("30.00", method="cash")]
        locked = _order(
            wallet_amount_paid=Decimal("60.00"), customer_id=7,
            payment_status=Order.PaymentStatus.UNPAID,
            items=[_item(item_id=901, subtotal=Decimal("10.00"), is_comped=True),
                   _item(item_id=902, dish_slug="fries", subtotal=Decimal("90.00"))],
            payment_rows=rows,
        )
        resp = self._run(initial, locked, payment_rows=rows)
        self.assertIn(resp.status_code, (status.HTTP_200_OK, status.HTTP_201_CREATED))
        self.assertEqual(locked.total, Decimal("90.00"))
        locked.mark_paid.assert_called_once_with(save=False)


# ── BUG 2: referral reward compare-and-set ─────────────────────────────────────

class AwardReferralRewardTests(SimpleTestCase):
    def _profile(self, enabled=True, pts=100):
        return SimpleNamespace(referral_enabled=enabled, referral_reward_points=pts)

    def _customer(self, pk=1, referred_by_id=2, reward_given=False):
        return SimpleNamespace(pk=pk, referred_by_id=referred_by_id,
                               referral_reward_given=reward_given)

    def test_referrer_credited_only_when_cas_claims(self):
        """The winning first order: the referee CAS UPDATE returns 1 (claimed), so the
        referrer is ALSO credited. The referee filter must carry the
        referral_reward_given=False guard, and the referrer filter targets referred_by_id."""
        with patch("accounts.models.Customer") as CustM:
            filt = CustM.objects.filter
            filt.return_value.update.side_effect = [1, 1]  # referee claims, referrer credited
            _award_referral_reward(self._profile(), self._customer(pk=1, referred_by_id=2))

            self.assertEqual(filt.call_count, 2)  # referee CAS + referrer credit
            referee_kwargs = filt.call_args_list[0].kwargs
            self.assertEqual(referee_kwargs.get("pk"), 1)
            self.assertEqual(referee_kwargs.get("referral_reward_given"), False)
            referrer_kwargs = filt.call_args_list[1].kwargs
            self.assertEqual(referrer_kwargs.get("pk"), 2)

    def test_referrer_not_credited_when_cas_loses(self):
        """A concurrent/second first order (or a replay): the referee CAS UPDATE matches
        0 rows because a peer already flipped referral_reward_given True. The referrer
        must therefore NOT be credited — no second call to filter()."""
        with patch("accounts.models.Customer") as CustM:
            filt = CustM.objects.filter
            filt.return_value.update.side_effect = [0]  # CAS lost — already claimed
            _award_referral_reward(self._profile(), self._customer(pk=1, referred_by_id=2))

            self.assertEqual(filt.call_count, 1)  # ONLY the CAS; referrer credit skipped

    def test_disabled_referral_grants_nothing(self):
        with patch("accounts.models.Customer") as CustM:
            _award_referral_reward(self._profile(enabled=False), self._customer())
            CustM.objects.filter.assert_not_called()

    def test_no_referrer_grants_nothing(self):
        with patch("accounts.models.Customer") as CustM:
            _award_referral_reward(self._profile(),
                                   self._customer(referred_by_id=None))
            CustM.objects.filter.assert_not_called()

    def test_already_rewarded_snapshot_grants_nothing(self):
        with patch("accounts.models.Customer") as CustM:
            _award_referral_reward(self._profile(),
                                   self._customer(reward_given=True))
            CustM.objects.filter.assert_not_called()

    def test_order_records_granted_points_when_claim_wins(self):
        """R7-27: when the CAS claim wins and an order is passed, the granted
        amount is recorded on the order for the cancel reversal."""
        from types import SimpleNamespace as _NS
        with patch("accounts.models.Customer") as CustM, \
                patch("menu.views.Order") as MockOrder:
            filt = CustM.objects.filter
            filt.return_value.update.side_effect = [1, 1]
            _award_referral_reward(self._profile(), self._customer(pk=1, referred_by_id=2),
                                   order=_NS(pk=5))
            MockOrder.objects.filter.assert_called_once_with(pk=5)
            MockOrder.objects.filter.return_value.update.assert_called_once_with(
                referral_reward_points_granted=100
            )

    def test_no_order_record_when_cas_loses(self):
        from types import SimpleNamespace as _NS
        with patch("accounts.models.Customer") as CustM, \
                patch("menu.views.Order") as MockOrder:
            CustM.objects.filter.return_value.update.side_effect = [0]
            _award_referral_reward(self._profile(), self._customer(pk=1, referred_by_id=2),
                                   order=_NS(pk=5))
            MockOrder.objects.filter.assert_not_called()

    def test_no_order_record_when_order_is_none(self):
        """Back-compat: callers without an order never touch Order."""
        with patch("accounts.models.Customer") as CustM, \
                patch("menu.views.Order") as MockOrder:
            CustM.objects.filter.return_value.update.side_effect = [1, 1]
            _award_referral_reward(self._profile(), self._customer(pk=1, referred_by_id=2))
            MockOrder.objects.filter.assert_not_called()


# ── R7-27: _maybe_award_referral_on_paid ──────────────────────────────────────

class MaybeAwardReferralOnPaidTests(SimpleTestCase):
    def _profile(self, enabled=True, pts=100):
        return SimpleNamespace(referral_enabled=enabled, referral_reward_points=pts)

    def _order(self, payment_status="paid", customer_id=7):
        return SimpleNamespace(pk=9, customer_id=customer_id,
                               payment_status=payment_status)

    def _linked(self, pk=7, referred_by_id=2):
        return SimpleNamespace(pk=pk, referred_by_id=referred_by_id,
                               referral_reward_given=False)

    def test_unpaid_order_grants_nothing(self):
        """Pack sketch: a referred customer places an unpaid COD order →
        no referral points yet."""
        with patch("menu.views._award_referral_reward") as mock_award, \
                patch("accounts.models.Customer") as CustM:
            _maybe_award_referral_on_paid(
                self._order(payment_status="unpaid"), profile=self._profile()
            )
            mock_award.assert_not_called()
            CustM.objects.filter.assert_not_called()

    def test_paid_order_awards(self):
        """Pack sketch: the order completes + pays → +100 to both (via the award)."""
        order = self._order()
        with patch("menu.views._award_referral_reward") as mock_award, \
                patch("accounts.models.Customer") as CustM:
            CustM.objects.filter.return_value.first.return_value = self._linked()
            _maybe_award_referral_on_paid(order, profile=self._profile())
            mock_award.assert_called_once()
            _args, _kwargs = mock_award.call_args
            self.assertEqual(_kwargs["order"], order)

    def test_disabled_profile_grants_nothing(self):
        with patch("menu.views._award_referral_reward") as mock_award, \
                patch("accounts.models.Customer") as CustM:
            _maybe_award_referral_on_paid(
                self._order(), profile=self._profile(enabled=False)
            )
            mock_award.assert_not_called()
            CustM.objects.filter.assert_not_called()

    def test_profile_resolved_from_schema_when_not_passed(self):
        order = self._order()
        profile = self._profile()
        with patch("menu.views._award_referral_reward") as mock_award, \
                patch("accounts.models.Customer") as CustM, \
                patch("tenancy.models.Tenant") as MockTenant:
            MockTenant.objects.filter.return_value.first.return_value = SimpleNamespace(profile=profile)
            CustM.objects.filter.return_value.first.return_value = self._linked()
            _maybe_award_referral_on_paid(order)
            mock_award.assert_called_once()

    def test_missing_customer_grants_nothing(self):
        with patch("menu.views._award_referral_reward") as mock_award, \
                patch("accounts.models.Customer") as CustM:
            CustM.objects.filter.return_value.first.return_value = None
            _maybe_award_referral_on_paid(self._order(), profile=self._profile())
            mock_award.assert_not_called()


# ── BUG 3: cancel-refund reads wallet_amount_paid from the LOCKED row ──────────

def _passthrough_cm():
    cm = Mock()
    cm.__enter__ = Mock(return_value=None)
    cm.__exit__ = Mock(return_value=False)
    return cm


@contextmanager
def _noop_cm(*args, **kwargs):
    yield


@patch("menu.views.Order")
@patch("django.db.transaction.atomic", lambda *a, **k: _passthrough_cm())
@patch("accounts.models.DeliveryJob")
@patch("accounts.delivery_service.cancel_delivery_job_for_order")
@patch("menu.views._broadcast_order_change")
@patch("menu.views._restock_cancelled_order")
@patch("menu.views._reverse_loyalty_for_cancelled_order")
@patch("menu.views._refund_wallet_for_cancelled_order")
class RefundReadsLockedWalletTests(SimpleTestCase):
    def _wire_lock(self, order_m, *, locked_status, locked_wallet):
        order_m.Status.CANCELLED = Order.Status.CANCELLED
        locked = MagicMock()
        locked.status = locked_status
        locked.wallet_amount_paid = locked_wallet
        (order_m.objects.select_for_update.return_value
            .filter.return_value.first.return_value) = locked
        return locked

    def _order(self, *, status, wallet):
        o = MagicMock()
        o.status = status
        o.order_number = "ORD-1"
        o.payment_status = "unpaid"
        o.wallet_amount_paid = wallet
        return o

    def test_refund_uses_post_lock_wallet_amount_not_stale_snapshot(
        self, refund_m, loyalty_m, restock_m, broadcast_m, cancel_job_m, dj_m, order_m
    ):
        """BUG 3 regression. The passed `order` was loaded BEFORE the lock with
        wallet_amount_paid=60; a concurrent void/comp decremented it to 30 in the window,
        so the freshly-locked row reads 30. The refund MUST use 30 — refunding the stale
        60 over-refunds by 30 (the idempotency key blocks a double refund, not a wrong
        amount)."""
        locked = self._wire_lock(order_m, locked_status="pending",
                                 locked_wallet=Decimal("30.00"))
        order = self._order(status="pending", wallet=Decimal("60.00"))  # stale, higher

        seen = {}

        def _capture(o, tenant_id=None):
            seen["wallet_amount_paid"] = o.wallet_amount_paid

        refund_m.side_effect = _capture

        result = refund_and_cancel_delivery_order(order, tenant_id=1)

        self.assertTrue(result)
        # The amount the refund saw is the POST-lock value, not the pre-lock 60.
        self.assertEqual(seen["wallet_amount_paid"], Decimal("30.00"))
        self.assertEqual(order.wallet_amount_paid, Decimal("30.00"))
        refund_m.assert_called_once_with(order, tenant_id=1)


# ── M4: _staff_order_payload `outstanding` folds in wallet/legacy settles ──────

class StaffOrderPayloadOutstandingTests(SimpleTestCase):
    """`outstanding` (the staff/owner "remaining to collect" the waiter settle sheet
    reads) must reflect ALL real payments, not just the OrderPayment ledger. The legacy
    one-shot settle endpoints write NO ledger row — they flip payment_status to PAID and
    bump wallet_amount_paid — so a ledger-only `total - ledger_paid` showed the full
    amount still owed on an already-settled order (M4). Mirrors _order_collected():
    reconcile the ledger with wallet_amount_paid, never double-counting a WALLET row."""

    def test_wallet_settled_paid_order_owes_nothing(self):
        """(a) Wallet-paid, payment_status=PAID, NO ledger row (legacy WalletSettleView).
        Pre-fix this showed the full 100 still owed; a PAID order owes 0."""
        order = _order(
            total=Decimal("100.00"),
            payment_status=Order.PaymentStatus.PAID,
            wallet_amount_paid=Decimal("100.00"),
            payment_rows=[],
        )
        payload = _staff_order_payload(order)
        self.assertEqual(payload["outstanding"], "0.00")
        # A legacy cash settle records neither a ledger row NOR wallet_amount_paid;
        # the PAID short-circuit still zeroes it out.
        cash_settled = _order(
            total=Decimal("100.00"),
            payment_status=Order.PaymentStatus.PAID,
            wallet_amount_paid=Decimal("0"),
            payment_rows=[],
        )
        self.assertEqual(_staff_order_payload(cash_settled)["outstanding"], "0.00")

    def test_unpaid_wallet_partial_without_ledger_credits_wallet(self):
        """(b) UNPAID, 40 wallet-paid of 100, NO ledger row → 60 remaining, not 100."""
        order = _order(
            total=Decimal("100.00"),
            payment_status=Order.PaymentStatus.UNPAID,
            wallet_amount_paid=Decimal("40.00"),
            payment_rows=[],
        )
        payload = _staff_order_payload(order)
        self.assertEqual(payload["outstanding"], "60.00")
        # `amount_paid` stays ledger-only (unchanged by this fix) — nothing in the ledger.
        self.assertEqual(payload["amount_paid"], "0.00")

    def test_wallet_payment_in_both_ledger_and_counter_not_double_credited(self):
        """(c) The split-bill path writes BOTH a WALLET OrderPayment row AND
        wallet_amount_paid. UNPAID, 40 wallet of 100 present in BOTH signals must credit
        40 once (→ 60 remaining), never 80 (→ a wrong 20)."""
        order = _order(
            total=Decimal("100.00"),
            payment_status=Order.PaymentStatus.UNPAID,
            wallet_amount_paid=Decimal("40.00"),
            payment_rows=[_wallet_payment("40.00")],
        )
        payload = _staff_order_payload(order)
        self.assertEqual(payload["outstanding"], "60.00")
        # The ledger figure itself is the 40 WALLET row.
        self.assertEqual(payload["amount_paid"], "40.00")

    def test_unpaid_cash_partial_ledger_preserved(self):
        """The R4 split-bill PARTIAL display must be untouched: UNPAID, one 30 CASH
        ledger row, no wallet → 70 remaining, exactly as before the fix."""
        order = _order(
            total=Decimal("100.00"),
            payment_status=Order.PaymentStatus.UNPAID,
            wallet_amount_paid=Decimal("0"),
            payment_rows=[_wallet_payment("30.00", method="cash")],
        )
        payload = _staff_order_payload(order)
        self.assertEqual(payload["outstanding"], "70.00")
        self.assertEqual(payload["amount_paid"], "30.00")

    def test_unpaid_mixed_cash_and_wallet_reconciled(self):
        """UNPAID, 30 CASH ledger + 40 wallet present in BOTH signals of 100 → 30
        remaining. Ledger=70, wallet-in-ledger=40, so no extra wallet credit is added."""
        order = _order(
            total=Decimal("100.00"),
            payment_status=Order.PaymentStatus.UNPAID,
            wallet_amount_paid=Decimal("40.00"),
            payment_rows=[_wallet_payment("30.00", method="cash"), _wallet_payment("40.00")],
        )
        payload = _staff_order_payload(order)
        self.assertEqual(payload["outstanding"], "30.00")
        self.assertEqual(payload["amount_paid"], "70.00")
