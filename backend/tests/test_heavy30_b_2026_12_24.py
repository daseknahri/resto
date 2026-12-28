"""Kepoli heavy30 Track B: money/checkout fresh hunt.

1. Checkout fingerprint omitted qty_decimal (weight kg): same key
   with 0.5kg vs 2kg replayed the first order. Garbage option ids
   were filtered out of the fingerprint, garbage int lanes fell
   back to the clean default, course respelling false-mismatched,
   huge coords / non-list items crashed the fingerprint (500
   before the serializer), and direct-lane guest_cod/promo_opt_out
   string spellings aliased the boolean lane checkout ignores.
2. No-key server fingerprints hashed the RAW amount in the p2p /
   driver-payout / driver-hand-in / counter-top-up lanes, so a
   retry respelling 10 as "10.00" minted a new key and moved
   money twice.
3. Settle/reverse stored reference truncated at 120 but replay
   compared the full reference: an exact retry with a long
   reference mismatched. Money views truncated references before
   fingerprinting, so references differing only past the cut
   aliased.
4. Wallet credit/debit/float stored reference/note unbounded:
   a 160-char counter-top-up reference (or a long dish name in a
   void note) overflowed the 100/200-char columns (500).

Wallet OFF in prod; tests enable it via conftest.
"""
import itertools
from decimal import Decimal
from unittest.mock import patch

from django.test import TransactionTestCase, override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

_phone_seq = itertools.count(600030010)
_suffix_seq = itertools.count(1)


def _customer(balance="0.00", **kw):
    from accounts.models import Customer

    return Customer.objects.create(
        name="Heavy30B", phone="+212" + str(next(_phone_seq)),
        phone_verified=True, wallet_balance=Decimal(balance), **kw)


def _tenant():
    from tenancy.models import Plan, Tenant

    suffix = next(_suffix_seq)
    plan = Plan.objects.create(
        name="Heavy30B plan", code=f"heavy30b-plan-{suffix}")
    tenant = Tenant(
        schema_name=f"heavy30b_{suffix}", name="Heavy30B Resto",
        slug=f"heavy30b-{suffix}", plan=plan)
    tenant.auto_create_schema = False
    tenant.save()
    return tenant


def _admin():
    from accounts.models import User

    suffix = next(_suffix_seq)
    return User.objects.create(
        username=f"heavy30b-admin-{suffix}",
        role=User.Roles.PLATFORM_SUPERADMIN,
        is_staff=True, is_superuser=True)


class CheckoutFingerprintTests(TransactionTestCase):
    def _fp(self, data, source="direct"):
        from menu.order_service import checkout_idempotency_fingerprint

        return checkout_idempotency_fingerprint(data, source=source)

    def test_qty_decimal_bound_and_canonical(self):
        base = {"items": [{"slug": "dates", "qty": 1,
                           "qty_decimal": "0.500"}],
                "fulfillment_type": "pickup"}
        self.assertEqual(self._fp(base), self._fp(
            {"items": [{"slug": "dates", "qty": 1,
                        "qty_decimal": 0.5}],
             "fulfillment_type": "pickup"}))
        self.assertNotEqual(self._fp(base), self._fp(
            {"items": [{"slug": "dates", "qty": 1,
                        "qty_decimal": "2.000"}],
             "fulfillment_type": "pickup"}))
        self.assertNotEqual(self._fp(base), self._fp(
            {"items": [{"slug": "dates", "qty": 1}],
             "fulfillment_type": "pickup"}))
        # Garbage weight fingerprints distinctly, never as clean.
        self.assertNotEqual(self._fp(base), self._fp(
            {"items": [{"slug": "dates", "qty": 1,
                        "qty_decimal": "0.5005"}],
             "fulfillment_type": "pickup"}))
        self.assertNotEqual(self._fp(base), self._fp(
            {"items": [{"slug": "dates", "qty": 1,
                        "qty_decimal": [0.5]}],
             "fulfillment_type": "pickup"}))

    def test_garbage_lanes_distinct_and_no_crash(self):
        base = {"items": [{"slug": "x", "qty": 1, "option_ids": [3]}],
                "fulfillment_type": "pickup"}
        for changed in (
                {"items": [{"slug": "x", "qty": 1,
                            "option_ids": [3, 1.9]}]},
                {"items": [{"slug": "x", "qty": 1,
                            "option_ids": [3, True]}]},
                {"items": [{"slug": "x", "qty": "1.0",
                            "option_ids": [3]}]},
                {"items": [{"slug": "x", "qty": "9" * 5000,
                            "option_ids": [3]}]},
                {**base, "redeem_points": "9" * 5000},
                {**base, "delivery_lat": "1e999"},
                {"items": 5},
                {"items": [{"slug": "x", "qty": 1,
                            "option_ids": 5}]},
        ):
            self.assertNotEqual(
                self._fp(base), self._fp(changed), msg=str(changed)[:80])
        # Course respelling the serializer accepts must match.
        self.assertEqual(
            self._fp({"items": [{"slug": "x", "qty": 1, "course": 2}]}),
            self._fp({"items": [{"slug": "x", "qty": 1,
                                 "course": "2"}]}))

    def test_guest_promo_lane_semantics(self):
        base = {"items": [{"slug": "x", "qty": 1}],
                "fulfillment_type": "pickup"}
        # Direct checkout honours only boolean True.
        self.assertNotEqual(
            self._fp({**base, "guest_cod": True}),
            self._fp({**base, "guest_cod": "true"}))
        self.assertNotEqual(
            self._fp({**base, "promo_opt_out": True}),
            self._fp({**base, "promo_opt_out": "true"}))
        # Marketplace honours the string spelling for guest COD and
        # ignores promo_opt_out entirely.
        self.assertEqual(
            self._fp({**base, "guest_cod": True}, "marketplace"),
            self._fp({**base, "guest_cod": "true"}, "marketplace"))
        self.assertEqual(
            self._fp(base, "marketplace"),
            self._fp({**base, "promo_opt_out": True}, "marketplace"))


