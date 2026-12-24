"""Kepoli heavy29 Track B: money/idempotency fresh hunt.

1. Drawer open/close had no idempotency key: an exact close retry
   after a new session opened closed the NEW session with the old
   counted total; an open retry 409'd indistinguishably.
2. Mark-paid attestation tender was not DB-bound: a bare cash
   attest replayed under the same key as card attestation success.
3. Admin bonus prior-row prefix scan aliased colon-suffixed keys:
   bonus "k:<cid>" made bonus "k" report duplicate, minting nothing.
4. Shared-wallet reversal reference truncated long group keys, so
   two top-ups differing only in the tail shared one cumulative
   reversal bound (second reversal refused / replay ambiguous).
5. Voucher revoke was read-then-save: a redeem landing in the gap
   was overwritten revoked-after-used instead of 409 already_used.
6. Voucher mint expires_days overflowed timedelta/datetime (500),
   huge digit strings tripped int conversion, and the expiry-spec
   fingerprint was representation-sensitive ("30" vs 30 mismatch).
7. Owner order-status cache marker bound only the status: same key
   + status with a changed owner_note replayed and dropped the note.

Wallet OFF in prod; tests enable it via conftest.
"""
import itertools
from decimal import Decimal
from unittest import mock

from django.db import connection
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

_phone_seq = itertools.count(600029010)
_suffix_seq = itertools.count(1)
SCHEMA = "heavy29b_tenant"


def _customer(balance="0.00", **kw):
    from accounts.models import Customer

    return Customer.objects.create(
        name="Heavy29B", phone="+212" + str(next(_phone_seq)),
        phone_verified=True, wallet_balance=Decimal(balance), **kw)


