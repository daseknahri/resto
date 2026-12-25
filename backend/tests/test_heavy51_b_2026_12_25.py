"""Heavy51 B money/idempotency: next72-residual stored/cfg lanes.

Fresh vs heavy50 integrate fb8dd312 (next72 tiering sellable
stored-price / idempotency int-coord fingerprint / driver_service
stored-money lanes NOT duplicated -- not in base, integrator
merges next72-integrate). Disjoint residuals named there:

1. cash_service ``_row_money`` (FIFO oldest-outstanding read):
   ``Decimal(str(value))`` coerced respelled stored text --
   Arabic-Indic/fullwidth digits, underscore, exponent, ".5"/"10."
   shorthand and sub-cent "10.005" -- into held COD cash that
   clears/ages hand-ins, at an amount never typed in plain form.
2. shared_wallet ``_cfg`` (top-up min/max, max-balance limits,
   wallet OFF incl. legacy): same coercion on env/settings text,
   and "NaN"/"Infinity" parsed without error, so every limit
   comparison was False and the caps silently did not apply.
3. ride_service ``_dec`` (fare config read): same coercion priced
   a ride from respelled/sub-cent fare text.
4. DeliveryZone.compute_fee stored fee_tiers read belt:
   ``float()`` coerced respelled fee/km_up_to text, bool tiers
   (True -> 1), inf/nan fees and sub-cent fees into the fee
   charged at admin job creation; write-side _validate_fee_tiers
   already refuses all of these (heavy44/48, next68).

House rule: plain-decimal text only, regex
``[+-]?[0-9]+(\\.[0-9]+)?`` after strip, cent-exact for money;
respelled reads as 0 / the flagged default / a skipped tier,
never a silent coerce or round. Plain text (incl. trailing-zero
"10.500"), JSON numbers, Decimal and None unchanged.
"""
import math
from decimal import Decimal

from django.test import SimpleTestCase, override_settings

# Arabic-Indic "10", fullwidth "10", underscore, exponent,
# shorthand, sub-cent -- all Decimal()/float()-parseable respellings.
RESPELLED = (
    "\u0661\u0660", "\uff11\uff10", "1_0", "1e1", ".5", "10.",
    "+.5", "10.005", " 1_0 ",
)
PLAIN_BAD = ("NaN", "Infinity", "-Infinity", "inf")


class CashRowMoneyTests(SimpleTestCase):
    def test_respelled_cash_row_money_reads_zero(self):
        from accounts.cash_service import _row_money

        for bad in RESPELLED + PLAIN_BAD:
            with self.subTest(value=bad):
                self.assertEqual(_row_money(bad), Decimal("0.00"))

    def test_plain_cash_row_money_still_passes(self):
        from accounts.cash_service import _row_money

        self.assertEqual(_row_money("10.50"), Decimal("10.50"))
        self.assertEqual(_row_money(" 10.500 "), Decimal("10.500"))
        self.assertEqual(_row_money(Decimal("10.50")), Decimal("10.50"))
        self.assertEqual(_row_money(10), Decimal("10"))
        self.assertEqual(_row_money("-10"), Decimal("0.00"))
        self.assertEqual(_row_money(True), Decimal("0.00"))
        self.assertEqual(_row_money(None), Decimal("0.00"))


