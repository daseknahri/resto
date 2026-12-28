"""Kepoli heavy27 Track B: money residuals + fresh audit.

1. Long idempotency keys still truncated (tail aliasing) or overflowed
   on accounts bonus/cash-topup/settle/fund/credit/voucher/payout,
   delivery contact, driver cashout/payout/hand-in lanes (heavy26
   residual): distinct keys differing only past the cut aliased, and
   namespaced keys exceeded the 120-char ledger columns.
2. Drawer pay-in/out key was API-optional with no server fallback, so
   an exact retry without a key double-recorded (heavy26 residual).
3. Sub-cent client amounts still silently rounded at views (bonus,
   fund, cash-topup, settle, admin credit, voucher, ride tip, top-up
   intent, COD cash_collected) and shared-wallet _amount, while the
   wallet service refuses sub-cent (next33).
4. Shared-wallet owner payout accepted an empty idempotency key: the
   first empty-key payout then replayed/refused every later one.

Wallet OFF in prod; tests enable it via conftest.
"""
import itertools
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.db import connection
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

_phone_seq = itertools.count(600027010)
_suffix_seq = itertools.count(1)
SCHEMA = "heavy27b_tenant"


def _customer(balance="0.00", **kw):
    from accounts.models import Customer

    return Customer.objects.create(
        name="Heavy27B", phone="+212" + str(next(_phone_seq)),
        phone_verified=True, wallet_balance=Decimal(balance), **kw)


class Heavy27BBase(TransactionTestCase):
    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from tenancy.models import Plan, Tenant

        connection.set_schema_to_public()
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        Plan.objects.filter(code="heavy27b-plan").delete()
        plan = Plan.objects.create(name="Heavy27B plan", code="heavy27b-plan")
        tenant = Tenant(
            schema_name=SCHEMA, name="Heavy27B Resto",
            slug="heavy27b", plan=plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant = tenant
        cls.factory = APIRequestFactory()

    @classmethod
    def tearDownClass(cls):
        connection.set_schema_to_public()
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        connection.set_schema_to_public()
        super().tearDownClass()

    def _admin(self):
        from accounts.models import User

        suffix = next(_suffix_seq)
        return User.objects.create(
            username=f"heavy27b-admin-{suffix}",
            role=User.Roles.PLATFORM_SUPERADMIN,
            is_staff=True, is_superuser=True)

    def _owner(self):
        from accounts.models import User

        suffix = next(_suffix_seq)
        return User.objects.create(
            username=f"heavy27b-owner-{suffix}",
            role=User.Roles.TENANT_OWNER, tenant=self.tenant)

    def _post(self, user, path, payload, view, tenant_schema=False, **kw):
        req = self.factory.post(path, payload, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant
        if tenant_schema:
            with schema_context(SCHEMA):
                return view.as_view()(req, **kw)
        connection.set_schema_to_public()
        return view.as_view()(req, **kw)


class BonusCreditVoucherTests(Heavy27BBase):
    def test_bonus_subcent_refused_and_long_key_tail_distinct(self):
        from accounts.views import AdminWalletBonusView

        admin = self._admin()
        cust = _customer()
        resp = self._post(admin, "/api/admin/wallet/bonus/", {
            "amount": "10.005", "customer_ids": [cust.id],
            "idempotency_key": "h27b-bonus-sub"}, AdminWalletBonusView)
        self.assertEqual(resp.status_code, 400, resp.data)
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("0.00"))
        # Union 28 Dec: next85 hard-refuse supersedes heavy27
        # bounded-hash (voucher shape below).
        for amount, tail in (("10.00", "a"), ("11.00", "b")):
            resp = self._post(admin, "/api/admin/wallet/bonus/", {
                "amount": amount, "customer_ids": [cust.id],
                "idempotency_key": "b" * 140 + "-" + tail},
                AdminWalletBonusView)
            self.assertEqual(resp.status_code, 400, resp.data)
            self.assertEqual(resp.data.get("code"),
                             "bad_idempotency_key", resp.data)
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("0.00"))

    def test_admin_credit_subcent_refused_and_long_key_tail_distinct(self):
        from accounts.views import AdminCustomerCreditView

        admin = self._admin()
        cust = _customer()
        path = f"/api/admin/customers/{cust.id}/credit/"
        resp = self._post(admin, path, {
            "amount": "5.005", "idempotency_key": "h27b-credit-sub"},
            AdminCustomerCreditView, customer_id=cust.id)
        self.assertEqual(resp.status_code, 400, resp.data)
        # Union 28 Dec: next85 hard-refuse supersedes heavy27 hash.
        for amount, tail in (("5.00", "a"), ("6.00", "b")):
            resp = self._post(admin, path, {
                "amount": amount,
                "idempotency_key": "c" * 140 + "-" + tail},
                AdminCustomerCreditView, customer_id=cust.id)
            self.assertEqual(resp.status_code, 400, resp.data)
            self.assertEqual(resp.data.get("code"),
                             "bad_idempotency_key", resp.data)
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("0.00"))

    def test_voucher_subcent_refused_and_long_key_tail_distinct(self):
        from accounts.models import VoucherBatch, WalletVoucher
        from accounts.views import AdminWalletVoucherView

        admin = self._admin()
        resp = self._post(admin, "/api/admin/wallet/vouchers/", {
            "amount": "20.005", "count": 1,
            "idempotency_key": "h27b-voucher-sub"}, AdminWalletVoucherView)
        self.assertEqual(resp.status_code, 400, resp.data)
        before = WalletVoucher.objects.filter(
            amount__in=[Decimal("20.00"), Decimal("21.00")]).count()
        # Next43 C strict-after-gate supersedes the heavy27 bounded-hash
        # lane for voucher mint: an overlong idempotency_key refuses
        # bad_idempotency_key instead of minting under a hashed key.
        for amount, tail in (("20.00", "a"), ("21.00", "b")):
            resp = self._post(admin, "/api/admin/wallet/vouchers/", {
                "amount": amount, "count": 1,
                "idempotency_key": "v" * 140 + "-" + tail},
                AdminWalletVoucherView)
            self.assertEqual(resp.status_code, 400, resp.data)
            self.assertEqual(resp.data.get("code"),
                             "bad_idempotency_key", resp.data)
        self.assertEqual(
            WalletVoucher.objects.filter(
                amount__in=[Decimal("20.00"), Decimal("21.00")]).count(),
            before)
        self.assertTrue(all(
            len(k) <= 128 for k in VoucherBatch.objects.values_list(
                "idempotency_key", flat=True)))