class Heavy29BBase(TransactionTestCase):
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
        Plan.objects.filter(code="heavy29b-plan").delete()
        plan = Plan.objects.create(name="Heavy29B plan", code="heavy29b-plan")
        tenant = Tenant(
            schema_name=SCHEMA, name="Heavy29B Resto",
            slug="heavy29b", plan=plan)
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
            username=f"heavy29b-admin-{suffix}",
            role=User.Roles.PLATFORM_SUPERADMIN,
            is_staff=True, is_superuser=True)

    def _owner(self):
        from accounts.models import User

        suffix = next(_suffix_seq)
        return User.objects.create(
            username=f"heavy29b-owner-{suffix}",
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

    def _patch(self, user, path, payload, view, **kw):
        req = self.factory.patch(path, payload, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant
        with schema_context(SCHEMA):
            return view.as_view()(req, **kw)


class DrawerOpenCloseIdempotencyTests(Heavy29BBase):
    def test_open_close_exact_retry_replays_changed_mismatches(self):
        from menu.models import DrawerSession
        from menu.views import DrawerCloseView, DrawerOpenView

        owner = self._owner()
        with schema_context(SCHEMA):
            DrawerSession.objects.all().delete()
        open_payload = {"opening_float": "100.00", "note": "morning",
                        "idempotency_key": "h29b-open-1"}
        resp = self._post(owner, "/api/owner/drawer/open/",
                          open_payload, DrawerOpenView)
        self.assertEqual(resp.status_code, 201, resp.data)
        first_id = resp.data["id"]
        # Exact open retry replays the same session, not already_open.
        resp2 = self._post(owner, "/api/owner/drawer/open/",
                           open_payload, DrawerOpenView)
        self.assertEqual(resp2.status_code, 201, resp2.data)
        self.assertEqual(resp2.data["id"], first_id)
        # Changed float under the same key mismatches.
        resp3 = self._post(owner, "/api/owner/drawer/open/", {
            **open_payload, "opening_float": "50.00"}, DrawerOpenView)
        self.assertEqual(resp3.status_code, 409, resp3.data)
        self.assertEqual(resp3.data.get("code"), "idempotency_mismatch")

        close_payload = {"counted_total": "100.00", "note": "night",
                         "idempotency_key": "h29b-close-1"}
        resp4 = self._post(owner, "/api/owner/drawer/close/",
                           close_payload, DrawerCloseView)
        self.assertEqual(resp4.status_code, 200, resp4.data)
        self.assertEqual(resp4.data["id"], first_id)
        # A new session opens; the lost-response close retry must
        # replay the closed session, never close the new one.
        resp5 = self._post(owner, "/api/owner/drawer/open/", {
            "opening_float": "80.00", "idempotency_key": "h29b-open-2"},
            DrawerOpenView)
        self.assertEqual(resp5.status_code, 201, resp5.data)
        second_id = resp5.data["id"]
        resp6 = self._post(owner, "/api/owner/drawer/close/",
                           close_payload, DrawerCloseView)
        self.assertEqual(resp6.status_code, 200, resp6.data)
        self.assertEqual(resp6.data["id"], first_id)
        with schema_context(SCHEMA):
            second = DrawerSession.objects.get(pk=second_id)
        self.assertEqual(second.status, DrawerSession.Status.OPEN)
        # Changed counted total under the same close key mismatches
        # and leaves the new session open.
        resp7 = self._post(owner, "/api/owner/drawer/close/", {
            **close_payload, "counted_total": "90.00"}, DrawerCloseView)
        self.assertEqual(resp7.status_code, 409, resp7.data)
        self.assertEqual(resp7.data.get("code"), "idempotency_mismatch")
        with schema_context(SCHEMA):
            second.refresh_from_db()
        self.assertEqual(second.status, DrawerSession.Status.OPEN)
        # Non-text note is a clean 400, not a 500.
        resp8 = self._post(owner, "/api/owner/drawer/close/", {
            "counted_total": "80.00", "note": ["x"]}, DrawerCloseView)
        self.assertEqual(resp8.status_code, 400, resp8.data)


class MarkPaidAttestBindingTests(Heavy29BBase):
    def test_cash_attest_replayed_as_card_mismatches(self):
        from menu.models import Order, OrderPayment
        from menu.views import OwnerOrderMarkPaidView

        owner = self._owner()
        cust = _customer()
        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=f"H29B-MP-{cust.id}", customer_id=cust.id,
                total=Decimal("40.00"))
        path = f"/api/owner/orders/{order.id}/mark-paid/"
        resp = self._post(owner, path, {
            "payment_method": "cash", "idempotency_key": "h29b-mp-1"},
            OwnerOrderMarkPaidView, order_id=order.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        resp2 = self._post(owner, path, {
            "payment_method": "cash", "idempotency_key": "h29b-mp-1"},
            OwnerOrderMarkPaidView, order_id=order.id)
        self.assertEqual(resp2.status_code, 200, resp2.data)
        # Same key, card attestation instead of cash: the tender
        # recorded is cash; reporting success would drop the card
        # attestation and keep counting TPE money as till cash.
        resp3 = self._post(owner, path, {
            "payment_method": "card", "idempotency_key": "h29b-mp-1"},
            OwnerOrderMarkPaidView, order_id=order.id)
        self.assertEqual(resp3.status_code, 409, resp3.data)
        self.assertEqual(resp3.data.get("code"), "idempotency_mismatch")
        with schema_context(SCHEMA):
            self.assertEqual(OrderPayment.objects.filter(
                order=order, method="cash").count(), 1)
            self.assertEqual(OrderPayment.objects.filter(
                order=order, method="card").count(), 0)


class BonusColonKeyAliasTests(Heavy29BBase):
    def test_colon_suffixed_key_does_not_alias_parent_key(self):
        from accounts.views import AdminWalletBonusView

        admin = self._admin()
        cust = _customer()
        # First bonus under a colon-suffixed key naming this customer.
        resp = self._post(admin, "/api/admin/wallet/bonus/", {
            "amount": "10.00", "customer_ids": [cust.id],
            "idempotency_key": f"h29b:{cust.id}"},
            AdminWalletBonusView, tenant_schema=False)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data.get("issued_to"), 1, resp.data)
        # A distinct bonus under the parent key is NOT a duplicate:
        # the prefix scan used to see the first batch's rows.
        resp2 = self._post(admin, "/api/admin/wallet/bonus/", {
            "amount": "10.00", "customer_ids": [cust.id],
            "idempotency_key": "h29b"},
            AdminWalletBonusView, tenant_schema=False)
        self.assertEqual(resp2.status_code, 200, resp2.data)
        self.assertEqual(resp2.data.get("issued_to"), 1, resp2.data)
        self.assertFalse(resp2.data.get("duplicate"), resp2.data)
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("20.00"))
        # Exact retry of the parent key still duplicates.
        resp3 = self._post(admin, "/api/admin/wallet/bonus/", {
            "amount": "10.00", "customer_ids": [cust.id],
            "idempotency_key": "h29b"},
            AdminWalletBonusView, tenant_schema=False)
        self.assertEqual(resp3.data.get("issued_to"), 0, resp3.data)
        self.assertTrue(resp3.data.get("duplicate"), resp3.data)


