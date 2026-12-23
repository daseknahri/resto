"""Kepoli heavy24 Track B: payload-bound money idempotency.

A replay is only a replay when the payload is the same. Before this
round the wallet service warned (never refused) on an amount mismatch,
so a key first used for 20.00 replayed as 99.00 returned success with
no money moved for the 99.00 -- top-up, refund, P2P, float, cash
top-up, commission settle/reverse and platform payout all shared the
hole. Loyalty grant had no idempotency key at all (lost-response retry
double-granted), redeem replay ignored a changed points payload,
cash-out create had no key and a confirm double-tap counted as a
brute-force failure, and bonus/voucher-batch replays ignored changed
amount/targets/count. Wallet OFF in prod; tests enable it via conftest.
"""
import itertools
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

_phone_seq = itertools.count(600024010)
_suffix_seq = itertools.count(1)


def _uphone():
    return "+212" + str(next(_phone_seq))


def _customer(balance="0.00", points=0, **kw):
    from accounts.models import Customer

    return Customer.objects.create(
        name="Heavy24B", phone=_uphone(), phone_verified=True,
        wallet_balance=Decimal(balance), loyalty_points=points, **kw)


def _tenant(float_balance="0.00", schema=None):
    from tenancy.models import Plan, Tenant

    suffix = next(_suffix_seq)
    plan = Plan.objects.create(
        name="Heavy24B plan", code=f"heavy24b-plan-{suffix}")
    tenant = Tenant(
        schema_name=schema or f"heavy24b_{suffix}",
        name="Heavy24B Resto", slug=f"heavy24b-{suffix}", plan=plan,
        float_balance=Decimal(float_balance))
    tenant.auto_create_schema = False
    tenant.save()
    return tenant


class WalletPayloadBoundTests(TransactionTestCase):
    def test_credit_topup_and_refund_amount_mismatch_refused(self):
        from accounts.models import WalletTransaction
        from accounts.wallet_service import WalletError, credit_wallet

        cust = _customer()
        tx = credit_wallet(cust.id, "20.00", idempotency_key="h24b-topup-1")
        replay = credit_wallet(cust.id, "20.00", idempotency_key="h24b-topup-1")
        self.assertEqual(replay.id, tx.id)
        with self.assertRaises(WalletError):
            credit_wallet(cust.id, "99.00", idempotency_key="h24b-topup-1")
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("20.00"))

        refund = credit_wallet(
            cust.id, "5.00", tx_type=WalletTransaction.Type.REFUND,
            idempotency_key="h24b-refund-1", reference="ORD-24")
        self.assertEqual(
            credit_wallet(
                cust.id, "5.00", tx_type=WalletTransaction.Type.REFUND,
                idempotency_key="h24b-refund-1", reference="ORD-24").id,
            refund.id)
        with self.assertRaises(WalletError):
            credit_wallet(
                cust.id, "6.00", tx_type=WalletTransaction.Type.REFUND,
                idempotency_key="h24b-refund-1", reference="ORD-24")
        with self.assertRaises(WalletError):
            credit_wallet(
                cust.id, "5.00", tx_type=WalletTransaction.Type.REFUND,
                idempotency_key="h24b-refund-1", reference="ORD-OTHER")

    def test_debit_partial_replay_binds_requested_amount(self):
        from accounts.wallet_service import WalletError, debit_wallet

        cust = _customer("5.00")
        tx = debit_wallet(
            cust.id, "10.00", allow_partial=True,
            idempotency_key="h24b-partial-1")
        self.assertEqual(tx.amount, Decimal("5.00"))
        # Exact retry of the partial debit replays the stored charge.
        self.assertEqual(
            debit_wallet(
                cust.id, "10.00", allow_partial=True,
                idempotency_key="h24b-partial-1").id, tx.id)
        # A different requested amount under the same key is not a retry,
        # even though the stored charge is smaller than both requests.
        with self.assertRaises(WalletError):
            debit_wallet(
                cust.id, "12.00", allow_partial=True,
                idempotency_key="h24b-partial-1")
        with self.assertRaises(WalletError):
            debit_wallet(
                cust.id, "3.00", allow_partial=True,
                idempotency_key="h24b-partial-1")

    def test_float_and_transfer_amount_mismatch_refused(self):
        from accounts.wallet_service import (
            WalletError, credit_tenant_float, transfer_to_customer)

        with patch("tenancy.models.Tenant.create_schema",
                   lambda self, **kw: None):
            tenant = _tenant()
            cust = _customer()
            credit_tenant_float(
                tenant.id, "100.00", idempotency_key="h24b-fund-1",
                reference="RCPT-1")
            with self.assertRaises(WalletError):
                credit_tenant_float(
                    tenant.id, "101.00", idempotency_key="h24b-fund-1",
                    reference="RCPT-1")
            with self.assertRaises(WalletError):
                credit_tenant_float(
                    tenant.id, "100.00", idempotency_key="h24b-fund-1",
                    reference="RCPT-2")
            transfer_to_customer(
                tenant.id, cust.id, "20.00", idempotency_key="h24b-xfer-1")
            with self.assertRaises(WalletError):
                transfer_to_customer(
                    tenant.id, cust.id, "21.00",
                    idempotency_key="h24b-xfer-1")
            cust.refresh_from_db()
            self.assertEqual(cust.wallet_balance, Decimal("20.00"))

    def test_p2p_amount_and_recipient_mismatch_refused(self):
        from accounts.wallet_service import (
            WalletError, transfer_between_customers)

        sender = _customer("100.00")
        recipient = _customer()
        other = _customer()
        transfer_between_customers(
            sender.id, recipient.id, "20.00", idempotency_key="h24b-p2p-1")
        with self.assertRaises(WalletError):
            transfer_between_customers(
                sender.id, recipient.id, "25.00",
                idempotency_key="h24b-p2p-1")
        with self.assertRaises(WalletError):
            transfer_between_customers(
                sender.id, other.id, "20.00", idempotency_key="h24b-p2p-1")
        sender.refresh_from_db()
        self.assertEqual(sender.wallet_balance, Decimal("80.00"))


