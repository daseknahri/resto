"""Kepoli next142 Track C: driver/payout/P1.

Residual lead verified on base (next141 C): the
padded stored profile timezone was belted in
openstate.tenant_timezone, but compute_statement
still strip()-coerced it into the live bucket zone
(and stamped the stripped tz_name), so the statement
month bucketed in a zone that reads unconfigured
everywhere else. Plain write shape only now;
garbage/padded reads the platform fallback (settings
zone, else UTC), sound zones and the blank/invalid
fallback pin kept. The frozen tip_amount line column
stays a migration eye decision. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase


def _tz_name(timezone_value):
    from menu import commission_statement

    order_model = MagicMock()
    order_model.Source.MARKETPLACE = "marketplace"
    profile = (
        None if timezone_value is None else
        SimpleNamespace(timezone=timezone_value))
    with patch.object(
            commission_statement, "_order_model",
            return_value=order_model):
        result = commission_statement.compute_statement(
            profile, 2026, 12)
    return result["tz_name"]


class Next142CStatementTimezoneTests(SimpleTestCase):
    def test_padded_timezone_reads_unconfigured(self):
        fallback = _tz_name(None)
        for tz in (" Africa/Casablanca ",
                   "Africa/Casablanca ",
                   " Africa/Casablanca",
                   "\tAfrica/Casablanca\n",
                   "Europe/Paris "):
            with self.subTest(tz=repr(tz)):
                self.assertEqual(_tz_name(tz), fallback)

    def test_sound_and_fallback_pins_kept(self):
        self.assertEqual(
            _tz_name("Africa/Casablanca"),
            "Africa/Casablanca")
        self.assertEqual(
            _tz_name("Europe/Paris"), "Europe/Paris")
        fallback = _tz_name(None)
        for tz in ("", "   ", "Nope/Zone", 123,
                   ["Africa/Casablanca"]):
            with self.subTest(tz=repr(tz)):
                self.assertEqual(_tz_name(tz), fallback)
