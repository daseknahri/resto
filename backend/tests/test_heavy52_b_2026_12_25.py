"""Heavy52 B money/idempotency: heavy51-B residual stored/cfg lanes.

Fresh vs heavy51 integrate 342a8d2e (next73 delivery_pricing /
shared_wallet _cfg / cash _row_money lanes NOT touched -- not in
base, integrator merges next73-integrate). Disjoint residuals
named in heavy51-B:

1. menu tax/fiscal ``_dec`` (VAT rates/gross, fiscal snapshot
   money): ``Decimal(str(...))`` coerced respelled stored text
   -- Arabic-Indic/fullwidth, underscore, exponent, ".5"/"10."
   shorthand -- into the TVA breakout / printed facture. Fiscal
   ``_dec`` also read True as 1 and let NaN/Infinity through to
   ``quantize`` (crash / nonsense receipt). Plain-text only;
   sub-cent plain text KEEPS (rates/gross are not cent money).
2. guest_cod cfg readers ``_profile_decimal`` / ``_profile_int``
   (guest/trusted COD caps + thresholds): same coercion on
   profile config text -- a respelled/sub-cent cap, a respelled
   or truncating-float threshold -- silently moved the guard.
   Respelled reads as the flagged default.
3. commission_statement ``_capture_status``: respelled/sub-cent/
   bool captured/amount text read as fully accrued commission
   on the owner statement. Respelled reads as 0.
4. table_session ``_money`` (session bill/paid/balance reads):
   respelled stored text coerced, True read as 1.00, sub-cent
   string HALF_UP-rounded, NaN exploded in quantize. Respelled
   reads as 0.00.

House rule: plain-decimal text only, regex
``[+-]?[0-9]+(\\.[0-9]+)?`` after strip, cent-exact for money
strings (tax/fiscal rates/gross excepted: sub-cent keeps);
plain text incl. trailing-zero "10.500", JSON numbers, Decimal
and None unchanged.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

RESPELLED = (
    "\u0661\u0660", "\uff11\uff10", "1_0", "1e1", ".5", "10.",
    "+.5", " 1_0 ",
)
SUBCENT = ("10.005",)
PLAIN_BAD = ("NaN", "Infinity", "-Infinity", "inf")


class TaxFiscalDecTests(SimpleTestCase):
    def test_respelled_tax_dec_reads_zero_subcent_keeps(self):
        from menu.tax import _dec

        for bad in RESPELLED + PLAIN_BAD:
            with self.subTest(value=bad):
                self.assertEqual(_dec(bad), Decimal(0))
        for bad in (True, float("nan"), float("inf"),
                    Decimal("NaN"), ["10"]):
            with self.subTest(value=repr(bad)):
                self.assertEqual(_dec(bad), Decimal(0))
        # Rates/gross: plain sub-cent text keeps, never cent-refused.
        self.assertEqual(_dec("10.005"), Decimal("10.005"))
        self.assertEqual(_dec(" 10.500 "), Decimal("10.500"))
        self.assertEqual(_dec(Decimal("10.005")), Decimal("10.005"))
        self.assertEqual(_dec(10), Decimal(10))
        self.assertEqual(_dec(None), Decimal(0))

    def test_respelled_fiscal_dec_and_money_read_zero(self):
        from menu.fiscal import _dec, _money

        for bad in RESPELLED + PLAIN_BAD:
            with self.subTest(value=bad):
                self.assertEqual(_dec(bad), Decimal(0))
                self.assertEqual(_money(bad), "0.00")
        for bad in (True, float("nan"), float("inf"),
                    Decimal("Infinity"), ["10"]):
            with self.subTest(value=repr(bad)):
                self.assertEqual(_dec(bad), Decimal(0))
                self.assertEqual(_money(bad), "0.00")
        self.assertEqual(_dec("10.005"), Decimal("10.005"))
        self.assertEqual(_money("10.505"), "10.51")
        self.assertEqual(_money(Decimal("10.50")), "10.50")
        self.assertEqual(_money(None), "0.00")


class GuestCodCfgTests(SimpleTestCase):
    def test_respelled_profile_decimal_falls_back_to_default(self):
        from menu.guest_cod import _profile_decimal

        for bad in RESPELLED + SUBCENT + PLAIN_BAD:
            with self.subTest(value=bad):
                profile = SimpleNamespace(guest_cod_max_total=bad)
                self.assertEqual(
                    _profile_decimal(
                        profile, "guest_cod_max_total", "300"),
                    Decimal("300"))
        for bad in (True, float("nan"), float("inf"),
                    Decimal("NaN"), ["300"]):
            with self.subTest(value=repr(bad)):
                profile = SimpleNamespace(guest_cod_max_total=bad)
                self.assertEqual(
                    _profile_decimal(
                        profile, "guest_cod_max_total", "300"),
                    Decimal("300"))

    def test_plain_profile_decimal_still_passes(self):
        from menu.guest_cod import _profile_decimal

        for value, expected in (("250.50", "250.50"),
                                (" 250.500 ", "250.500"),
                                (Decimal("250.50"), "250.50"),
                                (250, "250"), (250.5, "250.5"),
                                ("0", "0")):
            with self.subTest(value=repr(value)):
                profile = SimpleNamespace(guest_cod_max_total=value)
                self.assertEqual(
                    _profile_decimal(
                        profile, "guest_cod_max_total", "300"),
                    Decimal(expected))
        self.assertEqual(
            _profile_decimal(SimpleNamespace(),
                             "guest_cod_max_total", "300"),
            Decimal("300"))

    def test_respelled_profile_int_falls_back_to_default(self):
        from menu.guest_cod import _profile_int

        for bad in ("\u0661\u0660", "\uff11\uff10", "1_0", "1e1",
                    "10.0", ".5", "NaN", "inf"):
            with self.subTest(value=bad):
                profile = SimpleNamespace(
                    guest_cod_no_show_block_threshold=bad)
                self.assertEqual(
                    _profile_int(
                        profile,
                        "guest_cod_no_show_block_threshold", 3), 3)
        for bad in (True, 3.9, float("nan"), float("inf"),
                    Decimal("3.5"), ["3"], None):
            with self.subTest(value=repr(bad)):
                profile = SimpleNamespace(
                    guest_cod_no_show_block_threshold=bad)
                self.assertEqual(
                    _profile_int(
                        profile,
                        "guest_cod_no_show_block_threshold", 3), 3)

    def test_plain_profile_int_still_passes(self):
        from menu.guest_cod import _profile_int

        for value in ("10", " 10 ", 10, 10.0, Decimal("10"), 0):
            with self.subTest(value=repr(value)):
                profile = SimpleNamespace(
                    guest_cod_no_show_block_threshold=value)
                self.assertEqual(
                    _profile_int(
                        profile,
                        "guest_cod_no_show_block_threshold", 3),
                    int(value))


class CommissionCaptureStatusTests(SimpleTestCase):
    def test_respelled_capture_reads_zero(self):
        from menu.commission_statement import _capture_status

        for bad in RESPELLED + SUBCENT + PLAIN_BAD:
            with self.subTest(captured=bad):
                self.assertEqual(_capture_status(bad, "10"), "pending")
            with self.subTest(amount=bad):
                self.assertEqual(_capture_status("10", bad), "pending")
        self.assertEqual(_capture_status(True, True), "reversed")
        self.assertEqual(
            _capture_status("10.005", "10.005"), "reversed")

    def test_plain_capture_still_passes(self):
        from menu.commission_statement import _capture_status

        self.assertEqual(_capture_status("10.50", "10.50"), "captured")
        self.assertEqual(_capture_status("5", "10"), "partial")
        self.assertEqual(_capture_status(0, 0), "reversed")
        self.assertEqual(_capture_status(None, "10"), "pending")
        self.assertEqual(
            _capture_status(Decimal("10.50"), Decimal("10.50")),
            "captured")
        self.assertEqual(_capture_status(10, 10), "captured")


class TableSessionMoneyTests(SimpleTestCase):
    def test_respelled_table_money_reads_zero(self):
        from menu.table_session_service import _money

        for bad in RESPELLED + SUBCENT + PLAIN_BAD:
            with self.subTest(value=bad):
                self.assertEqual(_money(bad), Decimal("0.00"))
        for bad in (True, float("nan"), float("inf"),
                    Decimal("NaN"), ["10"]):
            with self.subTest(value=repr(bad)):
                self.assertEqual(_money(bad), Decimal("0.00"))

    def test_plain_table_money_still_passes(self):
        from menu.table_session_service import _money

        self.assertEqual(_money("10.50"), Decimal("10.50"))
        self.assertEqual(_money(" 10.500 "), Decimal("10.50"))
        self.assertEqual(_money(Decimal("10.505")), Decimal("10.51"))
        self.assertEqual(_money(10), Decimal("10.00"))
        self.assertEqual(_money(10.5), Decimal("10.50"))
        self.assertEqual(_money("-10"), Decimal("-10.00"))
        self.assertEqual(_money(None), Decimal("0.00"))
        self.assertEqual(_money(""), Decimal("0.00"))