class SettlementPayloadBoundTests(TransactionTestCase):
    def _setup_partner(self, wallet="0.00", captured="100.00",
                       platform="100.00"):
        from accounts.models import (
            PlatformBalance, PlatformBalanceTransaction)

        with patch("tenancy.models.Tenant.create_schema",
                   lambda self, **kw: None):
            tenant = _tenant()
        cust = _customer(wallet)
        PlatformBalance.objects.update_or_create(
            pk=1, defaults={"balance": Decimal(platform), "currency": "MAD"})
        PlatformBalanceTransaction.objects.create(
            tenant_id=tenant.id, type=PlatformBalanceTransaction.Type.CAPTURE,
            amount=Decimal(captured), balance_after=Decimal(platform),
            order_number="H24B-1", idempotency_key=f"h24b-cap-{tenant.id}")
        return tenant, cust

    def test_cash_topup_replay_payload_mismatch_refused(self):
        from accounts.wallet_service import WalletError, record_cash_topup

        tenant, cust = self._setup_partner()
        received = timezone.now()
        result = record_cash_topup(
            admin_user_id=1, tenant_id=tenant.id, customer_id=cust.id,
            amount=Decimal("50.00"), receipt_reference="H24B-R1",
            received_at=received, idempotency_key="h24b-cash-1")
        self.assertFalse(result["duplicate"])
        replay = record_cash_topup(
            admin_user_id=1, tenant_id=tenant.id, customer_id=cust.id,
            amount=Decimal("50.00"), receipt_reference="H24B-R1",
            received_at=received, idempotency_key="h24b-cash-1")
        self.assertTrue(replay["duplicate"])
        for kwargs in (
                {"amount": Decimal("51.00")},
                {"receipt_reference": "H24B-R2"},
                {"received_at": received + timedelta(hours=1)},
                {"settle_up_to": Decimal("10.00")}):
            payload = dict(
                admin_user_id=1, tenant_id=tenant.id, customer_id=cust.id,
                amount=Decimal("50.00"), receipt_reference="H24B-R1",
                received_at=received, idempotency_key="h24b-cash-1")
            payload.update(kwargs)
            with self.assertRaises(WalletError, msg=str(kwargs)):
                record_cash_topup(**payload)
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("50.00"))

    def test_settle_and_reverse_replay_payload_mismatch_refused(self):
        from accounts.wallet_service import (
            WalletError, reverse_partner_settlement,
            settle_partner_commission)

        tenant, cust = self._setup_partner(wallet="80.00")
        platform_tx, _wallet_tx, dup = settle_partner_commission(
            1, tenant.id, customer_id=cust.id, amount=Decimal("30.00"),
            idempotency_key="h24b-settle-1", reference="STL-1")
        self.assertFalse(dup)
        _tx, _w, dup = settle_partner_commission(
            1, tenant.id, customer_id=cust.id, amount=Decimal("30.00"),
            idempotency_key="h24b-settle-1", reference="STL-1")
        self.assertTrue(dup)
        # Clamped or not, a different requested amount / settle-all /
        # reference under the same key is a different payload.
        for kwargs in ({"amount": Decimal("31.00")}, {"amount": None},
                       {"reference": "STL-2"}):
            payload = dict(
                customer_id=cust.id, amount=Decimal("30.00"),
                idempotency_key="h24b-settle-1", reference="STL-1")
            payload.update(kwargs)
            with self.assertRaises(WalletError, msg=str(kwargs)):
                settle_partner_commission(1, tenant.id, **payload)

        _rtx, _rw, rdup = reverse_partner_settlement(
            1, tenant.id, customer_id=cust.id, amount=Decimal("10.00"),
            idempotency_key="h24b-rev-1", reference="REV-1")
        self.assertFalse(rdup)
        with self.assertRaises(WalletError):
            reverse_partner_settlement(
                1, tenant.id, customer_id=cust.id, amount=Decimal("11.00"),
                idempotency_key="h24b-rev-1", reference="REV-1")
        with self.assertRaises(WalletError):
            reverse_partner_settlement(
                1, tenant.id, customer_id=cust.id, amount=Decimal("10.00"),
                idempotency_key="h24b-rev-1", reference="REV-2")
        cust.refresh_from_db()
        # 80 - 30 settled + 10 reversed; mismatches moved nothing.
        self.assertEqual(cust.wallet_balance, Decimal("60.00"))
        self.assertIsNotNone(platform_tx)

    def test_platform_payout_replay_payload_mismatch_refused(self):
        from accounts.wallet_service import WalletError, payout_to_customer

        _tenant_row, cust = self._setup_partner()
        payout_to_customer(
            1, cust.id, "15.00", idempotency_key="h24b-payout-1",
            reference="PAY-1")
        with self.assertRaises(WalletError):
            payout_to_customer(
                1, cust.id, "16.00", idempotency_key="h24b-payout-1",
                reference="PAY-1")
        with self.assertRaises(WalletError):
            payout_to_customer(
                1, cust.id, "15.00", idempotency_key="h24b-payout-1",
                reference="PAY-2")


