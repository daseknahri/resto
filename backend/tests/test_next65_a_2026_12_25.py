"""Kepoli next65 Track A: trial-days env plain-text strictness.

Fresh: _trial_days_from_env parsed with int(str(...)), so a
respelled env value -- underscore (9_0), Arabic-Indic or
fullwidth digits -- silently granted a trial length never
typed in plain form (up to the 90-day clamp), while a plain
typo correctly fell back to the 14-day default. Plain ASCII
digit text only (optional sign, clamp 1..90 unchanged);
anything respelled is a typo and defaults. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next65ATests(TransactionTestCase):
    def test_respelled_trial_days_default(self):
        from sales.billing import _trial_days_from_env

        for bad in ("9_0", "3_0", "\u0669\u0660", "\uff19\uff10",
                    "30\n5", "0x1e", "3e1"):
            with self.subTest(value=bad):
                self.assertEqual(_trial_days_from_env(bad), 14)

    def test_plain_trial_days_unchanged(self):
        from sales.billing import _trial_days_from_env

        self.assertEqual(_trial_days_from_env("30"), 30)
        self.assertEqual(_trial_days_from_env(" 30 "), 30)
        self.assertEqual(_trial_days_from_env("+30"), 30)
        self.assertEqual(_trial_days_from_env("0"), 1)
        self.assertEqual(_trial_days_from_env("-5"), 1)
        self.assertEqual(_trial_days_from_env("365"), 90)
        self.assertEqual(_trial_days_from_env(""), 14)
        self.assertEqual(_trial_days_from_env(None), 14)
        self.assertEqual(_trial_days_from_env("fourteen"), 14)

    def test_non_text_trial_days_default(self):
        from sales.billing import _trial_days_from_env

        for bad in (True, 30.0, ["30"], {"d": 30}):
            with self.subTest(value=bad):
                self.assertEqual(_trial_days_from_env(bad), 14)
        self.assertEqual(_trial_days_from_env(30), 30)