class SettleLongReferenceTests(TransactionTestCase):
    def _setup(self):
        from accounts.models import (
            PlatformBalance, PlatformBalanceTransaction)

        with patch("tenancy.models.Tenant.create_schema",
                   lambda self, **kw: None):
            tenant = _tenant()
        cust = _customer("80.00")
        PlatformBalance.objects.update_or_create(
            pk=1, defaults={"balance": Decimal("100.00"),
                            "currency": "MAD"})
        PlatformBalanceTransaction.objects.create(
            tenant_id=tenant.id,
            type=PlatformBalanceTransaction.Type.CAPTURE,
            amount=Decimal("100.00"), balance_after=Decimal("100.00"),
            order_number="H30B-1",
            idempotency_key=f"h30b-cap-{tenant.id}")
        return tenant, cust

    def test_settle_reverse_long_reference_exact_retry_replays(self):
        from accounts.wallet_service import (
            WalletError, reverse_partner_settlement,
            settle_partner_commission)

        tenant, cust = self._setup()
        # Union 28 Dec: next99 exact-reference cap supersedes the
        # heavy30 long-reference settle lane too.
        long_ref = "STL-" + "x" * 130
        with self.assertRaises(WalletError):
            settle_partner_commission(
                1, tenant.id, customer_id=cust.id,
                amount=Decimal("30.00"),
                idempotency_key="h30b-settle-1",
                reference=long_ref)
        _tx, _w, dup = settle_partner_commission(
            1, tenant.id, customer_id=cust.id,
            amount=Decimal("30.00"), idempotency_key="h30b-settle-1",
            reference="STL-1")
        self.assertFalse(dup)
        _tx, _w, dup = settle_partner_commission(
            1, tenant.id, customer_id=cust.id,
            amount=Decimal("30.00"), idempotency_key="h30b-settle-1",
            reference="STL-1")
        self.assertTrue(dup)
        with self.assertRaises(WalletError):
            settle_partner_commission(
                1, tenant.id, customer_id=cust.id,
                amount=Decimal("30.00"),
                idempotency_key="h30b-settle-1",
                reference="STL-2")

        # Union 28 Dec: next99 exact-reference cap (100) supersedes
        # the heavy30 long-reference reverse lane; settle long
        # reference replay above stays.
        long_rev = "REV-" + "z" * 130
        with self.assertRaises(WalletError):
            reverse_partner_settlement(
                1, tenant.id, customer_id=cust.id,
                amount=Decimal("10.00"), idempotency_key="h30b-rev-1",
                reference=long_rev)
        _tx, _w, dup = reverse_partner_settlement(
            1, tenant.id, customer_id=cust.id,
            amount=Decimal("10.00"), idempotency_key="h30b-rev-1",
            reference="REV-1")
        self.assertFalse(dup)
        _tx, _w, dup = reverse_partner_settlement(
            1, tenant.id, customer_id=cust.id,
            amount=Decimal("10.00"), idempotency_key="h30b-rev-1",
            reference="REV-1")
        self.assertTrue(dup)
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("60.00"))