class CashoutIdempotencyTests(TransactionTestCase):
    def _driver(self, balance="500.00"):
        return _customer(balance, is_driver=True, driver_approved=True)

    def test_create_cashout_key_replays_same_and_refuses_different(self):
        from accounts.driver_service import CashoutError, create_cashout_request
        from accounts.models import DriverCashoutRequest

        driver = self._driver()
        req = create_cashout_request(
            driver.id, Decimal("100.00"), idempotency_key="h24b-co-1")
        replay = create_cashout_request(
            driver.id, Decimal("100.00"), idempotency_key="h24b-co-1")
        self.assertEqual(replay.id, req.id)
        self.assertEqual(replay.code, req.code)
        with self.assertRaises(CashoutError):
            create_cashout_request(
                driver.id, Decimal("150.00"), idempotency_key="h24b-co-1")
        other = self._driver()
        with self.assertRaises(CashoutError):
            create_cashout_request(
                other.id, Decimal("100.00"), idempotency_key="h24b-co-1")
        self.assertEqual(
            DriverCashoutRequest.objects.filter(driver_id=driver.id).count(), 1)

    def test_confirm_cashout_double_tap_replays_paid_same_tenant(self):
        from accounts.driver_service import CashoutError, confirm_cashout
        from accounts.models import DriverCashoutRequest

        with patch("tenancy.models.Tenant.create_schema",
                   lambda self, **kw: None):
            tenant = _tenant()
            other_tenant = _tenant()
        driver = self._driver()
        req = DriverCashoutRequest.objects.create(
            driver_id=driver.id, amount=Decimal("100.00"), code="240101",
            status="pending", expires_at=timezone.now() + timedelta(minutes=10))
        with patch("tenancy.models.Tenant.create_schema",
                   lambda self, **kw: None):
            paid = confirm_cashout(
                "240101", tenant_id=tenant.id, actor_user_id=7)
        self.assertEqual(paid.status, "paid")
        # Lost-response / double-tap retry by the SAME tenant replays the
        # paid request instead of not_found + a brute-force failure count.
        replay = confirm_cashout("240101", tenant_id=tenant.id, actor_user_id=7)
        self.assertEqual(replay.id, req.id)
        self.assertEqual(replay.status, "paid")
        driver.refresh_from_db()
        self.assertEqual(driver.wallet_balance, Decimal("400.00"))
        # Another tenant probing the paid code still gets not_found.
        with self.assertRaises(CashoutError):
            confirm_cashout(
                "240101", tenant_id=other_tenant.id, actor_user_id=8)


