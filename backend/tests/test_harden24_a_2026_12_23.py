"""Kepoli harden24 Track A: money/journal + ordering/dispatch/COD.

Fresh gaps (base uiux23 50296168, wallet OFF incl. legacy):

1. P1 checkout stock oversell: deplete_stock validated/decremented
   each direct line separately against the ORIGINAL stock_qty and
   wrote max(0, original - line) per line, so two lines of 3 against
   stock 5 both passed and stock ended at 2; a dish ordered directly
   AND as a combo component likewise double-counted the same units.
   Staff table-append carried the same inline copy.
2. P1 dispatch race: offer_to_next_driver locked live-offer rows
   before picking, but when NO live offer exists the lock set is
   empty -- two concurrent offerers for different jobs both read an
   empty reservation and offer the same driver two exclusive jobs.
3. P1 wallet idempotency identity: replay asserted customer/tenant
   only, never the movement type (or transfer recipient), so a key
   first used for a REFUND replayed as a TOPUP returned success
   with no money moved -- even while real money is OFF, because the
   replay check runs before the licence gate.
4. P2 WhatsApp handoff combo stock: harden23 A refused stock-0 /
   qty>stock / unmakeable combos, but not qty beyond a component's
   finite stock (combo qty x component qty, aggregated with direct
   lines of the same dish) -- a priced quote checkout would refuse.
"""
import itertools
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from rest_framework.test import APIRequestFactory

_phone_seq = itertools.count(700000010)
_suffix_seq = itertools.count(1)


def _uphone():
    return "+212" + str(next(_phone_seq))


# ---------------------------------------------------------------- stock

class Harden24DepleteStockTests(SimpleTestCase):
    @patch("menu.models.Dish")
    def test_duplicate_lines_aggregate_against_stock(self, mock_dish):
        from menu.order_service import deplete_stock
        locked = {1: SimpleNamespace(pk=1, stock_qty=5)}
        result = deplete_stock(locked, [(1, 3), (1, 3)], {1: "burger"}, {}, {})
        self.assertEqual(result, "burger")
        mock_dish.objects.filter.assert_not_called()

    @patch("menu.models.Dish")
    def test_direct_plus_component_aggregate_against_stock(self, mock_dish):
        from menu.order_service import deplete_stock
        locked = {1: SimpleNamespace(pk=1, stock_qty=5)}
        result = deplete_stock(
            locked, [(1, 3)], {1: "fries"}, {1: 3}, {1: "Fries"})
        self.assertIsNotNone(result)
        mock_dish.objects.filter.assert_not_called()

    @patch("menu.models.Dish")
    def test_aggregate_within_stock_decrements_once(self, mock_dish):
        from menu.order_service import deplete_stock
        locked = {1: SimpleNamespace(pk=1, stock_qty=5)}
        result = deplete_stock(
            locked, [(1, 2), (1, 1)], {1: "fries"}, {1: 2}, {1: "Fries"})
        self.assertIsNone(result)
        mock_dish.objects.filter.assert_called_once_with(pk=1)
        mock_dish.objects.filter.return_value.update.assert_called_once_with(
            stock_qty=0, is_available=False, stock_auto_zeroed=True)


# ------------------------------------------------------------- dispatch

def _noop_atomic():
    from contextlib import nullcontext
    return nullcontext()


class Harden24DispatchRaceTests(SimpleTestCase):
    @patch("accounts.dispatch._do_push")
    @patch("accounts.dispatch.pick_nearest_driver")
    @patch("django.db.transaction.atomic", return_value=_noop_atomic())
    @patch("accounts.models.DeliveryJob")
    def test_offer_serializes_on_advisory_lock_before_pick(
            self, mock_dj, _atomic, mock_pick, mock_push):
        # The live-offer row lock set is empty when no offer is live,
        # so offerers must serialize on a lock that always exists.
        import accounts.dispatch as dispatch
        self.assertTrue(hasattr(dispatch, "_lock_dispatch_offer"))
        mock_dj.Status.SEARCHING = "searching"
        job = SimpleNamespace(
            id=1, status="searching", tenant_id=1, order_number="ORD-1",
            is_open_pool=False, offered_to_id=None, offer_expires_at=None,
            declined_by=[], offer_round=0,
            save=lambda update_fields=None: None)
        mock_dj.objects.select_for_update.return_value.filter \
            .return_value.first.return_value = job
        order = []
        with patch.object(dispatch, "_lock_dispatch_offer",
                          side_effect=lambda: order.append("lock")), \
                patch.object(dispatch, "_order_is_scheduled",
                             return_value=False), \
                patch.object(dispatch, "_order_status",
                             return_value="confirmed"), \
                patch.object(dispatch, "_order_is_terminal",
                             return_value=False):
            mock_pick.side_effect = (
                lambda j, exclude: order.append("pick")
                or SimpleNamespace(id=7))
            out = dispatch.offer_to_next_driver(1)
        self.assertEqual(out.id, 7)
        self.assertEqual(order, ["lock", "pick"])

    def test_advisory_lock_helper_uses_pg_xact_lock(self):
        import inspect

        import accounts.dispatch as dispatch
        src = inspect.getsource(dispatch._lock_dispatch_offer)
        self.assertIn("pg_advisory_xact_lock", src)


