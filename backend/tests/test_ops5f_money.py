"""OPS-5f Money-path hardening — Contract Tests

Scouts OPS-5e (test_ops5e_money.py) and closes the two gaps it left:

  A. OwnerWalletChargeView (menu/views.py) — owner-charge cap + throttle:
       1. throttle_classes wires OwnerWalletChargeThrottle (scope owner_wallet_charge).
       2. The instant (sub-threshold, token-only-consent) path caps the COUNT of
          charges per (customer, pay-token): the (N+1)th rapid charge is refused (429)
          and never debits.
       3. The same path caps the CUMULATIVE amount per (customer, pay-token): a charge
          that would push the running total over the ceiling is refused before any debit.
       4. A single legitimate sub-threshold charge still goes through (no regression).

  B. transfer_between_customers (accounts/wallet_service.py) — P2P replay IDENTITY
     assertion (OPS-5e added it to the other ledger helpers but missed this one):
       5. A replay whose existing out-tx belongs to a DIFFERENT sender is refused.
       6. A same-sender retry still returns the existing (out_tx, in_tx) pair.

House style: SimpleTestCase + MagicMock, no real DB.
"""
from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory


class _RecordingAtomic:
    """Stand-in for transaction.atomic() that records whether the block ran.

    Same pattern as test_owner_wallet_charge.py (R13 M-3): SimpleTestCase
    forbids real DB access, so the instant-charge velocity reservation must
    never open a real transaction.
    """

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


class _FakeVelocityRow:
    """In-memory stand-in for one InstantChargeVelocity row (R13 M-3)."""

    def __init__(self):
        from datetime import timedelta

        from django.utils import timezone

        self.count = 0
        self.total = Decimal("0")
        self.expires_at = timezone.now() + timedelta(seconds=300)

    def save(self, *args, **kwargs):
        return None


class _FakeVelocityQuerySet:
    """Minimal QuerySet stand-in: .first() for the release lookup, .delete()
    for the expired-bucket prune."""

    def __init__(self, row=None):
        self._row = row

    def first(self):
        return self._row

    def delete(self):
        return (0, {})


class _FakeVelocityManager:
    """Per-(customer, token-digest) bucket store standing in for
    InstantChargeVelocity.objects (R13 M-3). Buckets are keyed so a fresh QR
    scan gets an independent bucket, exactly like the DB-backed cap: the
    independent-buckets test depends on this."""

    def __init__(self):
        self._buckets = {}

    def filter(self, customer_id=None, token_digest=None, **kwargs):
        if token_digest is not None:
            return _FakeVelocityQuerySet(
                self._buckets.get((customer_id, token_digest))
            )
        return _FakeVelocityQuerySet()

    def select_for_update(self):
        return self

    def get_or_create(self, customer_id=None, token_digest=None, defaults=None, **kwargs):
        key = (customer_id, token_digest)
        row = self._buckets.get(key)
        if row is None:
            row = _FakeVelocityRow()
            self._buckets[key] = row
            return row, True
        return row, False

    def get(self, customer_id=None, token_digest=None, **kwargs):
        return self._buckets[(customer_id, token_digest)]


def _patch_velocity_cap(testcase):
    """R13 M-3 (gate fixup): the instant-charge velocity cap is DB-backed
    now, so mock InstantChargeVelocity + transaction.atomic in setUp and the
    SimpleTestCase tests never touch the DB. Same pattern as
    test_owner_wallet_charge.py, but with per-token buckets."""
    atomic = patch("django.db.transaction.atomic", _RecordingAtomic())
    atomic.start()
    testcase.addCleanup(atomic.stop)
    vel = patch("accounts.models.InstantChargeVelocity")
    mock_vel = vel.start()
    mock_vel.objects = _FakeVelocityManager()
    testcase.addCleanup(vel.stop)


# ═════════════════════════════════════════════════════════════════════════════
# A. OwnerWalletChargeView — instant-charge velocity / amount cap + throttle
# ═════════════════════════════════════════════════════════════════════════════

