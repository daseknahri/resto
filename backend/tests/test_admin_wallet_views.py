"""
Tests for admin wallet views:
  - AdminWalletBonusView   POST /api/admin/wallet/bonus/
  - AdminWalletVoucherView GET/POST /api/admin/wallet/vouchers/

All tests are unit-level (SimpleTestCase + mocks — no real DB).
"""
from contextlib import contextmanager
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.views import AdminWalletBonusView, AdminWalletVoucherRevokeView, AdminWalletVoucherView


@contextmanager
def _noop_atomic(*args, **kwargs):
    """Stand-in for transaction.atomic() so mock-based tests don't open a real DB
    connection (the durable voucher-idempotency mint runs inside atomic())."""
    yield


# ── Helpers ───────────────────────────────────────────────────────────────────

def _admin():
    u = MagicMock()
    u.is_authenticated = True
    u.is_superuser = True
    u.is_staff = True
    u.is_platform_admin = True
    return u


def _non_admin():
    u = MagicMock()
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    return u


# ── AdminWalletBonusView ──────────────────────────────────────────────────────

class AdminWalletBonusViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = AdminWalletBonusView.as_view()

    def _post(self, data, user=None):
        req = self.factory.post("/api/admin/wallet/bonus/", data, format="json")
        req.user = user or _admin()
        return self.view(req)

    # ── Auth ──────────────────────────────────────────────────────────────────

    def test_non_admin_returns_403(self):
        resp = self._post({"amount": "10.00", "customer_ids": [1]}, user=_non_admin())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    # ── Validation ────────────────────────────────────────────────────────────

    def test_invalid_amount_returns_400(self):
        resp = self._post({"amount": "not-a-number", "customer_ids": [1]})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_zero_amount_returns_400(self):
        resp = self._post({"amount": "0.00", "customer_ids": [1]})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_negative_amount_returns_400(self):
        resp = self._post({"amount": "-5.00", "customer_ids": [1]})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_no_target_returns_400(self):
        """Neither customer_ids nor all_customers → 400."""
        resp = self._post({"amount": "10.00"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_non_numeric_customer_ids_returns_400(self):
        """Live-hardening: a non-list / non-numeric customer_ids would raise ValueError/TypeError
        on the pk__in lookup → 500. Coerced to a clean 400 before any wallet mutation."""
        resp = self._post({"amount": "10.00", "customer_ids": "abc"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    # ── Happy path ────────────────────────────────────────────────────────────

    @patch("accounts.models.WalletTransaction.objects")
    @patch("accounts.models.Customer.objects")
    def test_specific_customer_ids_returns_200(self, mock_cust_objs, mock_tx_objs):
        # OPS-5b: values_list is called twice:
        #   1. values_list("id", flat=True)  → flat list of ids
        #   2. values_list("id", "wallet_balance") → list of (id, balance) tuples
        def _vl_se(*args, **kwargs):
            if kwargs.get("flat"):
                return [1, 2]
            return [(1, "10.00"), (2, "10.00")]
        mock_cust_objs.filter.return_value.values_list.side_effect = _vl_se
        mock_cust_objs.filter.return_value.update.return_value = 2
        # Bug 2: the server-fingerprint dedup query now runs unconditionally
        # (even with no client idempotency_key), so a clean run needs no prior rows.
        mock_tx_objs.filter.return_value.exists.return_value = False
        mock_tx_objs.bulk_create.return_value = []

        with patch("django.db.transaction.atomic"):
            resp = self._post({"amount": "10.00", "customer_ids": [1, 2], "note": "Thanks"})

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["issued_to"], 2)
        self.assertEqual(resp.data["amount"], "10.00")
        self.assertEqual(resp.data["note"], "Thanks")

    @patch("accounts.models.WalletTransaction.objects")
    @patch("accounts.models.Customer.objects")
    def test_all_customers_returns_200(self, mock_cust_objs, mock_tx_objs):
        mock_cust_objs.all.return_value = mock_cust_objs.filter.return_value
        # OPS-5b: two values_list calls — flat ids first, then (id, balance) tuples
        def _vl_se(*args, **kwargs):
            if kwargs.get("flat"):
                return [1, 2, 3]
            return [(1, "5.00"), (2, "5.00"), (3, "5.00")]
        mock_cust_objs.filter.return_value.values_list.side_effect = _vl_se
        mock_cust_objs.filter.return_value.update.return_value = 3
        # Bug 2: the server-fingerprint dedup query now runs unconditionally.
        mock_tx_objs.filter.return_value.exists.return_value = False
        mock_tx_objs.bulk_create.return_value = []

        with patch("django.db.transaction.atomic"):
            # R13 M-5: all_customers=true now requires a caller-supplied key.
            resp = self._post({"amount": "5.00", "all_customers": True,
                              "idempotency_key": "batch-all-1"})

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["issued_to"], 3)

    def test_all_customers_without_key_returns_400(self):
        """R13 M-5: all_customers=true without an idempotency_key is rejected -
        the old server fingerprint was built over the then-current customer
        set, so a retry after a new customer verified re-credited everyone."""
        resp = self._post({"amount": "5.00", "all_customers": True})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("accounts.models.WalletTransaction.objects")
    @patch("accounts.models.Customer.objects")
    def test_all_customers_retry_after_new_customer_is_duplicate(
        self, mock_cust_objs, mock_tx_objs):
        """R13 M-5: with a caller key, a retry after a new customer verifies is
        a duplicate, not a second credit to the original recipients. The
        cache mutex is cleared between the posts to simulate eviction, so
        the durable DB dedup (not the cache) must answer duplicate."""
        from django.core.cache import cache
        mock_cust_objs.filter.return_value.values_list.side_effect = [[1, 2], [1, 2, 3]]
        mock_tx_objs.filter.return_value.exists.side_effect = [False, True]
        # Heavy24 B: the payload-bound prior check reads the durable
        # rows. First post sees none; the retry sees the two original
        # rows stamped with the all_customers intent fingerprint, so
        # the grown set still answers duplicate.
        from accounts.models import WalletTransaction as _WT
        from accounts.wallet_service import payload_fingerprint as _pfp
        _fp = _pfp("bonus", Decimal("5.00"), "all")
        _rows = []
        for _cid in (1, 2):
            _r = MagicMock()
            _r.customer_id = _cid
            _r.amount = Decimal("5.00")
            _r.type = _WT.Type.BONUS
            _r.idempotency_fingerprint = _fp
            _r.idempotency_key = f"adminbonus:batch-1:{_cid}"
            _rows.append(_r)
        mock_tx_objs.filter.return_value.__iter__.side_effect = [iter([]), iter(_rows)]
        mock_tx_objs.bulk_create.return_value = []
        with patch("django.db.transaction.atomic"):
            r1 = self._post({"amount": "5.00", "all_customers": True,
                          "idempotency_key": "batch-1"})
            self.assertEqual(r1.status_code, status.HTTP_200_OK)
            self.assertFalse(r1.data.get("duplicate"))
            self.assertEqual(r1.data["issued_to"], 2)
            cache.clear()  # simulate mutex eviction between retries
            r2 = self._post({"amount": "5.00", "all_customers": True,
                          "idempotency_key": "batch-1"})
            self.assertEqual(r2.status_code, status.HTTP_200_OK)
            self.assertTrue(r2.data.get("duplicate"))
            self.assertEqual(r2.data["issued_to"], 0)

    @patch("accounts.models.WalletTransaction.objects")
    @patch("accounts.models.Customer.objects")
    def test_no_matching_customers_returns_400(self, mock_cust_objs, mock_tx_objs):
        mock_cust_objs.filter.return_value.values_list.return_value = []

        with patch("django.db.transaction.atomic"):
            resp = self._post({"amount": "10.00", "customer_ids": [999]})

        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)


# ── AdminWalletVoucherView ────────────────────────────────────────────────────

class AdminWalletVoucherViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = AdminWalletVoucherView.as_view()
        # The POST mint runs inside transaction.atomic(); with no local DB that would try
        # to open a real connection, so neutralize it for these mock-based tests.
        _p = patch("django.db.transaction.atomic", _noop_atomic)
        _p.start()
        self.addCleanup(_p.stop)

    def _get(self, user=None):
        req = self.factory.get("/api/admin/wallet/vouchers/")
        req.user = user or _admin()
        return self.view(req)

    def _post(self, data, user=None):
        req = self.factory.post("/api/admin/wallet/vouchers/", data, format="json")
        req.user = user or _admin()
        return self.view(req)

    # ── Auth ──────────────────────────────────────────────────────────────────

    def test_get_non_admin_returns_403(self):
        resp = self._get(user=_non_admin())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_post_non_admin_returns_403(self):
        resp = self._post({"amount": "20.00"}, user=_non_admin())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    # ── GET list ──────────────────────────────────────────────────────────────

    @patch("accounts.models.WalletVoucher.objects")
    def test_get_returns_list(self, mock_voucher_objs):
        v = MagicMock()
        v.id = 1
        v.code = "ABCD1234EF"
        v.amount = Decimal("20.00")
        v.note = "Welcome"
        v.is_used = False
        v.used_by = None
        v.used_at = None
        v.expires_at = None
        v.created_at = MagicMock()
        v.created_at.isoformat.return_value = "2026-01-01T00:00:00+00:00"
        mock_voucher_objs.select_related.return_value.__getitem__.return_value = [v]

        # The view does: WalletVoucher.objects.select_related("used_by")
        #   .order_by("-created_at", "-id")[:100] (R13-G3 M-8 pins the
        #   ordering) — patch the slicing on the order_by() return,
        #   which is what the view iterates.
        mock_voucher_objs.select_related.return_value.order_by.return_value.__getitem__ = lambda s, k: [v]

        resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIsInstance(resp.data, list)
        # R13 M-6: the list returns the MASKED code, never the redeemable one.
        self.assertEqual(resp.data[0]["code"], "AB******EF")
        self.assertNotIn("ABCD1234EF", str(resp.data))

    # ── POST validation ───────────────────────────────────────────────────────

    def test_post_invalid_amount_returns_400(self):
        resp = self._post({"amount": "bad"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_post_zero_amount_returns_400(self):
        resp = self._post({"amount": "0"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    # ── POST happy path ───────────────────────────────────────────────────────

    @patch("accounts.models.WalletVoucher.objects")
    @patch("accounts.models.WalletVoucher.generate_code", return_value="CODE123")
    def test_post_creates_vouchers_and_returns_201(self, mock_gen, mock_voucher_objs):
        v1 = MagicMock()
        v1.code = "CODE1"
        v2 = MagicMock()
        v2.code = "CODE2"
        mock_voucher_objs.bulk_create.return_value = [v1, v2]

        resp = self._post({"amount": "20.00", "count": 2, "note": "Promo"})

        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data["created"], 2)
        self.assertIn("codes", resp.data)
        self.assertIsInstance(resp.data["codes"], list)
        self.assertEqual(resp.data["amount"], "20.00")

    @patch("accounts.models.WalletVoucher.objects")
    @patch("accounts.models.WalletVoucher.generate_code", return_value="CODE123")
    def test_post_single_voucher_default_count(self, mock_gen, mock_voucher_objs):
        v = MagicMock()
        v.code = "SINGLE01"
        mock_voucher_objs.bulk_create.return_value = [v]

        resp = self._post({"amount": "10.00"})

        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data["created"], 1)

    @patch("accounts.models.WalletVoucher.objects")
    @patch("accounts.models.WalletVoucher.generate_code", return_value="CODE123")
    def test_post_expires_at_included_in_response(self, mock_gen, mock_voucher_objs):
        v = MagicMock()
        v.code = "EXP123"
        mock_voucher_objs.bulk_create.return_value = [v]

        resp = self._post({
            "amount": "15.00",
            "expires_days": 30,
        })

        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertIsNotNone(resp.data.get("expires_at"))

    # ── POST idempotency (platform-money guard) ───────────────────────────────

    @patch("accounts.models.VoucherBatch.objects")
    @patch("accounts.models.WalletVoucher.objects")
    @patch("accounts.models.WalletVoucher.generate_code", return_value="CODE123")
    def test_post_idempotency_key_dedupes_batch(self, mock_gen, mock_voucher_objs, mock_batch_objs):
        """A repeated POST with the same idempotency_key must NOT mint a second voucher
        batch — it replays the first result. Closes the platform-money hole where a
        network retry / double-submit duplicates a voucher batch."""
        from django.core.cache import cache
        cache.clear()
        try:
            v1, v2 = MagicMock(), MagicMock()
            v1.code, v2.code = "CODE1", "CODE2"
            mock_voucher_objs.bulk_create.return_value = [v1, v2]
            # OWNER-9: durable guard. No prior batch on the first mint; the second POST
            # replays via the warm cache before the durable layer is consulted.
            mock_batch_objs.filter.return_value.first.return_value = None

            body = {"amount": "20.00", "count": 2, "note": "Promo", "idempotency_key": "abc-123"}
            first = self._post(body)
            self.assertEqual(first.status_code, status.HTTP_201_CREATED)
            self.assertEqual(first.data["created"], 2)
            self.assertEqual(mock_voucher_objs.bulk_create.call_count, 1)
            # The durable record was claimed exactly once, under the create transaction.
            self.assertEqual(mock_batch_objs.create.call_count, 1)

            # Replay with the same key → no second bulk_create, same codes replayed.
            second = self._post(body)
            self.assertEqual(second.status_code, status.HTTP_200_OK)
            self.assertTrue(second.data.get("idempotent_replay"))
            # Heavy28-D: codes shown once at mint; replay carries none.
            self.assertEqual(second.data["codes"], [])
            self.assertTrue(second.data.get("codes_shown_once"))
            self.assertEqual(mock_voucher_objs.bulk_create.call_count, 1)  # still 1
            self.assertEqual(mock_batch_objs.create.call_count, 1)  # still 1
        finally:
            cache.clear()

    @patch("accounts.models.VoucherBatch.objects")
    @patch("accounts.models.WalletVoucher.objects")
    @patch("accounts.models.WalletVoucher.generate_code", return_value="CODE123")
    def test_post_durable_idempotency_survives_cache_eviction(self, mock_gen, mock_voucher_objs, mock_batch_objs):
        """OWNER-9: the DB — not the cache — is the authority. If the idempotency cache
        entry is EVICTED between a client's retries, the durable VoucherBatch record must
        still prevent a second mint and replay the original codes. Without the durable
        layer this retry would mint (and hand out) a second, duplicate voucher batch."""
        from django.core.cache import cache
        cache.clear()
        try:
            v1, v2 = MagicMock(), MagicMock()
            v1.code, v2.code = "CODE1", "CODE2"
            mock_voucher_objs.bulk_create.return_value = [v1, v2]

            body = {"amount": "20.00", "count": 2, "note": "Promo", "idempotency_key": "evict-1"}

            # ── First POST: no prior batch → mint + record the durable row. ──
            captured = {}

            def _capture_create(**kwargs):
                captured["result"] = kwargs.get("result")
                m = MagicMock()
                m.idempotency_key = kwargs.get("idempotency_key")
                m.result = kwargs.get("result")
                return m

            mock_batch_objs.filter.return_value.first.return_value = None
            mock_batch_objs.create.side_effect = _capture_create

            first = self._post(body)
            self.assertEqual(first.status_code, status.HTTP_201_CREATED)
            self.assertEqual(mock_voucher_objs.bulk_create.call_count, 1)
            self.assertEqual(mock_batch_objs.create.call_count, 1)

            # ── Simulate the cache being evicted between retries. ──
            cache.clear()

            # ── Second POST: cache MISSES, but the durable row now EXISTS → replay. ──
            prior = MagicMock()
            prior.result = captured["result"]
            mock_batch_objs.filter.return_value.first.return_value = prior

            second = self._post(body)
            self.assertEqual(second.status_code, status.HTTP_200_OK)
            self.assertTrue(second.data.get("idempotent_replay"))
            # Heavy28-D: codes shown once at mint; replay carries none.
            self.assertEqual(second.data["codes"], [])
            self.assertTrue(second.data.get("codes_shown_once"))
            # No second mint despite the cold cache — the durable check stopped it.
            self.assertEqual(mock_voucher_objs.bulk_create.call_count, 1)
            self.assertEqual(mock_batch_objs.create.call_count, 1)
        finally:
            cache.clear()

    @patch("accounts.models.WalletVoucher.objects")
    @patch("accounts.models.WalletVoucher.generate_code", return_value="CODE123")
    def test_post_without_idempotency_key_still_creates_each_time(self, mock_gen, mock_voucher_objs):
        """No idempotency_key → unchanged behavior (every POST creates a batch)."""
        from django.core.cache import cache
        cache.clear()
        try:
            v = MagicMock()
            v.code = "SOLO"
            mock_voucher_objs.bulk_create.return_value = [v]
            r1 = self._post({"amount": "5.00"})
            r2 = self._post({"amount": "5.00"})
            self.assertEqual(r1.status_code, status.HTTP_201_CREATED)
            self.assertEqual(r2.status_code, status.HTTP_201_CREATED)
            self.assertEqual(mock_voucher_objs.bulk_create.call_count, 2)
        finally:
            cache.clear()


# ═════════════════════════════════════════════════════════════════════════════
# H-1 + H-2 — server idempotency fingerprint + fund-tenant cap (DB-backed;
# appended by the security-fixes apply wave, 7 Dec 2026)
# ═════════════════════════════════════════════════════════════════════════════
import itertools as _itertools_h1

import pytest as _pytest_h1

import _dbprobe as _dbprobe_h1

from decimal import Decimal as _DecimalH1
from django.core.cache import cache as _cache_h1
from django.test import SimpleTestCase as _SimpleTestCaseH1
from django.test import TransactionTestCase as _TransactionTestCaseH1
from rest_framework.test import APIClient as _APIClientH1

from accounts.models import (
    Customer as _CustomerH1,
    DeliveryJob as _DeliveryJobH1,
    DriverPayout as _DriverPayoutH1,
    TenantFloatTransaction as _FloatTxH1,
    User as _UserH1,
    WalletTransaction as _WalletTxH1,
)
from sales.models import AdminAuditLog as _AdminAuditLogH1
from tenancy.models import Plan as _PlanH1
from tenancy.models import Tenant as _TenantH1

_DB_AVAILABLE_H1 = _dbprobe_h1.db_available()

_phone_seq_h1 = _itertools_h1.count(600800010)


def _uphone_h1():
    return "+212" + str(next(_phone_seq_h1))




# ── R13 M-6: voucher codes are masked outside the create response ───────


class VoucherCodeMaskTests(SimpleTestCase):
    """The mask helper itself: first/last 2 chars survive, the middle does not."""

    def test_ten_char_code_masked(self):
        from accounts.views import _mask_voucher_code
        self.assertEqual(_mask_voucher_code("ABCD1234EF"), "AB******EF")

    def test_short_code_fully_masked(self):
        from accounts.views import _mask_voucher_code
        self.assertEqual(_mask_voucher_code("ABC"), "***")
        self.assertEqual(_mask_voucher_code(""), "")

    def test_masked_form_never_equals_real_code(self):
        from accounts.views import _mask_voucher_code
        code = "ZX9QW7K2MN"
        masked = _mask_voucher_code(code)
        self.assertNotEqual(masked, code)
        self.assertNotIn(code[2:8], masked)


class AdminWalletVoucherRevokeViewTests(SimpleTestCase):
    """R13 M-6: revoke must not leak the bearer code in its response or audit row."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = AdminWalletVoucherRevokeView.as_view()

    def _post(self, voucher_id, user=None):
        req = self.factory.post(
            f"/api/admin/wallet/vouchers/{voucher_id}/revoke/", {}, format="json"
        )
        req.user = user or _admin()
        return self.view(req, voucher_id=voucher_id)

    def _voucher(self, voucher_id=7, code="ABCD1234EF", is_used=False, is_revoked=False):
        v = MagicMock()
        v.id = voucher_id
        v.code = code
        v.amount = Decimal("20.00")
        v.is_used = is_used
        v.is_revoked = is_revoked
        return v

    @patch("sales.audit.log_admin_action")
    @patch("accounts.models.WalletVoucher.objects")
    def test_revoke_masks_code_in_response_and_audit(self, mock_objs, mock_log):
        mock_objs.get.return_value = self._voucher()
        resp = self._post(7)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["code"], "AB******EF")
        self.assertNotIn("ABCD1234EF", str(resp.data))
        mock_log.assert_called_once()
        _, kwargs = mock_log.call_args
        self.assertEqual(kwargs["target_repr"], "voucher:7")
        self.assertNotIn("ABCD1234EF", str(kwargs))

    @patch("accounts.models.WalletVoucher.objects")
    def test_revoke_missing_returns_404(self, mock_objs):
        from accounts.models import WalletVoucher
        mock_objs.get.side_effect = WalletVoucher.DoesNotExist
        resp = self._post(999)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    @patch("accounts.models.WalletVoucher.objects")
    def test_revoke_used_returns_409(self, mock_objs):
        mock_objs.get.return_value = self._voucher(is_used=True)
        resp = self._post(7)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)

    @patch("accounts.models.WalletVoucher.objects")
    def test_revoke_already_revoked_returns_409(self, mock_objs):
        mock_objs.get.return_value = self._voucher(is_revoked=True)
        resp = self._post(7)
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)

class ServerIdempotencyFingerprintTests(_SimpleTestCaseH1):
    """H-1 unit pins for server_idempotency_fingerprint (S1)."""

    def test_fingerprint_is_stable_across_retries(self):
        from accounts.wallet_service import server_idempotency_fingerprint

        k1 = server_idempotency_fingerprint("adminfund:3", 7, 3, "50.00")
        k2 = server_idempotency_fingerprint("adminfund:3", 7, 3, "50.00")
        self.assertEqual(k1, k2)
        self.assertTrue(k1.startswith("adminfund:3:fp:"))
        self.assertEqual(len(k1.split(":fp:")[1]), 32)

    def test_fingerprint_differs_on_amount(self):
        from accounts.wallet_service import server_idempotency_fingerprint

        k1 = server_idempotency_fingerprint("adminfund:3", 7, 3, "50.00")
        k2 = server_idempotency_fingerprint("adminfund:3", 7, 3, "51.00")
        self.assertNotEqual(k1, k2)

    def test_fingerprint_differs_on_target(self):
        from accounts.wallet_service import server_idempotency_fingerprint

        k1 = server_idempotency_fingerprint("adminfund:3", 7, 3, "50.00")
        k2 = server_idempotency_fingerprint("adminfund:4", 7, 4, "50.00")
        self.assertNotEqual(k1, k2)


@_pytest_h1.mark.skipif(not _DB_AVAILABLE_H1, reason="Postgres not available locally")
class _H1H2AdminBase(_TransactionTestCaseH1):
    """Platform-admin APIClient + tenant rows + verified customers.

    The tenant rows NEED real schemas: credit_tenant_float saves the Tenant
    row, and a Tenant.save() on a schema-less row triggers create_schema
    inside the request's atomic block (AddIndexConcurrently cannot run in a
    transaction). Schemas are built once per subclass in setUpClass (same
    pattern as _MoneyRailDBBase); _fixture_teardown is overridden because
    the stock TRUNCATE cannot run while a tenant schema exists.
    """

    SCHEMA = "h1"
    SCHEMA_B = "h1_b"
    PLAN_CODE = "h1-plan"

    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from django.db import connection as _conn_h1

        with _conn_h1.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{cls.SCHEMA}" CASCADE')
            cur.execute(f'DROP SCHEMA IF EXISTS "{cls.SCHEMA_B}" CASCADE')
        _TenantH1.objects.filter(schema_name__in=[cls.SCHEMA, cls.SCHEMA_B]).delete()
        _PlanH1.objects.filter(code=cls.PLAN_CODE).delete()
        cls._plan = _PlanH1.objects.create(name="H1 plan", code=cls.PLAN_CODE)
        tenant = _TenantH1(
            schema_name=cls.SCHEMA, name="H1", slug="h1", plan=cls._plan
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant
        tenant_b = _TenantH1(
            schema_name=cls.SCHEMA_B, name="H1 B", slug="h1-b", plan=cls._plan
        )
        tenant_b.auto_create_schema = False
        tenant_b.save()
        tenant_b.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_b_row = tenant_b

    @classmethod
    def tearDownClass(cls):
        try:
            from django.db import connection as _conn_h1

            with _conn_h1.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{cls.SCHEMA}" CASCADE')
                cur.execute(f'DROP SCHEMA IF EXISTS "{cls.SCHEMA_B}" CASCADE')
            cls.tenant_row.delete()
            cls.tenant_b_row.delete()
            _PlanH1.objects.filter(code=cls.PLAN_CODE).delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        _cache_h1.clear()
        # TransactionTestCase: no per-test rollback — clean the previous
        # test's public-schema rows (children first for FKs) and reset the
        # tenant floats so each test starts from zero. Raw SQL, NOT
        # QuerySet.delete(): the ORM collector follows FKs into tenant-app
        # tables (menu_waitercall.acknowledged_by) that do not exist in the
        # public schema and raises UndefinedTable.
        # Shared reset (chunk-pollution fix): hand-listed DELETE subsets
        # missed FK children left by earlier files (CustomerOrderRef,
        # DriverPayout, ...) and failed in other chunk orders.
        from tests._isolation import reset_public_schema_state

        reset_public_schema_state()
        _TenantH1.objects.filter(
            pk__in=[type(self).tenant_row.pk, type(self).tenant_b_row.pk]
        ).update(float_balance=0)
        self.admin = _UserH1.objects.create_user(
            username="admin_h1",
            password="testpass123",
            is_superuser=True,
            is_staff=True,
            role=_UserH1.Roles.PLATFORM_SUPERADMIN,
        )
        self.tenant = type(self).tenant_row
        self.tenant_b = type(self).tenant_b_row
        self.client = _APIClientH1(SERVER_NAME="localhost")
        self.client.force_authenticate(user=self.admin)

    def _customer(self, balance="0.00", verified=True):
        return _CustomerH1.objects.create(
            phone=_uphone_h1(), phone_verified=verified,
            wallet_balance=_DecimalH1(balance),
        )

    def _fund(self, tenant_id, amount, reference="RCPT-1", key=None):
        body = {"tenant_id": tenant_id, "amount": str(amount), "reference": reference}
        if key is not None:
            body["idempotency_key"] = key
        return self.client.post("/api/admin/wallet/fund-tenant/", body, format="json")


@_pytest_h1.mark.skipif(not _DB_AVAILABLE_H1, reason="Postgres not available locally")
class TestAdminFundTenantNoKeyIdempotency(_H1H2AdminBase):
    """H-1.2: double-submit without a client key funds the float once."""

    def test_double_submit_no_key_moves_money_once(self):
        r1 = self._fund(self.tenant.id, "50.00")
        self.assertEqual(r1.status_code, 200, r1.content[:400])
        self.assertFalse(r1.data.get("duplicate"))
        r2 = self._fund(self.tenant.id, "50.00")
        self.assertEqual(r2.status_code, 200, r2.content[:400])
        self.assertTrue(r2.data.get("duplicate"))
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.float_balance, _DecimalH1("50.00"))
        self.assertEqual(
            _FloatTxH1.objects.filter(tenant_id=self.tenant.id).count(), 1
        )

    def test_distinct_client_key_moves_money_twice(self):
        self.assertEqual(self._fund(self.tenant.id, "50.00", key="k-a").status_code, 200)
        self.assertEqual(self._fund(self.tenant.id, "50.00", key="k-b").status_code, 200)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.float_balance, _DecimalH1("100.00"))
        self.assertEqual(
            _FloatTxH1.objects.filter(tenant_id=self.tenant.id).count(), 2
        )

    def test_same_amount_different_target_is_not_a_replay(self):
        self.assertEqual(self._fund(self.tenant.id, "50.00").status_code, 200)
        self.assertEqual(self._fund(self.tenant_b.id, "50.00").status_code, 200)
        self.tenant.refresh_from_db()
        self.tenant_b.refresh_from_db()
        self.assertEqual(self.tenant.float_balance, _DecimalH1("50.00"))
        self.assertEqual(self.tenant_b.float_balance, _DecimalH1("50.00"))


@_pytest_h1.mark.skipif(not _DB_AVAILABLE_H1, reason="Postgres not available locally")
class TestAdminFundTenantCap(_H1H2AdminBase):
    """H-2: 100,000 cap + mandatory reference on fund-tenant."""

    def test_amount_over_cap_rejected(self):
        r = self._fund(self.tenant.id, "100000.01")
        self.assertEqual(r.status_code, 400)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.float_balance, _DecimalH1("0.00"))
        self.assertEqual(
            _FloatTxH1.objects.filter(tenant_id=self.tenant.id).count(), 0
        )

    def test_amount_at_cap_accepted(self):
        r = self._fund(self.tenant.id, "100000", key="cap-ok")
        self.assertEqual(r.status_code, 200, r.content[:400])
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.float_balance, _DecimalH1("100000"))

    def test_missing_reference_rejected(self):
        body = {"tenant_id": self.tenant.id, "amount": "50.00"}
        r = self.client.post("/api/admin/wallet/fund-tenant/", body, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(
            _FloatTxH1.objects.filter(tenant_id=self.tenant.id).count(), 0
        )

    def test_empty_reference_rejected(self):
        r = self._fund(self.tenant.id, "50.00", reference="   ")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(
            _FloatTxH1.objects.filter(tenant_id=self.tenant.id).count(), 0
        )

    def test_fund_still_audit_logged(self):
        r = self._fund(self.tenant.id, "50.00", key="audit-1")
        self.assertEqual(r.status_code, 200, r.content[:400])
        self.assertTrue(
            _AdminAuditLogH1.objects.filter(
                action=_AdminAuditLogH1.Actions.TENANT_FLOAT_FUNDED
            ).exists()
        )


@_pytest_h1.mark.skipif(not _DB_AVAILABLE_H1, reason="Postgres not available locally")
class TestAdminCreditNoKeyIdempotency(_H1H2AdminBase):
    """H-1.3: double-submit without a client key credits once."""

    def _credit(self, customer_id, amount, key=None):
        body = {"amount": str(amount), "note": "H1 test"}
        if key is not None:
            body["idempotency_key"] = key
        return self.client.post(
            f"/api/admin/customers/{customer_id}/credit/", body, format="json"
        )

    def test_double_submit_no_key_moves_money_once(self):
        cust = self._customer()
        r1 = self._credit(cust.id, "25.00")
        self.assertEqual(r1.status_code, 200, r1.content[:400])
        self.assertFalse(r1.data.get("duplicate"))
        r2 = self._credit(cust.id, "25.00")
        self.assertEqual(r2.status_code, 200, r2.content[:400])
        self.assertTrue(r2.data.get("duplicate"))
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, _DecimalH1("25.00"))
        self.assertEqual(
            _WalletTxH1.objects.filter(
                customer_id=cust.id, type=_WalletTxH1.Type.ADJUSTMENT
            ).count(),
            1,
        )

    def test_distinct_client_key_moves_money_twice(self):
        cust = self._customer()
        self.assertEqual(self._credit(cust.id, "25.00", key="c-a").status_code, 200)
        self.assertEqual(self._credit(cust.id, "25.00", key="c-b").status_code, 200)
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, _DecimalH1("50.00"))

    def test_same_amount_different_target_is_not_a_replay(self):
        c1 = self._customer()
        c2 = self._customer()
        self.assertEqual(self._credit(c1.id, "25.00").status_code, 200)
        self.assertEqual(self._credit(c2.id, "25.00").status_code, 200)
        c1.refresh_from_db()
        c2.refresh_from_db()
        self.assertEqual(c1.wallet_balance, _DecimalH1("25.00"))
        self.assertEqual(c2.wallet_balance, _DecimalH1("25.00"))


@_pytest_h1.mark.skipif(not _DB_AVAILABLE_H1, reason="Postgres not available locally")
class TestDriverPayoutNoKeyIdempotency(_H1H2AdminBase):
    """H-1.4: double-submit without a client key records one payout."""

    def _driver(self):
        driver = _CustomerH1.objects.create(
            phone=_uphone_h1(), phone_verified=True,
            wallet_balance=_DecimalH1("500.00"),
            is_driver=True, driver_approved=True,
        )
        # The same test may mint two drivers — the (tenant, order_number)
        # pair is unique, so key the job to the driver row.
        _DeliveryJobH1.objects.create(
            tenant_id=self.tenant.id, order_number=f"ORD-DRV-H1-{driver.id}",
            driver=driver, status=_DeliveryJobH1.Status.DELIVERED,
            driver_payout=_DecimalH1("200.00"),
        )
        return driver

    def _payout(self, driver_id, amount, key=None, reference="SETTLE-1"):
        body = {"amount": str(amount), "method": "cash", "reference": reference}
        if key is not None:
            body["idempotency_key"] = key
        return self.client.post(
            f"/api/admin/drivers/{driver_id}/payout/", body, format="json"
        )

    def test_double_submit_no_key_moves_money_once(self):
        driver = self._driver()
        r1 = self._payout(driver.id, "100.00")
        self.assertEqual(r1.status_code, 200, r1.content[:400])
        self.assertFalse(r1.data.get("duplicate"))
        r2 = self._payout(driver.id, "100.00")
        self.assertEqual(r2.status_code, 200, r2.content[:400])
        self.assertTrue(r2.data.get("duplicate"))
        driver.refresh_from_db()
        self.assertEqual(driver.wallet_balance, _DecimalH1("400.00"))
        self.assertEqual(_DriverPayoutH1.objects.filter(driver_id=driver.id).count(), 1)

    def test_distinct_client_key_moves_money_twice(self):
        driver = self._driver()
        self.assertEqual(self._payout(driver.id, "50.00", key="p-a").status_code, 200)
        self.assertEqual(self._payout(driver.id, "50.00", key="p-b").status_code, 200)
        self.assertEqual(_DriverPayoutH1.objects.filter(driver_id=driver.id).count(), 2)

    def test_same_amount_different_target_is_not_a_replay(self):
        d1 = self._driver()
        d2 = self._driver()
        self.assertEqual(self._payout(d1.id, "50.00").status_code, 200)
        self.assertEqual(self._payout(d2.id, "50.00").status_code, 200)
        self.assertEqual(_DriverPayoutH1.objects.filter(driver_id=d1.id).count(), 1)
        self.assertEqual(_DriverPayoutH1.objects.filter(driver_id=d2.id).count(), 1)
