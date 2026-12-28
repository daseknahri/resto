"""Kepoli next94 Track C: cash-topup received_at / settle belt.

Residual (next93 C): record_cash_topup received_at unchecked at
the service -- a non-view caller's string/naive/date/None reached
the DateTimeField (DB error or silent naive-as-UTC), and a
future-dated receipt (cash "received" tomorrow) was accepted at
both doors. Fresh same service: settle_up_to was only belted
after the idempotency-replay return and tenant lock, so garbage
settle text on a replay was silently ignored. Aware, non-future
datetime + belted settle_up_to at entry now, before any
lookup/movement. settle_up_to clamp above the unsettled/wallet
amount verified as documented min() design (docstring + settle
leg warnings) -- kept. Wallet OFF.
"""
from datetime import date, datetime, timedelta, timezone as dt_tz

from django.test import TransactionTestCase
from django.utils import timezone

from accounts.wallet_service import WalletError, record_cash_topup


class Next94CCashTopupReceivedAtTests(TransactionTestCase):
    def _call(self, **over):
        kwargs = dict(
            admin_user_id=1, tenant_id=2, customer_id=3,
            amount="100.00", receipt_reference="CASH-1",
            received_at=timezone.now(), note="ok",
            idempotency_key="cashtopup:2:3:k1")
        kwargs.update(over)
        return record_cash_topup(**kwargs)

    def test_garbage_received_at_refused_at_entry(self):
        for value in (None, "2026-12-07T14:30:00Z", 123, True,
                      date(2026, 12, 7),
                      datetime(2026, 12, 7, 14, 30),
                      ["2026-12-07"]):
            with self.subTest(value=repr(value)):
                with self.assertRaises(WalletError):
                    self._call(received_at=value)

    def test_future_received_at_refused(self):
        with self.assertRaises(WalletError):
            self._call(received_at=timezone.now()
                       + timedelta(days=1))

    def test_garbage_settle_up_to_refused_before_lookup(self):
        for value in ("1_0", "1e2", "10.005", True, ["10"], "-5"):
            with self.subTest(value=repr(value)):
                with self.assertRaises(WalletError):
                    self._call(settle_up_to=value)

    def test_fitting_proceeds_past_belts(self):
        # Fitting values pass the entry belts and reach the
        # tenant lookup, which fails here (no such tenant in
        # the throwaway DB) -- never a WalletError belt.
        for over in ({}, {"settle_up_to": "50.00"},
                     {"settle_up_to": 0},
                     {"received_at": datetime(
                         2026, 12, 7, 14, 30, tzinfo=dt_tz.utc)}):
            with self.subTest(over=repr(over)):
                with self.assertRaises(Exception) as ctx:
                    self._call(**over)
                self.assertNotIsInstance(ctx.exception, WalletError)
