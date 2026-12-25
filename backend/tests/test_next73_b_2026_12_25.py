"""Kepoli next73 Track B: shared-wallet _cfg stored-config plain-text.

Fresh (next72 B residual: shared-wallet _cfg stored-settings
lane): _cfg parsed settings money caps with Decimal(str(...)),
so respelled config text (underscore 2_000, exponent 2e3,
Arabic-Indic/fullwidth digits) silently became the top-up /
balance cap, and NaN/Infinity config passed through --
a NaN max-balance cap compares False against every top-up, so
the cap never binds. Plain decimal text only for string
config; respelled/non-finite config falls back to the
coded default. Numbers/Decimal/plain unchanged. Wallet OFF
(both licence flags stay off; this only hardens the reader).
"""
from decimal import Decimal

from django.test import SimpleTestCase, override_settings

NAME = "SHARED_WALLET_MAX_BALANCE_MAD"
RESPELLED = ("2_000", "2000.0_0", "2e3", "2E3",
             "\u0662\u0660\u0660\u0660",
             "\uff12\uff10\uff10\uff10")


class Next73BTests(SimpleTestCase):
    def test_respelled_or_nonfinite_cfg_falls_back_to_default(self):
        from accounts.shared_wallet import _cfg

        for raw in RESPELLED + ("nan", "NaN", "inf", "-inf",
                                "Infinity", True, False):
            with self.subTest(raw=raw):
                with override_settings(**{NAME: raw}):
                    self.assertEqual(
                        _cfg(NAME, "5000"), Decimal("5000"))

    def test_plain_cfg_still_passes(self):
        from accounts.shared_wallet import _cfg

        for raw, expected in (("2500.00", "2500.00"),
                              (" 2500 ", "2500"),
                              (2500, "2500"),
                              (2500.5, "2500.5"),
                              (Decimal("2500"), "2500")):
            with self.subTest(raw=raw):
                with override_settings(**{NAME: raw}):
                    self.assertEqual(
                        _cfg(NAME, "5000"), Decimal(expected))
        # Existing pins unchanged: junk / missing -> default.
        with override_settings(**{NAME: "abc"}):
            self.assertEqual(_cfg(NAME, "5000"), Decimal("5000"))
        with override_settings(**{NAME: None}):
            self.assertEqual(_cfg(NAME, "5000"), Decimal("5000"))