class TenantSchemaMoneyTests(TransactionTestCase):
    """Loyalty grant + redeem live in the tenant schema."""

    SCHEMA = "heavy24b_tenant"

    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from tenancy.models import Plan, Tenant

        connection.set_schema_to_public()

        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{cls.SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=cls.SCHEMA).delete()
        Plan.objects.filter(code="heavy24b-tenant-plan").delete()
        plan = Plan.objects.create(
            name="Heavy24B tenant plan", code="heavy24b-tenant-plan")
        tenant = Tenant(
            schema_name=cls.SCHEMA, name="Heavy24B Tenant",
            slug="heavy24b-tenant", plan=plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant = tenant

    @classmethod
    def tearDownClass(cls):
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{cls.SCHEMA}" CASCADE')
        super().tearDownClass()

    def _owner(self):
        from accounts.models import User

        suffix = next(_suffix_seq)
        return User.objects.create(
            username=f"heavy24b-owner-{suffix}", role=User.Roles.TENANT_OWNER,
            tenant=self.tenant)

    def test_loyalty_grant_key_replays_same_and_refuses_different(self):
        from menu.models import LoyaltyTransaction, Order
        from menu.views import OwnerCustomerLoyaltyGrantView

        cust = _customer(points=100)
        factory = APIRequestFactory()
        with schema_context(self.SCHEMA):
            Order.objects.create(
                order_number=f"H24B-{cust.id}", customer_id=cust.id)

            def post(payload):
                req = factory.post(
                    f"/api/owner/customers/{cust.id}/loyalty-grant/",
                    payload, format="json")
                req.user = self._owner()
                req.tenant = self.tenant
                return OwnerCustomerLoyaltyGrantView.as_view()(
                    req, customer_id=cust.id)

            resp = post({"delta": 50, "reason": "goodwill",
                         "idempotency_key": "h24b-grant-1"})
            self.assertEqual(resp.status_code, 200, resp.data)
            self.assertEqual(resp.data["loyalty_points"], 150)
            replay = post({"delta": 50, "reason": "goodwill",
                           "idempotency_key": "h24b-grant-1"})
            self.assertEqual(replay.status_code, 200, replay.data)
            self.assertEqual(replay.data["loyalty_points"], 150)
            self.assertTrue(replay.data.get("duplicate"))
            for payload in (
                    {"delta": 51, "reason": "goodwill",
                     "idempotency_key": "h24b-grant-1"},
                    {"delta": 50, "reason": "other",
                     "idempotency_key": "h24b-grant-1"}):
                mismatch = post(payload)
                self.assertEqual(mismatch.status_code, 409, mismatch.data)
                self.assertEqual(
                    mismatch.data.get("code"), "idempotency_mismatch")
            self.assertEqual(
                LoyaltyTransaction.objects.filter(
                    customer_id=cust.id).count(), 1)
        cust.refresh_from_db()
        self.assertEqual(cust.loyalty_points, 150)

    def test_redeem_replay_changed_points_refused(self):
        from accounts.models import WalletTransaction
        from menu.models import LoyaltyConfig
        from menu.views import CustomerLoyaltyRedeemView

        cust = _customer("10.00", points=500)
        factory = APIRequestFactory()
        with schema_context(self.SCHEMA):
            LoyaltyConfig.objects.update_or_create(
                pk=1, defaults={"enabled": True, "redeem_threshold": 100,
                                "points_value": Decimal("0.0100")})
            WalletTransaction.objects.create(
                customer_id=cust.id, type=WalletTransaction.Type.LOYALTY,
                amount=Decimal("1.00"), balance_after=Decimal("10.00"),
                reference="loyalty:100pts",
                idempotency_key=f"loyalty:{self.SCHEMA}:h24b-redeem-1")

            def post(points):
                req = factory.post(
                    "/api/customer/loyalty/redeem/",
                    {"points": points, "idempotency_key": "h24b-redeem-1"},
                    format="json")
                force_authenticate(req, user=cust)
                req.tenant = self.tenant
                return CustomerLoyaltyRedeemView.as_view()(req)

            replay = post(100)
            self.assertEqual(replay.status_code, 200, replay.data)
            self.assertTrue(replay.data.get("duplicate"))
            mismatch = post(50)
            self.assertEqual(mismatch.status_code, 409, mismatch.data)
            self.assertEqual(mismatch.data.get("code"), "idempotency_mismatch")
        cust.refresh_from_db()
        self.assertEqual(cust.loyalty_points, 500)
        self.assertEqual(cust.wallet_balance, Decimal("10.00"))


class BonusVoucherPayloadBoundTests(TransactionTestCase):
    def _admin(self):
        from accounts.models import User

        suffix = next(_suffix_seq)
        return User.objects.create(
            username=f"heavy24b-admin-{suffix}", is_staff=True,
            is_superuser=True, role=User.Roles.PLATFORM_SUPERADMIN)

    def test_bonus_replay_changed_amount_or_targets_refused(self):
        from accounts.views import AdminWalletBonusView

        admin = self._admin()
        cust = _customer()
        other = _customer()
        factory = APIRequestFactory()

        def post(payload):
            req = factory.post("/api/admin/wallet/bonus/", payload, format="json")
            req.user = admin
            return AdminWalletBonusView.as_view()(req)

        resp = post({"customer_ids": [cust.id], "amount": "10.00",
                     "idempotency_key": "h24b-bonus-1"})
        self.assertEqual(resp.status_code, 200, resp.data)
        replay = post({"customer_ids": [cust.id], "amount": "10.00",
                       "idempotency_key": "h24b-bonus-1"})
        self.assertEqual(replay.status_code, 200, replay.data)
        self.assertTrue(replay.data.get("duplicate"))
        for payload in (
                {"customer_ids": [cust.id], "amount": "11.00",
                 "idempotency_key": "h24b-bonus-1"},
                {"customer_ids": [other.id], "amount": "10.00",
                 "idempotency_key": "h24b-bonus-1"}):
            mismatch = post(payload)
            self.assertEqual(mismatch.status_code, 409, mismatch.data)
            self.assertEqual(mismatch.data.get("code"), "idempotency_mismatch")
        cust.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("10.00"))
        self.assertEqual(other.wallet_balance, Decimal("0.00"))

    def test_voucher_batch_replay_changed_payload_refused(self):
        from accounts.views import AdminWalletVoucherView

        admin = self._admin()
        factory = APIRequestFactory()

        def post(payload):
            req = factory.post(
                "/api/admin/wallet/vouchers/", payload, format="json")
            req.user = admin
            return AdminWalletVoucherView.as_view()(req)

        resp = post({"amount": "20.00", "count": 2, "note": "welcome",
                     "idempotency_key": "h24b-voucher-1"})
        self.assertEqual(resp.status_code, 201, resp.data)
        replay = post({"amount": "20.00", "count": 2, "note": "welcome",
                       "idempotency_key": "h24b-voucher-1"})
        self.assertEqual(replay.status_code, 200, replay.data)
        # Heavy28-D: codes are shown once at mint; replay is scrubbed.
        self.assertEqual(replay.data["codes"], [])
        self.assertTrue(replay.data["codes_shown_once"])
        self.assertEqual(len(replay.data["voucher_ids"]), 2)
        for payload in (
                {"amount": "21.00", "count": 2, "note": "welcome",
                 "idempotency_key": "h24b-voucher-1"},
                {"amount": "20.00", "count": 3, "note": "welcome",
                 "idempotency_key": "h24b-voucher-1"},
                {"amount": "20.00", "count": 2, "note": "other",
                 "idempotency_key": "h24b-voucher-1"}):
            mismatch = post(payload)
            self.assertEqual(mismatch.status_code, 409, mismatch.data)
            self.assertEqual(mismatch.data.get("code"), "idempotency_mismatch")
