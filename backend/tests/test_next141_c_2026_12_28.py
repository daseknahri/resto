"""Kepoli next141 Track C: driver/payout/P1.

Residual leads verified on base (next140 C): the
statement branch_filter name was cleaned for
control text only (next130), so a padded or
overlong (>120, the Branch.name write cap) stored
name -- and an overlong (>140) branch slug --
served verbatim; and tenant_timezone strip()-
coerced a padded stored profile timezone into a
live zone instead of reading unconfigured. Plain
write shape only now; garbage reads unconfigured
(blank name/slug, platform timezone fallback).
Sound identity/zones and the blank-timezone
fallback pin kept. The frozen tip_amount line
column stays a migration eye decision. Wallet OFF.
"""
from types import SimpleNamespace

from django.test import SimpleTestCase

from tenancy.openstate import tenant_timezone


def _clean_branch_name(value):
    from menu.commission_statement import (
        _clean_branch_name as _fn)
    return _fn(value)


def _clean_branch_slug(value):
    from menu.commission_statement import (
        _clean_branch_slug as _fn)
    return _fn(value)


class Next141CBranchFilterIdentityTests(SimpleTestCase):
    def test_padded_overlong_branch_name_blank(self):
        for name in (" Tanger ", "Tanger ", " Tanger",
                     "T" * 121, "Tanger\x01", 123,
                     ["Tanger"], None):
            with self.subTest(name=repr(name)[:24]):
                self.assertEqual(
                    _clean_branch_name(name), "")

    def test_overlong_branch_slug_blank(self):
        for slug in ("a" * 141, "Tanger", " tanger ",
                     "tanger--centre", "-tanger",
                     "tanger-", "tanger_centre", 123,
                     ["tanger"], None, ""):
            with self.subTest(slug=repr(slug)[:24]):
                self.assertEqual(
                    _clean_branch_slug(slug), "")

    def test_sound_branch_identity_kept(self):
        self.assertEqual(
            _clean_branch_name("Tanger Centre"),
            "Tanger Centre")
        self.assertEqual(
            _clean_branch_name("T" * 120), "T" * 120)
        self.assertEqual(_clean_branch_name(""), "")
        self.assertEqual(
            _clean_branch_name("Tanger\u200cCentre"),
            "Tanger\u200cCentre")
        self.assertEqual(
            _clean_branch_slug("tanger-centre"),
            "tanger-centre")
        self.assertEqual(
            _clean_branch_slug("a" * 140), "a" * 140)


class Next141CPaddedTimezoneTests(SimpleTestCase):
    def test_padded_timezone_reads_unconfigured(self):
        fallback = tenant_timezone(None)
        for tz in (" Africa/Casablanca ",
                   "Africa/Casablanca ",
                   " Africa/Casablanca",
                   "\tAfrica/Casablanca\n"):
            with self.subTest(tz=repr(tz)):
                self.assertEqual(
                    str(tenant_timezone(
                        SimpleNamespace(timezone=tz))),
                    str(fallback))

    def test_sound_and_blank_timezone_pins_kept(self):
        self.assertEqual(
            str(tenant_timezone(SimpleNamespace(
                timezone="Africa/Casablanca"))),
            "Africa/Casablanca")
        self.assertEqual(
            str(tenant_timezone(SimpleNamespace(
                timezone="Europe/Paris"))),
            "Europe/Paris")
        # Blank / absent / garbage: platform fallback pin.
        fallback = tenant_timezone(None)
        for profile in (SimpleNamespace(timezone=""),
                        SimpleNamespace(),
                        SimpleNamespace(timezone="Nope/Zone"),
                        SimpleNamespace(timezone=123),
                        None):
            with self.subTest(profile=repr(profile)[:32]):
                self.assertEqual(
                    str(tenant_timezone(profile)),
                    str(fallback))