class OwnerWalletChargeThrottleWiringTests(SimpleTestCase):
    """The view must declare the dedicated owner-charge throttle (scope owner_wallet_charge)."""

    def test_view_has_throttle(self):
        from menu.views import OwnerWalletChargeView
        from accounts.throttles import OwnerWalletChargeThrottle
        self.assertIn(OwnerWalletChargeThrottle, OwnerWalletChargeView.throttle_classes)

    def test_throttle_scope_is_owner_wallet_charge(self):
        from accounts.throttles import OwnerWalletChargeThrottle
        self.assertEqual(OwnerWalletChargeThrottle.scope, "owner_wallet_charge")


class OwnerWalletChargeInstantCapTests(SimpleTestCase):
    """The instant sub-threshold path (consent = pay-token only) must be capped per
    (customer, pay-token) so one scan can't be turned into an unbounded debit stream."""

    def setUp(self):
        self.factory = APIRequestFactory()
        from menu.views import OwnerWalletChargeView
        self.view_cls = OwnerWalletChargeView
        self.view = OwnerWalletChargeView.as_view()
        # H-6: the view checks Customer for suspension — mock it so these
        # SimpleTestCase tests never touch the DB (not suspended). The view
        # imports Customer LOCALLY inside post(), so the patch target is
        # accounts.models.Customer (menu.views.Customer does not exist).
        self._cust_patcher = patch("accounts.models.Customer")
        mock_cust = self._cust_patcher.start()
        mock_cust.objects.filter.return_value.exists.return_value = False
        self.addCleanup(self._cust_patcher.stop)
        # R13 M-3 (gate fixup): the instant-charge velocity cap is
        # DB-backed now - mock it (per-token buckets) + transaction.atomic
        # so these SimpleTestCase tests never touch the DB.
        _patch_velocity_cap(self)

    def _owner(self, tenant_id=1):
        from accounts.models import User
        u = MagicMock()
        u.is_authenticated = True
        u.is_superuser = False
        u.is_platform_admin = False
        u.tenant_id = tenant_id
        u.role = User.Roles.TENANT_OWNER
        u.Roles = User.Roles
        u.effective_perm_manage_orders.return_value = True
        return u

    def _token(self, cid=5):
        # Mirror CustomerWalletPayTokenView exactly. Django's signing embeds a 1-second
        # timestamp, so two mints for the same cid in the same second are byte-identical
        # (a single scan). A refreshed QR (≥1 s later) yields a distinct token — see
        # _fresh_token below for a deterministic "later scan".
        from django.core import signing
        from accounts.views import _WALLET_PAY_SALT
        return signing.dumps({"cid": cid}, salt=_WALLET_PAY_SALT)

    def _fresh_token(self, cid=5, at=2_000_000_000):
        """A pay-token minted at a fixed (different) wall-clock second — models the
        customer refreshing their QR, which produces a distinct token string."""
        from django.core import signing
        from accounts.views import _WALLET_PAY_SALT
        with patch("time.time", return_value=at):
            return signing.dumps({"cid": cid}, salt=_WALLET_PAY_SALT)

    def _charge(self, token, amount, *, balance_after="90.00"):
        """Fire one instant charge. Throttling is disabled so we isolate the cap; the
        above-threshold approval branch is avoided by keeping amount under the (mocked)
        threshold. debit_wallet is stubbed so no DB is touched on the success path."""
        tx = SimpleNamespace(balance_after=balance_after)
        req = self.factory.post(
            "/api/owner/wallet/charge/",
            {"token": token, "amount": amount},
            format="json",
        )
        req.user = self._owner()
        req.tenant = SimpleNamespace(id=1, schema_name="acme", name="Acme")
        # High threshold so every amount we use stays on the INSTANT path; PlatformConfig
        # lookup is neutralised to the env fallback path inside the view.
        with (
            patch.object(self.view_cls, "throttle_classes", []),
            patch("accounts.models.PlatformConfig.get_solo", side_effect=Exception("no DB")),
            patch("django.conf.settings.WALLET_CHARGE_APPROVAL_THRESHOLD", "10000", create=True),  # create-true-ok: WALLET_CHARGE_APPROVAL_THRESHOLD is an OPTIONAL Django setting (env-fallback default in the view); not defined on settings by default, so create=True is required to patch it.
            patch("accounts.wallet_service.debit_wallet", return_value=tx) as mock_debit,
        ):
            resp = self.view(req)
        return resp, mock_debit

    def test_count_cap_blocks_the_nth_rapid_charge(self):
        """After INSTANT_CHARGE_MAX_COUNT successful instant charges on one pay-token,
        the next one is refused (429) and never reaches debit_wallet."""
        from django.core.cache import cache
        cache.clear()
        token = self._token()
        n = self.view_cls.INSTANT_CHARGE_MAX_COUNT
        # Small amounts so the COUNT ceiling trips before the cumulative-amount ceiling.
        per = (self.view_cls.INSTANT_CHARGE_MAX_TOTAL / (n + 2)).quantize(Decimal("0.01"))
        for i in range(n):
            resp, mock_debit = self._charge(token, str(per))
            self.assertEqual(resp.status_code, status.HTTP_200_OK, f"charge {i} should pass")
            mock_debit.assert_called_once()
        # The (N+1)th charge is over the count cap → refused before any debit.
        resp, mock_debit = self._charge(token, str(per))
        self.assertEqual(resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(resp.data["code"], "instant_cap")
        mock_debit.assert_not_called()
        cache.clear()

    def test_amount_cap_blocks_charge_over_cumulative_ceiling(self):
        """A charge that would push the running total over INSTANT_CHARGE_MAX_TOTAL is
        refused before any money moves, even when under the count cap."""
        from django.core.cache import cache
        cache.clear()
        token = self._token()
        # First charge: just under the total ceiling. Second: small but tips it over.
        near = (self.view_cls.INSTANT_CHARGE_MAX_TOTAL - Decimal("1.00")).quantize(Decimal("0.01"))
        resp, mock_debit = self._charge(token, str(near))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mock_debit.assert_called_once()
        resp, mock_debit = self._charge(token, "5.00")  # near + 5 > ceiling
        self.assertEqual(resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(resp.data["code"], "instant_cap")
        mock_debit.assert_not_called()
        cache.clear()

    def test_single_legit_charge_still_works(self):
        """The legitimate single-charge flow is unaffected by the cap."""
        from django.core.cache import cache
        cache.clear()
        resp, mock_debit = self._charge(self._token(), "5.00", balance_after="95.00")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "charged")
        self.assertEqual(resp.data["amount"], "5.00")
        mock_debit.assert_called_once()
        cache.clear()

    def test_separate_paytokens_have_independent_buckets(self):
        """The cap is per (customer, pay-token): a fresh QR scan resets the ceiling, so
        the cap can't permanently lock out a present, willing customer."""
        from django.core.cache import cache
        cache.clear()
        n = self.view_cls.INSTANT_CHARGE_MAX_COUNT
        per = (self.view_cls.INSTANT_CHARGE_MAX_TOTAL / (n + 2)).quantize(Decimal("0.01"))
        tok_a = self._token()
        for _ in range(n):
            self._charge(tok_a, str(per))
        # tok_a is now exhausted …
        resp, _ = self._charge(tok_a, str(per))
        self.assertEqual(resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        # … but a brand-new token (refreshed QR, distinct timestamp) charges fine.
        tok_b = self._fresh_token()
        self.assertNotEqual(tok_a, tok_b)  # a real refresh is a different token string
        resp, mock_debit = self._charge(tok_b, str(per))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mock_debit.assert_called_once()
        cache.clear()


# ═════════════════════════════════════════════════════════════════════════════
# B. transfer_between_customers — P2P idempotency-replay IDENTITY assertion
# ═════════════════════════════════════════════════════════════════════════════

class P2PTransferReplayAssertionTests(SimpleTestCase):
    """OPS-5e hardened credit/debit/float/transfer_to_customer against caller-supplied
    idempotency-key collisions but missed this P2P helper. A replay whose existing
    out-tx belongs to a DIFFERENT sender is an attack, not a retry — refuse it. A
    same-sender retry still replays the original (out_tx, in_tx).

    The helper is wrapped in @transaction.atomic; neutralise the atomic context so
    these unit tests never touch a DB (the assertion / early return happens inside the
    atomic block but before any query)."""

    def setUp(self):
        self._atomic = patch("django.db.transaction.Atomic.__enter__", return_value=None)
        self._atomic_exit = patch("django.db.transaction.Atomic.__exit__", return_value=False)
        self._atomic.start()
        self._atomic_exit.start()

    def tearDown(self):
        self._atomic.stop()
        self._atomic_exit.stop()

    def test_replay_rejects_different_sender_key_collision(self):
        from accounts import wallet_service
        from accounts.wallet_service import transfer_between_customers, WalletError
        # Existing out-tx belongs to customer 999, but the caller claims sender 5.
        other = SimpleNamespace(id=1, customer_id=999, amount=Decimal("20.00"))
        with patch.object(wallet_service, "_find_idempotent", return_value=other):
            with self.assertRaises(WalletError):
                transfer_between_customers(5, 8, "20", idempotency_key="attacker-key")

    def test_replay_allows_same_sender_retry(self):
        from accounts import wallet_service
        from accounts.wallet_service import transfer_between_customers
        # Original out-tx for sender 5; the in-tx mirror is looked up by "<key>:in".
        out = SimpleNamespace(id=1, customer_id=5, amount=Decimal("20.00"), type="transfer_out")
        in_tx = SimpleNamespace(id=2, customer_id=8, amount=Decimal("20.00"), type="transfer_in")
        wt = MagicMock()
        wt.Type.TRANSFER_OUT = "transfer_out"  # harden24 integrator: unmock the enum
        wt.objects.filter.return_value.first.return_value = in_tx
        with patch.object(wallet_service, "_find_idempotent", return_value=out), \
                patch.object(wallet_service, "WalletTransaction", wt):
            ret_out, ret_in = transfer_between_customers(5, 8, "20", idempotency_key="legit-key")
        self.assertIs(ret_out, out)
        self.assertIs(ret_in, in_tx)

    def test_replay_asserts_identity_only_not_amount(self):
        """Heavy24 B supersedes identity-only: payload-bound replay
        REFUSES a same-sender replay whose amount differs (key reuse
        for a different transfer), instead of honouring it."""
        from accounts import wallet_service
        from accounts.wallet_service import transfer_between_customers, WalletError
        # requested 20, but the stored out-tx is 7 — same sender, yet
        # the payload differs, so the replay is refused.
        out = SimpleNamespace(id=3, customer_id=5, amount=Decimal("7.00"), type="transfer_out",
                              idempotency_fingerprint="")
        wt = MagicMock()
        wt.Type.TRANSFER_OUT = "transfer_out"  # harden24 integrator: unmock the enum
        wt.objects.filter.return_value.first.return_value = None
        with patch.object(wallet_service, "_find_idempotent", return_value=out), \
                patch.object(wallet_service, "WalletTransaction", wt):
            with self.assertRaises(WalletError):
                transfer_between_customers(5, 8, "20", idempotency_key="legit-key")


# ═════════════════════════════════════════════════════════════════════════════
# R7-10 — instant wallet charge: validate → debit → apply must not race.
# The pre-debit validation reads the bill unlocked; a cash payment landing
# between validation and the bill apply used to over-collect silently. The
# instant path now re-validates under the order row lock and reverses the debit
# (idempotent refund keyed on the tx) when the bill no longer has room.
# ═════════════════════════════════════════════════════════════════════════════

class OwnerWalletChargeInstantRecheckTests(SimpleTestCase):
    """Race between the unlocked validation and the bill apply."""

    def setUp(self):
        self.factory = APIRequestFactory()
        from menu.views import OwnerWalletChargeView

        self.view_cls = OwnerWalletChargeView
        self.view = OwnerWalletChargeView.as_view()
        # H-6: the view checks Customer for suspension — mock it so these
        # SimpleTestCase tests never touch the DB (not suspended). The view
        # imports Customer LOCALLY inside post(), so the patch target is
        # accounts.models.Customer (menu.views.Customer does not exist).
        self._cust_patcher = patch("accounts.models.Customer")
        mock_cust = self._cust_patcher.start()
        mock_cust.objects.filter.return_value.exists.return_value = False
        self.addCleanup(self._cust_patcher.stop)
        # R13 M-3 (gate fixup): the instant-charge velocity cap is
        # DB-backed now - mock it (per-token buckets) + transaction.atomic
        # so these SimpleTestCase tests never touch the DB.
        _patch_velocity_cap(self)

    def _owner(self, tenant_id=1):
        from accounts.models import User

        u = MagicMock()
        u.is_authenticated = True
        u.is_superuser = False
        u.is_platform_admin = False
        u.tenant_id = tenant_id
        u.role = User.Roles.TENANT_OWNER
        u.Roles = User.Roles
        u.effective_perm_manage_orders.return_value = True
        return u

    def _token(self, cid=5):
        from django.core import signing
        from accounts.views import _WALLET_PAY_SALT

        return signing.dumps({"cid": cid}, salt=_WALLET_PAY_SALT)

    def _charge(self, token, amount, order_number, *, recheck, credit_side_effect=None):
        """Fire one instant charge with order_number. The validator is stubbed:
        pre-debit it passes (None); the locked re-check returns `recheck`
        (None = bill still has room, a 409 Response = a payment landed first).
        """
        from django.core.cache import cache
        from rest_framework.response import Response

        cache.clear()
        tx = SimpleNamespace(id=77, balance_after="40.00")
        req = self.factory.post(
            "/api/owner/wallet/charge/",
            {"token": token, "amount": amount, "order_number": order_number},
            format="json",
        )
        req.user = self._owner()
        req.tenant = SimpleNamespace(id=1, schema_name="acme", name="Acme")
        overpay_resp = Response(
            {
                "detail": "Amount exceeds the outstanding balance 40.00.",
                "code": "overpay",
                "outstanding": "40.00",
                "total": "100.00",
            },
            status=status.HTTP_409_CONFLICT,
        )
        if recheck == "overpay":
            recheck_value = overpay_resp
        elif recheck == "unreadable":
            recheck_value = Response(
                {
                    "detail": "Could not read the outstanding balance — try again.",
                    "code": "order_unreadable",
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        else:
            recheck_value = None
        with (
            patch.object(self.view_cls, "throttle_classes", []),
            patch("accounts.models.PlatformConfig.get_solo", side_effect=Exception("no DB")),
            patch("django.conf.settings.WALLET_CHARGE_APPROVAL_THRESHOLD", "10000", create=True),  # create-true-ok: WALLET_CHARGE_APPROVAL_THRESHOLD is an OPTIONAL Django setting (env-fallback default in the view); not defined on settings by default, so create=True is required to patch it.
            patch("accounts.wallet_service.debit_wallet", return_value=tx) as mock_debit,
            patch("accounts.wallet_service.credit_wallet") as mock_credit,
            patch("menu.views._validate_wallet_charge_order", side_effect=[None, recheck_value]) as mock_validate,
            patch("menu.views.transaction") as mock_tx,
            patch("menu.views.Order"),
            patch("menu.views.OrderPayment") as mock_op,
            patch("menu.views._settle_order_if_wallet_covers") as mock_settle,
        ):
            mock_tx.atomic.return_value.__enter__ = MagicMock(return_value=None)
            mock_tx.atomic.return_value.__exit__ = MagicMock(return_value=False)
            if credit_side_effect is not None:
                mock_credit.side_effect = credit_side_effect
            resp = self.view(req)
        cache.clear()
        return resp, mock_debit, mock_credit, mock_validate, mock_op, mock_settle

    def test_race_reverses_debit_and_returns_409(self):
        """Tab 100; charge 60 validated; a cash payment of 60 commits before the
        apply — the locked re-check 409s, the debit is reversed, and nothing is
        applied to the bill."""
        resp, mock_debit, mock_credit, mock_validate, mock_op, mock_settle = self._charge(
            self._token(), "60.00", "ORD-1", recheck="overpay"
        )
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "overpay")
        mock_debit.assert_called_once()
        # Reversal: same amount back, REFUND, idempotent key on the tx, same order.
        mock_credit.assert_called_once()
        self.assertEqual(mock_credit.call_args.args, (5, Decimal("60.00")))
        from accounts.models import WalletTransaction

        self.assertEqual(
            mock_credit.call_args.kwargs["tx_type"], WalletTransaction.Type.REFUND
        )
        self.assertEqual(
            mock_credit.call_args.kwargs["idempotency_key"],
            "ownercharge:acme:reversal:77",
        )
        self.assertEqual(mock_credit.call_args.kwargs["reference"], "ORD-1")
        self.assertEqual(mock_credit.call_args.kwargs["tenant_id"], 1)
        self.assertFalse(mock_credit.call_args.kwargs["require_verified"])
        # Nothing applied to the bill.
        mock_op.objects.create.assert_not_called()
        mock_settle.assert_not_called()
        # The validator ran twice: unlocked pre-debit, then locked re-check.
        self.assertEqual(mock_validate.call_count, 2)
        self.assertIn("order", mock_validate.call_args_list[1].kwargs)
        self.assertIsNotNone(mock_validate.call_args_list[1].kwargs["order"])

    def test_no_race_applies_charge_and_never_reverses(self):
        """Happy path: the re-check passes, the ledger row + counter bump land,
        and no reversal is issued."""
        resp, mock_debit, mock_credit, mock_validate, mock_op, mock_settle = self._charge(
            self._token(), "60.00", "ORD-1", recheck=None
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "charged")
        mock_debit.assert_called_once()
        mock_credit.assert_not_called()
        mock_op.objects.create.assert_called_once()
        mock_settle.assert_called_once_with("ORD-1", tenant_id=1)

    def test_reversal_failure_still_returns_409(self):
        """If the reversal itself fails, the 409 is still returned (the debit
        stands and is logged for manual reconciliation — it must never be
        silently applied to a bill with no room)."""
        resp, _debit, mock_credit, _validate, mock_op, mock_settle = self._charge(
            self._token(), "60.00", "ORD-1", recheck="overpay",
            credit_side_effect=Exception("wallet down"),
        )
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "overpay")
        mock_credit.assert_called_once()
        mock_op.objects.create.assert_not_called()
        mock_settle.assert_not_called()

    def test_recheck_unreadable_reverses_debit_and_returns_503(self):
        """R9-13: the locked re-check cannot compute the outstanding (read
        error) -> the debit is reversed (exactly one ownercharge reversal),
        503 order_unreadable, nothing applied to the bill. The pre-debit
        validation stays fail-open (strict is only set on the recheck)."""
        resp, mock_debit, mock_credit, mock_validate, mock_op, mock_settle = self._charge(
            self._token(), "60.00", "ORD-1", recheck="unreadable"
        )
        self.assertEqual(resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(resp.data["code"], "order_unreadable")
        mock_debit.assert_called_once()
        mock_credit.assert_called_once()
        self.assertEqual(mock_credit.call_args.args, (5, Decimal("60.00")))
        self.assertEqual(
            mock_credit.call_args.kwargs["idempotency_key"],
            "ownercharge:acme:reversal:77",
        )
        mock_op.objects.create.assert_not_called()
        mock_settle.assert_not_called()
        self.assertEqual(mock_validate.call_count, 2)
        # Fail-open pre-debit, fail-closed recheck: strict only on the 2nd call.
        self.assertFalse(mock_validate.call_args_list[0].kwargs.get("strict", False))
        self.assertTrue(mock_validate.call_args_list[1].kwargs.get("strict", False))