class FundDrawerRideTests(Heavy27BBase):
    def test_fund_subcent_refused_and_long_key_tail_distinct(self):
        from accounts.views import AdminFundTenantView

        admin = self._admin()
        base = {"tenant_id": self.tenant.id, "reference": "H27B-FUND"}
        resp = self._post(admin, "/api/admin/wallet/fund/", {
            **base, "amount": "10.005",
            "idempotency_key": "h27b-fund-sub"}, AdminFundTenantView)
        self.assertEqual(resp.status_code, 400, resp.data)
        # Union 28 Dec: next85 hard-refuse supersedes heavy27 hash.
        for amount, tail in (("10.00", "a"), ("11.00", "b")):
            resp = self._post(admin, "/api/admin/wallet/fund/", {
                **base, "amount": amount,
                "idempotency_key": "f" * 140 + "-" + tail},
                AdminFundTenantView)
            self.assertEqual(resp.status_code, 400, resp.data)
            self.assertEqual(resp.data.get("code"),
                             "bad_idempotency_key", resp.data)

    def test_drawer_without_key_refused_nothing_recorded(self):
        from menu.models import DrawerSession, DrawerTransaction
        from menu.views import DrawerTransactionView

        owner = self._owner()
        with schema_context(SCHEMA):
            DrawerSession.objects.create(
                opened_by_user_id=owner.id, opened_by_name="Owner",
                opening_float=Decimal("100.00"),
                opened_at=timezone.now(),
                status=DrawerSession.Status.OPEN)
        resp = self._post(
            owner, "/api/owner/drawer/transaction/",
            {"kind": "pay_out", "amount": "25.00", "reason": "H27B milk"},
            DrawerTransactionView, tenant_schema=True)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(
            resp.data.get("code"), "idempotency_key_required")
        with schema_context(SCHEMA):
            self.assertEqual(DrawerTransaction.objects.filter(
                reason="H27B milk").count(), 0)

    def test_ride_tip_subcent_refused_not_rounded(self):
        from accounts.models import Customer
        from accounts.ride_views import RideTipView

        rider = MagicMock(spec=Customer)
        rider.id = 10
        rider.pk = 10
        with patch(
                "accounts.ride_views.RideRequestThrottle.allow_request",
                return_value=True):
            req = self.factory.post(
                "/api/rides/1/tip/", {"amount": "5.005"}, format="json")
            sess = MagicMock()
            sess.get = lambda k, d=None: {"customer_id": 10}.get(k, d)
            req.session = sess
            force_authenticate(req, user=rider)
            resp = RideTipView.as_view()(req, ride_id=1)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data["code"], "bad_amount")