# --------------------------------------------------------------- wallet

class Harden24WalletReplayIdentityTests(TransactionTestCase):
    def setUp(self):
        from accounts.models import Customer
        self.customer = Customer.objects.create(
            name="Replay Test", wallet_balance=Decimal("0"),
            phone=_uphone(), phone_verified=True)
        self.other = Customer.objects.create(
            name="Replay Other", wallet_balance=Decimal("0"),
            phone=_uphone(), phone_verified=True)

    def _balance(self, cust=None):
        from accounts.models import Customer
        return Customer.objects.get(
            pk=(cust or self.customer).pk).wallet_balance

    def test_credit_key_reused_for_other_type_refused(self):
        from accounts.models import WalletTransaction
        from accounts.wallet_service import WalletError, credit_wallet
        credit_wallet(self.customer.id, "20",
                      tx_type=WalletTransaction.Type.REFUND,
                      idempotency_key="h24a-credit-type")
        with self.assertRaises(WalletError):
            credit_wallet(self.customer.id, "20",
                          tx_type=WalletTransaction.Type.TOPUP,
                          idempotency_key="h24a-credit-type")
        self.assertEqual(self._balance(), Decimal("20.00"))

    @override_settings(WALLET_REAL_MONEY_ENABLED=False)
    def test_credit_type_collision_not_success_while_off(self):
        # Replay runs before the licence gate: a mismatched-type
        # replay must refuse, never report a top-up that never moved.
        from accounts.models import WalletTransaction
        from accounts.wallet_service import WalletError, credit_wallet
        tx = credit_wallet(self.customer.id, "20",
                           tx_type=WalletTransaction.Type.REFUND,
                           idempotency_key="h24a-credit-off")
        # Legit refund replay still returns the original (money exit).
        again = credit_wallet(self.customer.id, "20",
                              tx_type=WalletTransaction.Type.REFUND,
                              idempotency_key="h24a-credit-off")
        self.assertEqual(again.id, tx.id)
        with self.assertRaises(WalletError):
            credit_wallet(self.customer.id, "20",
                          tx_type=WalletTransaction.Type.TOPUP,
                          idempotency_key="h24a-credit-off")

    def test_debit_key_reused_for_other_type_refused(self):
        from accounts.models import WalletTransaction
        from accounts.wallet_service import (
            WalletError, credit_wallet, debit_wallet)
        credit_wallet(self.customer.id, "50")
        debit_wallet(self.customer.id, "10",
                     tx_type="adjustment",
                     idempotency_key="h24a-debit-type")
        with self.assertRaises(WalletError):
            debit_wallet(self.customer.id, "10",
                         tx_type=WalletTransaction.Type.PAYMENT,
                         idempotency_key="h24a-debit-type")
        self.assertEqual(self._balance(), Decimal("40.00"))

    def test_p2p_key_reused_for_other_recipient_refused(self):
        from accounts.wallet_service import (
            WalletError, credit_wallet, transfer_between_customers)
        third = self.other
        from accounts.models import Customer
        fourth = Customer.objects.create(
            name="Replay Fourth", wallet_balance=Decimal("0"),
            phone=_uphone(), phone_verified=True)
        credit_wallet(self.customer.id, "50")
        transfer_between_customers(
            self.customer.id, third.id, "10",
            idempotency_key="h24a-p2p-recipient")
        with self.assertRaises(WalletError):
            transfer_between_customers(
                self.customer.id, fourth.id, "10",
                idempotency_key="h24a-p2p-recipient")
        self.assertEqual(self._balance(fourth), Decimal("0.00"))


