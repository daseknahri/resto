"""Kepoli heavy35 Track D: unicode-digit phone/tenant boundaries.

Arabic-Indic decimal digits (Moroccan Arabic keyboards) are digits
to Python (isdigit / regex \\d) but a different string from the
ASCII spelling of the same number, so every phone key built with
isdigit()/\\D split one person into two buckets: guest-COD
per-phone cap/blocklist, Order/Customer phone_digits search and
order lookup, NotificationLog recipient hash (erase/export miss).
Superscript digits are isdigit() but not \\d, so a superscript
phone was stored verbatim in NotificationLog / scrubbed text,
and int() on a superscript reference crashed public menu filters.
Canonicalise decimal digits to ASCII at the matching-key lanes;
refuse garbage tenant ids at the two carried wallet residuals.
Wallet OFF; nothing enabled.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.db import models as dj_models
from django.test import SimpleTestCase, TransactionTestCase

# 0612345678 / +212612345678 in Arabic-Indic digits.
AR_LOCAL = "٠٦١٢٣٤٥٦٧٨"
AR_INTL = "+٢١٢٦١٢٣٤٥٦٧٨"
SUPER = "⁰⁶¹²³⁴⁵⁶⁷⁸"


class PhoneKeyCanonicalTests(SimpleTestCase):
    def test_guest_cod_key_and_validity_canonical(self):
        from menu.guest_cod import phone_digits, valid_guest_phone

        self.assertEqual(phone_digits(AR_LOCAL), "612345678")
        self.assertEqual(phone_digits(AR_INTL), "612345678")
        self.assertTrue(valid_guest_phone(AR_LOCAL))
        self.assertFalse(valid_guest_phone(SUPER))
        self.assertEqual(phone_digits("0612345678"), "612345678")

    def test_stored_phone_digits_canonical(self):
        from accounts.models import Customer
        from menu.signals import compute_phone_digits

        order = SimpleNamespace(customer_phone=AR_LOCAL,
                                customer_phone_digits="")
        compute_phone_digits(None, order)
        self.assertEqual(order.customer_phone_digits, "612345678")

        cust = Customer(phone=AR_LOCAL)
        with mock.patch.object(dj_models.Model, "save",
                               lambda self, *a, **k: None):
            cust.save()
        self.assertEqual(cust.phone_digits, "612345678")

    def test_notification_hash_mask_scrub_canonical(self):
        from accounts.notifications import (
            mask_recipient, recipient_hash_for, scrub_pii_text)

        self.assertEqual(recipient_hash_for(AR_LOCAL),
                         recipient_hash_for("0612345678"))
        stored, hashed = mask_recipient(AR_LOCAL)
        self.assertEqual(stored, "***78")
        self.assertEqual(hashed, recipient_hash_for("0612345678"))
        # Superscript phone must never be stored verbatim.
        stored_super, _ = mask_recipient(SUPER)
        self.assertNotIn(SUPER, stored_super)
        self.assertTrue(stored_super.startswith("***"))
        scrubbed = scrub_pii_text(f"call {SUPER} or {AR_LOCAL} now")
        self.assertNotIn(SUPER, scrubbed)
        self.assertNotIn(AR_LOCAL, scrubbed)
        self.assertIn("***78", scrubbed)

    def test_sms_recipient_canonical_and_bounded(self):
        from menu.sms import _mask_phone, _normalize_phone

        self.assertEqual(_normalize_phone(AR_INTL), "+212612345678")
        self.assertEqual(_normalize_phone("+212 612-345-678"),
                         "+212612345678")
        self.assertEqual(_normalize_phone("+" + "2" * 20), "")
        self.assertEqual(_normalize_phone("+212+612345678"), "")
        self.assertEqual(_normalize_phone(SUPER), "")
        self.assertEqual(_mask_phone(AR_LOCAL), "******5678")

    def test_reference_filter_unicode_and_huge_no_crash(self):
        from menu.views import _filter_by_reference

        calls = []

        class QS:
            def filter(self, **kw):
                calls.append(kw)
                return self

        for raw in ("\xb2", "\u0664\u0662", "9" * 30):
            with self.subTest(raw=raw):
                calls.clear()
                _filter_by_reference(QS(), raw, id_field="category_id",
                                     slug_field="category__slug")
                self.assertEqual(calls, [{"category__slug": raw}])
        calls.clear()
        # Heavy36 union pin flip: ids are BigAutoField, so a clean
        # ASCII bigint reference (2147483648) reads as an id, not a
        # slug (next55-B _reference_id); garbage above still slugs.
        calls.clear()
        _filter_by_reference(QS(), "2147483648", id_field="category_id",
                             slug_field="category__slug")
        self.assertEqual(calls, [{"category_id": 2147483648}])
        calls.clear()
        _filter_by_reference(QS(), "42", id_field="category_id",
                             slug_field="category__slug")
        self.assertEqual(calls, [{"category_id": 42}])


class WalletTenantResidualTests(TransactionTestCase):
    def test_adjust_void_comp_garbage_tenant_refused_before_noop(self):
        from accounts.wallet_service import (
            WalletError, adjust_marketplace_commission_after_void_comp)

        order = SimpleNamespace(commission_amount=Decimal("10"),
                                commission_captured=Decimal("0"))
        for tenant in (Decimal("7.9"), "x", True, 0, -1, 2 ** 31):
            with self.subTest(tenant=tenant):
                with self.assertRaises(WalletError):
                    adjust_marketplace_commission_after_void_comp(
                        order, tenant_id=tenant,
                        old_commission_amount=Decimal("10"),
                        item_id=1, kind="void")
        # Clean / digit-string tenant, never captured: still no-op.
        # Heavy36 union pin flip: None tenant is the documented
        # no-op (next54-C; callers pass request tenant id or None),
        # garbage still refuses above.
        self.assertIsNone(adjust_marketplace_commission_after_void_comp(
            order, tenant_id=None, old_commission_amount=Decimal("10"),
            item_id=1, kind="void"))
        self.assertIsNone(adjust_marketplace_commission_after_void_comp(
            order, tenant_id="7", old_commission_amount=Decimal("10"),
            item_id=1, kind="void"))

    def test_settlement_sums_tenant_boundary(self):
        from accounts.wallet_service import WalletError, _settlement_sums

        for tenant in (Decimal("7.9"), "x", True, 0, -1, 2 ** 31, None):
            with self.subTest(tenant=tenant):
                with self.assertRaises(WalletError):
                    _settlement_sums(tenant)
        settled, reversed_so_far = _settlement_sums("7")
        self.assertEqual((settled, reversed_so_far),
                         (Decimal("0.00"), Decimal("0.00")))
