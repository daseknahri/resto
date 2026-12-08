"""Tests for CustomerWalletTransferView (P2P wallet gifting).

The money-movement itself is covered in test_wallet_service.py.

RISK IDENTITY-1: the view reads the principal via customer_or_none(request) instead of
request.session["customer_id"], but deliberately stays AllowAny so the WALLET_P2P_ENABLED
gate still answers 403 BEFORE auth ("this feature doesn't exist" outranks "who are you")
— pinned by test_disabled_returns_403_before_anything_else below.

Note: mounting CustomerSessionAuthentication means DRF hydrates the Customer principal in
initial(), i.e. one DB lookup now happens even on the flag-disabled path (this file's
tests force-authenticate, which bypasses the authenticator, so they stay no-DB). That is
the uniform cost of the IDENTITY-1 keystone; the RESPONSE ordering is unchanged because
AllowAny lets the request reach post(), where the flag is checked first.
"""
from unittest.mock import MagicMock

from django.test import SimpleTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Customer
from accounts.views import CustomerWalletTransferView


class CustomerWalletTransferGateTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = CustomerWalletTransferView.as_view()

    def _post(self, data=None, customer_id=None):
        req = self.factory.post("/api/customer/wallet/transfer/", data or {}, format="json")
        # Mirror production: the session still carries customer_id (WalletTransferThrottle
        # keys on it) AND the auth stack hydrates the principal onto request.user.
        req.session = {"customer_id": customer_id} if customer_id is not None else {}
        if customer_id is not None:
            c = Customer(id=customer_id)
            c.save = MagicMock()
            force_authenticate(req, user=c)
        return self.view(req)

    @override_settings(WALLET_P2P_ENABLED=False)
    def test_disabled_returns_403_before_anything_else(self):
        # Even with a fully signed-in customer, the flag gate wins.
        resp = self._post({"recipient_phone": "+212600000000", "amount": "10.00"},
                          customer_id=1)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    @override_settings(WALLET_P2P_ENABLED=True)
    def test_enabled_but_unauthenticated_returns_401(self):
        resp = self._post({"recipient_phone": "+212600000000", "amount": "10.00"}, customer_id=None)
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    @override_settings(WALLET_P2P_ENABLED=True)
    def test_rate_limited_after_burst(self):
        """Per-customer transfer throttle (20/hour) returns 429 once exceeded."""
        from django.core.cache import cache
        cache.clear()  # isolate from other tests' throttle counters
        last = None
        for _ in range(21):  # 20 allowed, 21st over the limit
            last = self._post({"recipient_phone": ""}, customer_id=999)
        self.assertEqual(last.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        cache.clear()

    @override_settings(WALLET_P2P_ENABLED=True, WALLET_DEFAULT_DIAL_CODE="")
    def test_unnormalizable_phone_returns_400_before_db(self):
        # Authenticated, but a local number with no default dial code can't be resolved
        # to E.164 → rejected before any DB lookup.
        resp = self._post({"recipient_phone": "0612345678", "amount": "10.00"},
                          customer_id=1)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data.get("code"), "invalid_phone")


# ═════════════════════════════════════════════════════════════════════════════
# H-1.5 — P2P double-submit (DB-backed; appended by the security-fixes
# apply wave, 7 Dec 2026)
# ═════════════════════════════════════════════════════════════════════════════
import itertools as _itertools_h1p

import pytest as _pytest_h1p

import _dbprobe as _dbprobe_h1p

from decimal import Decimal as _DecimalH1p
from django.core.cache import cache as _cache_h1p
from django.test import TestCase as _TestCaseH1p
from django.test import override_settings as _override_h1p
from rest_framework.test import APIRequestFactory as _APIRequestFactoryH1p
from rest_framework.test import force_authenticate as _force_authenticate_h1p

from accounts.models import (
    Customer as _CustomerH1p,
    WalletTransaction as _WalletTxH1p,
)
from accounts.views import CustomerWalletTransferView as _P2PViewH1p

_DB_AVAILABLE_H1P = _dbprobe_h1p.db_available()

_phone_seq_h1p = _itertools_h1p.count(601000010)


def _uphone_h1p():
    return "+212" + str(next(_phone_seq_h1p))


@_pytest_h1p.mark.skipif(not _DB_AVAILABLE_H1P, reason="Postgres not available locally")
@_override_h1p(WALLET_P2P_ENABLED=True)
class TestP2PNoKeyIdempotency(_TestCaseH1p):
    """H-1.5: P2P double-submit without a client key moves money once."""

    def setUp(self):
        _cache_h1p.clear()
        self.addCleanup(_cache_h1p.clear)
        self.factory = _APIRequestFactoryH1p()
        self.view = _P2PViewH1p.as_view()
        self.sender = _CustomerH1p.objects.create(
            phone=_uphone_h1p(), phone_verified=True,
            wallet_balance=_DecimalH1p("100.00"),
        )
        self.recipient = _CustomerH1p.objects.create(
            phone=_uphone_h1p(), phone_verified=True,
            wallet_balance=_DecimalH1p("0.00"),
        )

    def _transfer(self, sender, recipient, amount, key=None):
        body = {"recipient_phone": recipient.phone, "amount": str(amount)}
        if key is not None:
            body["idempotency_key"] = key
        req = self.factory.post("/api/customer/wallet/transfer/", body, format="json")
        req.session = {"customer_id": sender.id}
        _force_authenticate_h1p(req, user=sender)
        return self.view(req)

    def test_double_submit_no_key_moves_money_once(self):
        r1 = self._transfer(self.sender, self.recipient, "10.00")
        self.assertEqual(r1.status_code, 200, r1.data)
        self.assertFalse(r1.data.get("duplicate"))
        r2 = self._transfer(self.sender, self.recipient, "10.00")
        self.assertEqual(r2.status_code, 200, r2.data)
        self.assertTrue(r2.data.get("duplicate"))
        self.sender.refresh_from_db()
        self.recipient.refresh_from_db()
        self.assertEqual(self.sender.wallet_balance, _DecimalH1p("90.00"))
        self.assertEqual(self.recipient.wallet_balance, _DecimalH1p("10.00"))
        self.assertEqual(
            _WalletTxH1p.objects.filter(
                customer_id=self.sender.id, type=_WalletTxH1p.Type.TRANSFER_OUT
            ).count(),
            1,
        )

    def test_distinct_client_key_moves_money_twice(self):
        self.assertEqual(
            self._transfer(self.sender, self.recipient, "10.00", key="p2p-a").status_code, 200
        )
        self.assertEqual(
            self._transfer(self.sender, self.recipient, "10.00", key="p2p-b").status_code, 200
        )
        self.sender.refresh_from_db()
        self.recipient.refresh_from_db()
        self.assertEqual(self.sender.wallet_balance, _DecimalH1p("80.00"))
        self.assertEqual(self.recipient.wallet_balance, _DecimalH1p("20.00"))

    def test_same_amount_different_target_is_not_a_replay(self):
        other = _CustomerH1p.objects.create(
            phone=_uphone_h1p(), phone_verified=True,
            wallet_balance=_DecimalH1p("0.00"),
        )
        self.assertEqual(self._transfer(self.sender, self.recipient, "10.00").status_code, 200)
        self.assertEqual(self._transfer(self.sender, other, "10.00").status_code, 200)
        self.recipient.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(self.recipient.wallet_balance, _DecimalH1p("10.00"))
        self.assertEqual(other.wallet_balance, _DecimalH1p("10.00"))