class ReferenceTruncationViewTests(TransactionTestCase):
    def _post(self, user, path, payload, view):
        factory = APIRequestFactory()
        req = factory.post(path, payload, format="json")
        force_authenticate(req, user=user)
        return view.as_view()(req)

    def test_overlong_references_refused_not_truncated(self):
        from accounts.views import (
            AdminCashTopupView, AdminFundTenantView,
            AdminSettleCommissionView)

        admin = _admin()
        with patch("tenancy.models.Tenant.create_schema",
                   lambda self, **kw: None):
            tenant = _tenant()
        resp = self._post(admin, "/api/admin/wallet/fund-tenant/", {
            "tenant_id": tenant.id, "amount": "10.00",
            "reference": "R" * 121}, AdminFundTenantView)
        self.assertEqual(resp.status_code, 400, resp.data)

        # Cash/settle resolve the linked partner first; link one.
        from accounts.models import TenantCustomerLink

        cust = _customer("50.00")
        TenantCustomerLink.objects.create(
            tenant_id=tenant.id, customer=cust,
            linked_by_user_id=admin.id)
        resp = self._post(admin, "/api/admin/wallet/cash-topup/", {
            "tenant_id": tenant.id, "amount": "10.00",
            "receipt_reference": "R" * 121,
            "received_at": "2026-12-24T10:00:00Z"},
            AdminCashTopupView)
        self.assertEqual(resp.status_code, 400, resp.data)
        resp = self._post(
            admin, "/api/admin/wallet/settle-commission/", {
                "tenant_id": tenant.id, "amount": "10.00",
                "reference": "R" * 101}, AdminSettleCommissionView)
        self.assertEqual(resp.status_code, 400, resp.data)


class WalletReferenceOverflowTests(TransactionTestCase):
    def test_long_reference_and_note_stored_bounded_replay_exact(self):
        from accounts.wallet_service import (
            WalletError, credit_tenant_float, credit_wallet)

        cust = _customer()
        long_ref = "counter:" + "x" * 160
        long_note = "Void item: " + "y" * 250
        tx = credit_wallet(
            cust.id, "20.00", idempotency_key="h30b-credit-1",
            reference=long_ref, note=long_note)
        self.assertLessEqual(len(tx.reference), 100)
        self.assertLessEqual(len(tx.note), 200)
        replay = credit_wallet(
            cust.id, "20.00", idempotency_key="h30b-credit-1",
            reference=long_ref, note=long_note)
        self.assertEqual(replay.id, tx.id)
        with self.assertRaises(WalletError):
            credit_wallet(
                cust.id, "20.00", idempotency_key="h30b-credit-1",
                reference=long_ref + "z", note=long_note)

        with patch("tenancy.models.Tenant.create_schema",
                   lambda self, **kw: None):
            tenant = _tenant()
            float_tx = credit_tenant_float(
                tenant.id, "30.00", idempotency_key="h30b-float-1",
                reference="F" * 160, note="n" * 250)
        self.assertLessEqual(len(float_tx.reference), 120)
        self.assertLessEqual(len(float_tx.note), 200)


@override_settings(WALLET_P2P_ENABLED=True)
class P2PAmountRespellingTests(TransactionTestCase):
    def test_no_key_retry_amount_respelling_moves_money_once(self):
        from django.core.cache import cache

        from accounts.views import CustomerWalletTransferView

        cache.clear()
        self.addCleanup(cache.clear)
        sender = _customer("100.00")
        recipient = _customer()
        factory = APIRequestFactory()

        def _post(amount):
            req = factory.post(
                "/api/customer/wallet/transfer/",
                {"recipient_phone": recipient.phone,
                 "amount": amount}, format="json")
            req.session = {"customer_id": sender.id}
            force_authenticate(req, user=sender)
            return CustomerWalletTransferView.as_view()(req)

        resp = _post(10)
        self.assertEqual(resp.status_code, 200, resp.data)
        resp2 = _post("10.00")
        self.assertEqual(resp2.status_code, 200, resp2.data)
        self.assertTrue(resp2.data.get("duplicate"), resp2.data)
        sender.refresh_from_db()
        recipient.refresh_from_db()
        self.assertEqual(sender.wallet_balance, Decimal("90.00"))
        self.assertEqual(recipient.wallet_balance, Decimal("10.00"))