class SharedWalletCfgTests(SimpleTestCase):
    def test_respelled_shared_wallet_cfg_falls_back_to_default(self):
        from accounts.shared_wallet import _cfg

        for bad in RESPELLED + PLAIN_BAD:
            with self.subTest(value=bad):
                with override_settings(SHARED_WALLET_TOPUP_MAX_MAD=bad):
                    self.assertEqual(
                        _cfg("SHARED_WALLET_TOPUP_MAX_MAD", "2000"),
                        Decimal("2000"))
        for bad in (float("nan"), float("inf"), Decimal("NaN"),
                    Decimal("Infinity"), True, ["10"]):
            with self.subTest(value=repr(bad)):
                with override_settings(SHARED_WALLET_TOPUP_MAX_MAD=bad):
                    self.assertEqual(
                        _cfg("SHARED_WALLET_TOPUP_MAX_MAD", "2000"),
                        Decimal("2000"))

    def test_plain_shared_wallet_cfg_still_passes(self):
        from accounts.shared_wallet import _cfg

        with override_settings(SHARED_WALLET_TOPUP_MAX_MAD="1500.50"):
            self.assertEqual(
                _cfg("SHARED_WALLET_TOPUP_MAX_MAD", "2000"),
                Decimal("1500.50"))
        with override_settings(SHARED_WALLET_TOPUP_MAX_MAD=1500):
            self.assertEqual(
                _cfg("SHARED_WALLET_TOPUP_MAX_MAD", "2000"),
                Decimal("1500"))


class RideDecTests(SimpleTestCase):
    def test_respelled_ride_fare_config_reads_zero(self):
        from accounts.ride_service import _dec

        for bad in RESPELLED + PLAIN_BAD:
            with self.subTest(value=bad):
                self.assertEqual(_dec(bad), Decimal("0"))

    def test_plain_ride_fare_config_still_passes(self):
        from accounts.ride_service import _dec

        self.assertEqual(_dec("3.50"), Decimal("3.50"))
        self.assertEqual(_dec(Decimal("3.50")), Decimal("3.50"))
        self.assertEqual(_dec(3), Decimal("3"))
        self.assertEqual(_dec("-3.50"), Decimal("0"))
        self.assertEqual(_dec(True), Decimal("0"))
        self.assertEqual(_dec(None), Decimal("0"))


class FeeTiersReadBeltTests(SimpleTestCase):
    def _zone(self, fee_tiers):
        from accounts.models import DeliveryZone

        zone = DeliveryZone.__new__(DeliveryZone)
        zone.fee_tiers = fee_tiers
        return zone

    def test_respelled_fee_tier_skipped_for_next_valid(self):
        for bad in RESPELLED + PLAIN_BAD:
            with self.subTest(fee=bad):
                zone = self._zone([
                    {"km_up_to": 5, "fee": bad},
                    {"km_up_to": None, "fee": 30},
                ])
                self.assertEqual(zone.compute_fee(3.0), 30.0)

    def test_respelled_km_and_nonfinite_bool_tiers_skipped(self):
        for bad_km, dist in (("\u0665", 3.0), ("5_0", 3.0),
                             ("5e0", 3.0), (".5", 0.3), ("5.", 3.0),
                             (True, 0.5), (float("inf"), 3.0),
                             (float("nan"), 3.0)):
            with self.subTest(km_up_to=repr(bad_km)):
                zone = self._zone([
                    {"km_up_to": bad_km, "fee": 10},
                    {"km_up_to": None, "fee": 30},
                ])
                self.assertEqual(zone.compute_fee(dist), 30.0)
        for bad_fee in (True, float("inf"), float("nan"), 10.005):
            with self.subTest(fee=repr(bad_fee)):
                zone = self._zone([
                    {"km_up_to": 5, "fee": bad_fee},
                    {"km_up_to": None, "fee": 30},
                ])
                self.assertEqual(zone.compute_fee(3.0), 30.0)
        self.assertTrue(math.isfinite(
            self._zone([{"km_up_to": None, "fee": "10"}]).compute_fee(1.0)))

    def test_plain_fee_tiers_still_pass(self):
        zone = self._zone([
            {"km_up_to": "2.555", "fee": "10.50"},
            {"km_up_to": None, "fee": 30},
        ])
        self.assertEqual(zone.compute_fee(2.0), 10.5)
        self.assertEqual(zone.compute_fee(9.0), 30.0)
        zone = self._zone([{"km_up_to": 5, "fee": 10}])
        self.assertEqual(zone.compute_fee(5.0), 10.0)
        self.assertEqual(zone.compute_fee(6.0), 0.0)