class PayoutHandinSharedTests(Heavy27BBase):
    def test_platform_payout_long_key_tail_distinct_and_replays(self):
        from accounts.models import PlatformBalance
        from accounts.wallet_service import payout_to_customer

        PlatformBalance.objects.update_or_create(
            pk=1, defaults={"balance": Decimal("100.00")})
        cust = _customer()
        admin = self._admin()
        keys = ["p" * 140 + "-a", "p" * 140 + "-b"]
        for amount, key in (("10.00", keys[0]), ("11.00", keys[1])):
            platform_tx, wallet_tx = payout_to_customer(
                admin.id, cust.id, Decimal(amount),
                idempotency_key=key, reference="H27B-PAYOUT")
            self.assertLessEqual(len(platform_tx.idempotency_key), 120)
            self.assertLessEqual(len(wallet_tx.idempotency_key), 120)
            self.assertNotEqual(
                platform_tx.idempotency_key, wallet_tx.idempotency_key)
        # Exact replay of the first long key moves nothing again.
        payout_to_customer(
            admin.id, cust.id, Decimal("10.00"),
            idempotency_key=keys[0], reference="H27B-PAYOUT")
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("21.00"))

    def test_handin_terminal_long_key_derives_fresh_key(self):
        from accounts.cash_service import _resolve_handin_idempotency
        from accounts.models import DriverCashHandIn

        driver = _customer(is_driver=True)
        key = "h" * 120
        DriverCashHandIn.objects.create(
            driver=driver, tenant_id=self.tenant.id,
            amount=Decimal("50.00"), code="270001",
            status=DriverCashHandIn.Status.CANCELLED,
            idempotency_key=key)
        existing, effective = _resolve_handin_idempotency(
            key, driver_id=driver.id, amount=Decimal("50.00"),
            tenant_id=self.tenant.id)
        self.assertIsNone(existing)
        self.assertNotEqual(effective, key)
        self.assertLessEqual(len(effective), 120)

    @override_settings(
        SHARED_WALLET_ENABLED=True, WALLET_REAL_MONEY_ENABLED=True)
    def test_shared_payout_empty_key_and_subcent_refused(self):
        from accounts import shared_wallet as sw
        from accounts.models import SharedWalletEntry
        from accounts.wallet_service import WalletError

        tenant_id = 270001
        SharedWalletEntry.objects.create(
            group_key="h27b-seed", kind=SharedWalletEntry.Kind.ORDER_PAYMENT,
            account=SharedWalletEntry.Account.OWNER,
            signed_amount=Decimal("100.00"), tenant_id=tenant_id)
        with self.assertRaises(WalletError):
            sw.record_owner_payout(
                tenant_id=tenant_id, amount="10.00",
                idempotency_key="", reference="H27B")
        with self.assertRaises(WalletError):
            sw.record_owner_payout(
                tenant_id=tenant_id, amount="10.005",
                idempotency_key="h27b-shared-sub", reference="H27B")
        self.assertEqual(sw.owner_settlement_balance(tenant_id),
                         Decimal("100.00"))
