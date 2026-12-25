"""Heavy38 C store residuals proof (25 Dec 2026).

Base heavy37-integrate 9f8b44c9. Residuals taken:
- guest-COD owner toggle FE (BE field already writable) + cap bounds:
  a negative / absurd guest_cod_max_total was accepted by the profile
  serializer (negative cap silently blocks every guest order, huge
  cap defeats the guard). Refuse outside 0..100000 (0 = no cap).
- stock-shortage override button: the shortage flag recorded on the
  order never reached the owner order list/detail payload, so the
  owner only discovered it via a failed confirm + dialog. Expose
  stock_shortage on both owner payloads for a proactive button.
"""
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from django.test import SimpleTestCase
from rest_framework import serializers

from tenancy.serializers import ProfileSerializer


def _profile(**over):
    base = dict(
        delivery_enabled=True, delivery_provider="own",
        own_rider_name="", own_rider_phone="",
        platform_delivery_enabled=False,
        delivery_fee=Decimal("0"), delivery_base_fee=Decimal("0"),
        delivery_per_km=Decimal("0"), delivery_free_over=Decimal("0"),
        delivery_minimum_order=Decimal("0"), delivery_radius_km=None,
        delivery_zone_description="", delivery_commission_pct=Decimal("0"),
        menu_only_mode=False, is_menu_published=False,
        is_menu_temporarily_disabled=False, menu_disabled_note="",
        city="", lat=None, lng=None, directory_opt_in=False,
        whatsapp="", phone="",
        guest_cod_enabled=True, guest_cod_max_total=Decimal("300"),
    )
    base.update(over)
    return SimpleNamespace(**base)


class GuestCodCapBoundsTests(SimpleTestCase):
    def test_owner_can_disable_guest_cod_and_set_cap(self):
        out = ProfileSerializer(instance=_profile()).validate(
            {"guest_cod_enabled": False,
             "guest_cod_max_total": Decimal("500")})
        self.assertIs(out["guest_cod_enabled"], False)
        self.assertEqual(out["guest_cod_max_total"], Decimal("500"))

    def test_zero_cap_means_no_cap_and_is_allowed(self):
        out = ProfileSerializer(instance=_profile()).validate(
            {"guest_cod_max_total": Decimal("0")})
        self.assertEqual(out["guest_cod_max_total"], Decimal("0"))

    def test_negative_or_absurd_cap_refused(self):
        for bad in (Decimal("-1"), Decimal("-0.01"),
                    Decimal("100001"), Decimal("99999999")):
            with self.assertRaises(serializers.ValidationError,
                                   msg=str(bad)):
                ProfileSerializer(instance=_profile()).validate(
                    {"guest_cod_max_total": bad})

    def test_none_cap_refused(self):
        with self.assertRaises(serializers.ValidationError):
            ProfileSerializer(instance=_profile()).validate(
                {"guest_cod_max_total": None})


class StockShortageOwnerPayloadTests(SimpleTestCase):
    def test_owner_list_and_detail_expose_stock_shortage(self):
        src = (Path(__file__).resolve().parents[1]
               / "menu" / "views.py").read_text(encoding="utf-8")
        self.assertGreaterEqual(
            src.count('"stock_shortage": list(getattr(order, '
                      '"stock_shortage", None) or [])'), 2)
