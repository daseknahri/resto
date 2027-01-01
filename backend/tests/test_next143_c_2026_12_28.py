"""Kepoli next143 Track C: driver/payout/P1.

Residual lead verified on base (next142 C): the padded
stored profile timezone reads unconfigured in
openstate.tenant_timezone and the commission statement,
but _profile_now / service_day_window (menu views) and
_row_local_now (accounts views) still strip()-coerced
it into the live zone, so business hours, the service
day and the cached-row open verdict bucketed in a zone
that reads unconfigured everywhere else. Plain write
shape only now (unpadded, <=64); garbage/padded reads
the platform fallback, sound zones and the blank/
invalid fallback pins kept. Wallet OFF.
"""
from types import SimpleNamespace

from django.test import SimpleTestCase


def _profile(tz):
    return SimpleNamespace(
        timezone=tz, service_day_cutover_hour=0)


def _now_key(tz):
    from menu.views import _profile_now

    return str(_profile_now(_profile(tz)).tzinfo)


def _row_key(tz):
    from accounts.views import _row_local_now

    return str(_row_local_now(
        {"_raw_timezone": tz}).tzinfo)


class Next143CPaddedTimezoneLanesTests(SimpleTestCase):
    def test_padded_timezone_reads_unconfigured(self):
        fallback = _now_key("")
        self.assertEqual(_row_key(""), fallback)
        for tz in (" Europe/Paris ", "Europe/Paris ",
                   " Europe/Paris",
                   "\tEurope/Paris\n",
                   " Africa/Casablanca "):
            with self.subTest(tz=repr(tz)):
                self.assertEqual(_now_key(tz), fallback)
                self.assertEqual(_row_key(tz), fallback)
        from datetime import date

        from menu.views import service_day_window

        start, _end = service_day_window(
            _profile(" Europe/Paris "),
            date=date(2026, 12, 28))
        self.assertEqual(str(start.tzinfo), fallback)

    def test_sound_and_fallback_pins_kept(self):
        self.assertEqual(
            _now_key("Europe/Paris"), "Europe/Paris")
        self.assertEqual(
            _row_key("Europe/Paris"), "Europe/Paris")
        fallback = _now_key("")
        for tz in ("", "   ", None, 123,
                   ["Europe/Paris"]):
            with self.subTest(tz=repr(tz)):
                self.assertEqual(_now_key(tz), fallback)
                self.assertEqual(_row_key(tz), fallback)
        # Invalid plain zone keeps the UTC fallback.
        self.assertEqual(_now_key("Nope/Zone"), "UTC")
        self.assertEqual(_row_key("Nope/Zone"), "UTC")