@override_settings(SHARED_WALLET_ENABLED=True,
                   WALLET_REAL_MONEY_ENABLED=True)
class SharedReversalReferenceTests(Heavy29BBase):
    def test_long_group_keys_reversal_bounds_do_not_alias(self):
        from accounts import shared_wallet as sw

        from tenancy.models import Plan, Tenant

        plan, _ = Plan.objects.get_or_create(code="growth")
        tenant = Tenant(schema_name="heavy29b_shared", name="H29B Shared",
                        slug="heavy29b-shared", plan=plan)
        tenant.auto_create_schema = False
        tenant.save()
        cust = _customer()
        prefix = "k" * 149
        key_a = prefix + "-tail-001"
        key_b = prefix + "-tail-002"
        self.assertEqual(len(key_a), 158)
        for key in (key_a, key_b):
            sw.counter_topup(
                tenant_id=tenant.id, customer_id=cust.id,
                amount="10.00", idempotency_key=key)
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("20.00"))
        sw.reverse_counter_topup(
            tenant_id=tenant.id, customer_id=cust.id,
            amount="10.00", idempotency_key="h29b-rev-a",
            original_group_key=key_a)
        # Second top-up's reversal bound is its own: the truncated
        # reference used to count the first reversal against it.
        sw.reverse_counter_topup(
            tenant_id=tenant.id, customer_id=cust.id,
            amount="10.00", idempotency_key="h29b-rev-b",
            original_group_key=key_b)
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("0.00"))


class VoucherRevokeRaceTests(Heavy29BBase):
    def test_redeem_in_gap_wins_over_revoke(self):
        from accounts.models import WalletVoucher
        from accounts.views import AdminWalletVoucherRevokeView

        admin = self._admin()
        cust = _customer()
        voucher = WalletVoucher.objects.create(
            code=WalletVoucher.generate_code(), amount=Decimal("15.00"))
        real_manager = WalletVoucher.objects
        real_save = WalletVoucher.save
        real_filter = type(real_manager).filter

        def mark_used():
            real_filter(real_manager, pk=voucher.pk).update(
                is_used=True, used_by=cust, used_at=timezone.now())

        def save_with_race(self, *args, **kwargs):
            # A redeem lands between the revoke read and its save.
            mark_used()
            return real_save(self, *args, **kwargs)

        def filter_with_race(self, *args, **kwargs):
            # CAS path: the redeem lands before the guarded update.
            mark_used()
            return real_filter(self, *args, **kwargs)

        with mock.patch.object(WalletVoucher, "save", save_with_race), \
                mock.patch.object(
                    type(real_manager), "filter", filter_with_race):
            resp = self._post(
                admin, f"/api/admin/wallet/vouchers/{voucher.id}/revoke/",
                {}, AdminWalletVoucherRevokeView,
                tenant_schema=False, voucher_id=voucher.id)
        self.assertEqual(resp.status_code, 409, resp.data)
        self.assertEqual(resp.data.get("code"), "already_used")
        voucher.refresh_from_db()
        self.assertTrue(voucher.is_used)
        self.assertFalse(voucher.is_revoked)


