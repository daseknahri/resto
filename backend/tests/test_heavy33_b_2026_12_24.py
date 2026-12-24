"""Kepoli heavy33 Track B: money/idempotency fresh gaps.

1. Voucher-batch note was truncated at 200 chars BEFORE the payload
   fingerprint, so a same-key replay whose note differed only past
   the cut aliased the first batch. Refuse overlong notes (heavy32
   drawer/loyalty law: refuse, never truncate into an alias).
2. Owner wallet charge truncated order_number (100) and note (200)
   before the charge-request replay comparison (and order
   validation), aliasing tail-differing payloads. Refuse overlong.
3. Huge-int garbage: bonus customer_ids digit-strings crashed int()
   (>4300 digits) and huge ints overflowed the bigint pk lookup;
   hand-in tenant fingerprint int() crashed the same way; wallet
   _coerce_id let huge ids reach the DB as overflow 500s.
4. Money service boundaries str()-coerced garbage text (int/list
   idempotency keys aliased their repr, list references/notes stored
   as reprs) or crashed on it (settlement reference/currency
   .strip()/.upper() on a list). Views refuse most of this; the
   services refuse too (heavy32 shared-payout / next34 precedent):
   driver payout, cash-out create, cash hand-in, shared counter
   top-up/reversal, platform payout, settlement legs, and the core
   wallet credit/debit/float/transfer lanes.

Wallet OFF in prod; tests enable it via conftest.
"""
import itertools
from decimal import Decimal

from django.core import signing
from django.db import connection
from django.test import TransactionTestCase, override_settings
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

_phone_seq = itertools.count(600033010)
_suffix_seq = itertools.count(1)
SCHEMA = "heavy33b_tenant"
HUGE = 10 ** 30


def _customer(balance="0.00", **kw):
    from accounts.models import Customer

    return Customer.objects.create(
        name="Heavy33B", phone="+212" + str(next(_phone_seq)),
        phone_verified=True, wallet_balance=Decimal(balance), **kw)


class Heavy33BBase(TransactionTestCase):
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
        Plan.objects.filter(code="heavy33b-plan").delete()
        plan = Plan.objects.create(name="Heavy33B plan", code="heavy33b-plan")
        tenant = Tenant(
            schema_name=SCHEMA, name="Heavy33B Resto",
            slug="heavy33b", plan=plan)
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
            username=f"heavy33b-admin-{suffix}",
            role=User.Roles.PLATFORM_SUPERADMIN,
            is_staff=True, is_superuser=True)

    def _owner(self):
        from accounts.models import User

        suffix = next(_suffix_seq)
        return User.objects.create(
            username=f"heavy33b-owner-{suffix}",
            role=User.Roles.TENANT_OWNER, tenant=self.tenant)

    def _post(self, user, path, payload, view, tenant_schema=True, **kw):
        req = self.factory.post(path, payload, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant
        if tenant_schema:
            with schema_context(SCHEMA):
                return view.as_view()(req, **kw)
        connection.set_schema_to_public()
        return view.as_view()(req, **kw)


class VoucherNoteTests(Heavy33BBase):
    def test_overlong_note_refused_not_truncated_into_alias(self):
        from accounts.models import WalletVoucher
        from accounts.views import AdminWalletVoucherView

        admin = self._admin()
        before = WalletVoucher.objects.count()
        resp = self._post(admin, "/api/admin/wallet/vouchers/", {
            "amount": "20.00", "count": 1, "note": "n" * 200 + "X",
            "idempotency_key": "h33b-voucher-1"},
            AdminWalletVoucherView, tenant_schema=False)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(WalletVoucher.objects.count(), before)
        # A note at the bound still mints and exact-replays.
        ok = self._post(admin, "/api/admin/wallet/vouchers/", {
            "amount": "20.00", "count": 1, "note": "n" * 200,
            "idempotency_key": "h33b-voucher-2"},
            AdminWalletVoucherView, tenant_schema=False)
        self.assertEqual(ok.status_code, 201, ok.data)
        exact = self._post(admin, "/api/admin/wallet/vouchers/", {
            "amount": "20.00", "count": 1, "note": "n" * 200,
            "idempotency_key": "h33b-voucher-2"},
            AdminWalletVoucherView, tenant_schema=False)
        self.assertEqual(exact.status_code, 200, exact.data)
        self.assertTrue(exact.data.get("idempotent_replay"))


class OwnerChargeTextTests(Heavy33BBase):
    def _charge(self, owner, cust, **extra):
        from accounts.views import _WALLET_PAY_SALT
        from menu.views import OwnerWalletChargeView

        token = signing.dumps({"cid": cust.id}, salt=_WALLET_PAY_SALT)
        payload = {"token": token, "amount": "100.00",
                   "idempotency_key": "h33b-charge-1"}
        payload.update(extra)
        return self._post(owner, "/api/owner/wallet/charge/", payload,
                          OwnerWalletChargeView)

    def test_overlong_order_number_and_note_refused(self):
        from accounts.models import WalletChargeRequest

        owner = self._owner()
        cust = _customer("500.00")
        for extra in ({"order_number": "o" * 101},
                      {"note": "n" * 201}):
            resp = self._charge(owner, cust, **extra)
            self.assertEqual(resp.status_code, 400, (extra, resp.data))
        self.assertEqual(WalletChargeRequest.objects.filter(
            customer_id=cust.id).count(), 0)
        ok = self._charge(owner, cust, note="n" * 200)
        self.assertEqual(ok.status_code, 202, ok.data)


class HugeIntGarbageTests(Heavy33BBase):
    def test_bonus_customer_ids_huge_refused_clean(self):
        from accounts.views import AdminWalletBonusView

        admin = self._admin()
        cust = _customer("0.00")
        for ids in (["9" * 5000], [HUGE], [str(HUGE)]):
            resp = self._post(admin, "/api/admin/wallet/bonus/", {
                "amount": "10.00", "customer_ids": ids,
                "idempotency_key": "h33b-bonus-huge"},
                AdminWalletBonusView, tenant_schema=False)
            self.assertEqual(resp.status_code, 400, (ids, resp.data))
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("0.00"))

    def test_handin_huge_tenant_refused_clean(self):
        from accounts.views import DriverCashHandInView

        driver = _customer("0.00", is_driver=True)
        resp = self._post(driver, "/api/driver/cash-handin/", {
            "amount": "10.00", "tenant_id": "9" * 5000},
            DriverCashHandInView, tenant_schema=False)
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_wallet_coerce_id_huge_refused(self):
        from accounts.wallet_service import WalletError, credit_wallet

        for bad_id in (HUGE, str(HUGE), "9" * 5000):
            with self.assertRaises(WalletError):
                credit_wallet(bad_id, Decimal("10.00"),
                              idempotency_key="h33b-huge-id")