class Harden24FloatReplayIdentityTests(TransactionTestCase):
    def setUp(self):
        from accounts.models import Customer
        from tenancy.models import Plan, Tenant
        _p = patch.object(Tenant, "create_schema", lambda self, **kw: None)
        _p.start()
        self.addCleanup(_p.stop)
        suffix = next(_suffix_seq)
        self.customer = Customer.objects.create(
            name="Float Replay", wallet_balance=Decimal("0"),
            phone=_uphone(), phone_verified=True)
        self.other = Customer.objects.create(
            name="Float Replay Other", wallet_balance=Decimal("0"),
            phone=_uphone(), phone_verified=True)
        self.plan = Plan.objects.create(
            name="Test Plan", code=f"h24a-float-plan-{suffix}")
        self.tenant = Tenant(
            schema_name=f"h24a_float_{suffix}", name="Float Resto",
            slug=f"h24a-float-resto-{suffix}", plan=self.plan,
            float_balance=Decimal("0"))
        self.tenant.auto_create_schema = False
        self.tenant.save()

    def test_fund_key_reused_as_transfer_refused(self):
        from accounts.wallet_service import (
            WalletError, credit_tenant_float, transfer_to_customer)
        credit_tenant_float(self.tenant.id, "100",
                            idempotency_key="h24a-fund-key")
        with self.assertRaises(WalletError):
            transfer_to_customer(self.tenant.id, self.customer.id, "10",
                                 idempotency_key="h24a-fund-key")

    def test_transfer_key_reused_for_other_customer_refused(self):
        from accounts.models import Customer
        from accounts.wallet_service import (
            WalletError, credit_tenant_float, transfer_to_customer)
        credit_tenant_float(self.tenant.id, "100")
        transfer_to_customer(self.tenant.id, self.customer.id, "10",
                             idempotency_key="h24a-xfer-key")
        with self.assertRaises(WalletError):
            transfer_to_customer(self.tenant.id, self.other.id, "10",
                                 idempotency_key="h24a-xfer-key")
        self.assertEqual(
            Customer.objects.get(pk=self.other.pk).wallet_balance,
            Decimal("0.00"))


# -------------------------------------------------------------- handoff

def _dish(slug="burger", **over):
    base = dict(
        slug=slug, name=slug.title(), price=Decimal("10.00"),
        currency="MAD", category_id=10, is_available=True,
        stock_qty=None, availability_schedule=None,
        option_groups=SimpleNamespace(all=lambda: []),
        combo_components=SimpleNamespace(all=lambda: []),
    )
    base.update(over)
    return SimpleNamespace(**base)


def _combo_dish(comp_stock, comp_qty=1):
    comp = SimpleNamespace(
        qty=comp_qty, component_id=99,
        component=_dish(slug="fries", stock_qty=comp_stock))
    return _dish(slug="combo",
                 combo_components=SimpleNamespace(all=lambda: [comp]))


class Harden24HandoffComboStockTests(SimpleTestCase):
    def setUp(self):
        from menu.views import OrderHandoffView

        class _Dummy(OrderHandoffView):
            test_profile = None
            test_dishes = {}

            def _profile_for_tenant(self, tenant):
                return self.__class__.test_profile

            def _fetch_dishes(self, slugs, can_preview):
                return {s: self.__class__.test_dishes[s] for s in slugs
                        if s in self.__class__.test_dishes}

            def _fetch_options(self, option_ids, can_preview):
                return {}

            def _can_preview_unpublished(self, tenant):
                return False

        self._Dummy = _Dummy
        cache.clear()
        self.factory = APIRequestFactory()
        self.tenant = SimpleNamespace(
            id=1, name="Demo",
            plan=SimpleNamespace(can_whatsapp_order=True))
        _Dummy.test_profile = SimpleNamespace(
            is_menu_temporarily_disabled=False, menu_disabled_note="",
            is_menu_published=True, is_open=True, menu_only_mode=True,
            whatsapp="+212600000000", phone="",
            timezone="Africa/Casablanca", language="fr",
            delivery_enabled=False)
        hh = patch("menu.pricing.HappyHour")
        mock = hh.start()
        self.addCleanup(hh.stop)
        mock.objects.filter.return_value.prefetch_related.return_value = []

    def _post(self, items):
        req = self.factory.post(
            "/api/order-handoff/",
            {"fulfillment_type": "pickup", "customer_name": "Amine",
             "customer_phone": "+212600000000", "items": items},
            format="json")
        req.tenant = self.tenant
        return self._Dummy.as_view()(req)

    def test_combo_qty_beyond_component_stock_refused(self):
        self._Dummy.test_dishes = {"combo": _combo_dish(comp_stock=2)}
        r = self._post([{"slug": "combo", "qty": 3}])
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data["code"], "items_unavailable")
        self.assertIn("combo", r.data["unavailable_slugs"])

    def test_combo_component_qty_multiplier_counts(self):
        self._Dummy.test_dishes = {
            "combo": _combo_dish(comp_stock=5, comp_qty=2)}
        r = self._post([{"slug": "combo", "qty": 3}])  # needs 6 fries
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data["code"], "items_unavailable")

    def test_direct_plus_combo_component_aggregate_refused(self):
        self._Dummy.test_dishes = {
            "combo": _combo_dish(comp_stock=5),
            "fries": _dish(slug="fries", stock_qty=5),
        }
        r = self._post([{"slug": "combo", "qty": 3},
                        {"slug": "fries", "qty": 3}])  # needs 6 fries
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data["code"], "items_unavailable")

    def test_combo_within_component_stock_still_hands_off(self):
        self._Dummy.test_dishes = {"combo": _combo_dish(comp_stock=2)}
        r = self._post([{"slug": "combo", "qty": 2}])
        self.assertEqual(r.status_code, 200)