class VoucherExpiryBoundsTests(Heavy29BBase):
    def test_huge_expiry_and_count_refused_clean(self):
        from accounts.models import WalletVoucher
        from accounts.views import AdminWalletVoucherView

        admin = self._admin()
        before = WalletVoucher.objects.count()
        for payload in (
                {"amount": "20.00", "expires_days": 1000000000},
                {"amount": "20.00", "expires_days": "9" * 5000},
                {"amount": "20.00", "count": "9" * 5000}):
            resp = self._post(admin, "/api/admin/wallet/vouchers/",
                              payload, AdminWalletVoucherView,
                              tenant_schema=False)
            self.assertEqual(resp.status_code, 400, (payload, resp.data))
        self.assertEqual(WalletVoucher.objects.count(), before)

    def test_expiry_spec_representation_replays(self):
        from accounts.views import AdminWalletVoucherView

        admin = self._admin()
        resp = self._post(admin, "/api/admin/wallet/vouchers/", {
            "amount": "20.00", "count": 1,
            "expires_at": "2027-06-01T00:00:00+00:00",
            "idempotency_key": "h29b-voucher-fp"},
            AdminWalletVoucherView, tenant_schema=False)
        self.assertEqual(resp.status_code, 201, resp.data)
        # Same instant, Z spelling: a true retry, not a mismatch.
        resp2 = self._post(admin, "/api/admin/wallet/vouchers/", {
            "amount": "20.00", "count": 1,
            "expires_at": "2027-06-01T00:00:00Z",
            "idempotency_key": "h29b-voucher-fp"},
            AdminWalletVoucherView, tenant_schema=False)
        self.assertEqual(resp2.status_code, 200, resp2.data)
        self.assertTrue(resp2.data.get("idempotent_replay"), resp2.data)


class OwnerStatusCachePayloadTests(Heavy29BBase):
    def test_changed_note_under_same_key_applies(self):
        from menu.models import Order
        from menu.views import OwnerOrderStatusUpdateView

        owner = self._owner()
        cust = _customer()
        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=f"H29B-ST-{cust.id}", customer_id=cust.id,
                total=Decimal("30.00"))
            status_value = order.status
        # Confirm from the initial status; if the default is already
        # confirmed, the same-status path still applies the note.
        target = "confirmed"
        path = f"/api/owner/orders/{order.id}/status/"
        resp = self._patch(owner, path, {
            "status": target, "owner_note": "first",
            "idempotency_key": "h29b-status-1"},
            OwnerOrderStatusUpdateView, order_id=order.id)
        self.assertEqual(resp.status_code, 200, (status_value, resp.data))
        resp2 = self._patch(owner, path, {
            "status": target, "owner_note": "first",
            "idempotency_key": "h29b-status-1"},
            OwnerOrderStatusUpdateView, order_id=order.id)
        self.assertEqual(resp2.status_code, 200, resp2.data)
        self.assertEqual(resp2.data.get("owner_note"), "first")
        # Changed note under the same key is a changed payload: it
        # must apply (same-status update path), not replay-drop.
        resp3 = self._patch(owner, path, {
            "status": target, "owner_note": "second",
            "idempotency_key": "h29b-status-1"},
            OwnerOrderStatusUpdateView, order_id=order.id)
        self.assertEqual(resp3.status_code, 200, resp3.data)
        self.assertEqual(resp3.data.get("owner_note"), "second", resp3.data)
        with schema_context(SCHEMA):
            order.refresh_from_db()
        self.assertEqual(order.owner_note, "second")