class ServiceGarbageTextTests(TransactionTestCase):
    def test_driver_payout_garbage_text_refused(self):
        from accounts.driver_service import record_driver_payout
        from accounts.wallet_service import WalletError

        from django.utils import timezone

        from accounts.models import DeliveryJob, DriverPayout

        driver = _customer("500.00", is_driver=True)
        DeliveryJob.objects.create(
            tenant_id=1, order_number="H33B-PAYOUT-1", driver=driver,
            status=DeliveryJob.Status.DELIVERED,
            driver_payout=Decimal("500.00"), delivered_at=timezone.now())
        for kw in ({"idempotency_key": 12345},
                   {"idempotency_key": ["h33b-p1"]},
                   {"reference": ["bank"]},
                   {"reference": "r" * 121},
                   {"note": ["x"]},
                   {"note": "n" * 201},
                   {"method": ["cash"]},
                   {"currency": ["MAD"]},
                   {"currency": "M" * 9}):
            with self.assertRaises(WalletError, msg=str(kw)):
                record_driver_payout(driver.id, "10.00", **kw)
        self.assertEqual(DriverPayout.objects.filter(
            driver_id=driver.id).count(), 0)
        driver.refresh_from_db()
        self.assertEqual(driver.wallet_balance, Decimal("500.00"))

    def test_cashout_and_handin_garbage_key_refused(self):
        from accounts.cash_service import CashHandInError, initiate_handin
        from accounts.driver_service import CashoutError, create_cashout_request

        driver = _customer("500.00", is_driver=True, driver_approved=True)
        for bad_key in (12345, ["h33b-co"]):
            with self.assertRaises(CashoutError):
                create_cashout_request(driver.id, "100.00",
                                       idempotency_key=bad_key)
            with self.assertRaises(CashHandInError):
                initiate_handin(driver.id, "10.00",
                                idempotency_key=bad_key)
        with self.assertRaises(CashHandInError):
            initiate_handin(driver.id, "10.00", note=["x"],
                            idempotency_key="h33b-hi-note")

    @override_settings(SHARED_WALLET_ENABLED=True)
    def test_shared_counter_garbage_text_refused(self):
        from accounts import shared_wallet as sw
        from accounts.wallet_service import WalletError
        from tenancy.models import Plan, Tenant

        plan, _created = Plan.objects.get_or_create(code="growth")
        tenant = Tenant(schema_name="h33bshared", name="H33bshared",
                        slug="h33bshared", plan=plan)
        tenant.auto_create_schema = False
        tenant.save()
        cust = _customer("0.00")
        for kw in ({"idempotency_key": 12345},
                   {"idempotency_key": "h33b-ct-1", "reference": ["x"]},
                   {"idempotency_key": "h33b-ct-2", "note": ["x"]}):
            with self.assertRaises(WalletError, msg=str(kw)):
                sw.counter_topup(tenant_id=tenant.id, customer_id=cust.id,
                                 amount="50.00", **kw)
        for kw in ({"idempotency_key": 12345},
                   {"idempotency_key": "h33b-rv-1",
                    "original_group_key": ["x"]},
                   {"idempotency_key": "h33b-rv-2", "reference": ["x"]},
                   {"idempotency_key": "h33b-rv-3", "note": ["x"]}):
            with self.assertRaises(WalletError, msg=str(kw)):
                sw.reverse_counter_topup(
                    tenant_id=tenant.id, customer_id=cust.id,
                    amount="10.00", **kw)
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("0.00"))

    def test_platform_payout_and_settlement_garbage_refused(self):
        from accounts.wallet_service import (
            WalletError, payout_to_customer, record_cash_topup,
            reverse_partner_settlement, settle_partner_commission)

        cust = _customer("0.00")
        for kw in ({"idempotency_key": 12345, "reference": "bank"},
                   {"idempotency_key": "h33b-pp-1", "reference": ["bank"]},
                   {"idempotency_key": "h33b-pp-2", "reference": "bank",
                    "note": ["x"]}):
            with self.assertRaises(WalletError, msg=str(kw)):
                payout_to_customer(None, cust.id, "10.00", **kw)
        with self.assertRaises(WalletError):
            settle_partner_commission(
                None, 1, customer_id=cust.id, amount="10.00",
                idempotency_key="h33b-st-1", reference=["STL"])
        with self.assertRaises(WalletError):
            settle_partner_commission(
                None, 1, customer_id=cust.id, amount="10.00",
                idempotency_key=12345, reference="STL-1")
        with self.assertRaises(WalletError):
            reverse_partner_settlement(
                None, 1, customer_id=cust.id, amount="10.00",
                idempotency_key="h33b-sr-1", reference=["STL"])
        with self.assertRaises(WalletError):
            record_cash_topup(
                admin_user_id=None, tenant_id=1, customer_id=cust.id,
                amount="10.00", currency=["MAD"],
                receipt_reference="CASH-1", received_at=None,
                idempotency_key="h33b-ctop-1")
        with self.assertRaises(WalletError):
            record_cash_topup(
                admin_user_id=None, tenant_id=1, customer_id=cust.id,
                amount="10.00", receipt_reference=["CASH-1"],
                received_at=None, idempotency_key="h33b-ctop-2")

    def test_core_wallet_garbage_text_refused(self):
        from accounts.wallet_service import (
            WalletError, credit_tenant_float, credit_wallet, debit_wallet,
            transfer_between_customers, transfer_to_customer)

        cust = _customer("100.00")
        other = _customer("0.00")
        calls = [
            lambda: credit_wallet(cust.id, "10.00", idempotency_key=12345),
            lambda: credit_wallet(cust.id, "10.00",
                                  idempotency_key="h33b-c1",
                                  reference=["order"]),
            lambda: credit_wallet(cust.id, "10.00",
                                  idempotency_key="h33b-c2", note=["x"]),
            lambda: credit_wallet(cust.id, "10.00",
                                  idempotency_key="h33b-c3",
                                  currency=["MAD"]),
            lambda: debit_wallet(cust.id, "10.00", idempotency_key=["k"]),
            lambda: debit_wallet(cust.id, "10.00",
                                 idempotency_key="h33b-d1",
                                 reference=12345),
            lambda: credit_tenant_float(1, "10.00", idempotency_key=12345),
            lambda: credit_tenant_float(1, "10.00",
                                        idempotency_key="h33b-f1",
                                        reference=["rcpt"]),
            lambda: transfer_to_customer(1, cust.id, "10.00",
                                         idempotency_key=["k"]),
            lambda: transfer_between_customers(
                cust.id, other.id, "10.00", idempotency_key=12345),
            lambda: transfer_between_customers(
                cust.id, other.id, "10.00", idempotency_key="h33b-p2p-1",
                note=["x"]),
        ]
        for call in calls:
            with self.assertRaises(WalletError):
                call()
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("100.00"))
