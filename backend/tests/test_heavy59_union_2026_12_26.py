"""Heavy59 union proof: heavy58 + next82 + Magic R1.

Auto-merge of Magic R1 duplicated the business_type key in the
marketplace account list (later "restaurant" fallback would defeat
heavy41 vertical fallback). Pin single key + verticals int belt +
wallet flags default OFF incl. legacy/shared/partner.
"""
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

BACKEND = Path(__file__).resolve().parent.parent


class Heavy59UnionTests(SimpleTestCase):
    def test_marketplace_list_single_business_type_key(self):
        src = (BACKEND / "accounts" / "views.py").read_text(encoding="utf-8")
        mkt = src.split("class CustomerMarketplaceOrdersView")[1].split(
            "class CustomerClaimOrderView")[0]
        self.assertEqual(mkt.count('"business_type"'), 1)
        self.assertIn("business_type_for_vertical(r.vertical)", mkt)

    def test_verticals_int_belt_and_normalize(self):
        from accounts.verticals import business_types_for_tenant_ids

        qs = MagicMock()
        qs.values_list.return_value = [(7, " Other "), (9, "  ")]
        with patch("tenancy.models.Profile") as profile:
            profile.objects.filter.return_value = qs
            out = business_types_for_tenant_ids([7, 9, True, "7", -1, 0, None])
        self.assertEqual(out, {7: "other"})
        called_ids = profile.objects.filter.call_args.kwargs["tenant_id__in"]
        self.assertEqual(set(called_ids), {7, 9})

    def test_wallet_flags_default_off(self):
        # tests/conftest forces WALLET_REAL_MONEY_ENABLED=True for the
        # suite; pin the shipped settings.py defaults instead.
        src = (BACKEND / "config" / "settings.py").read_text(encoding="utf-8")
        for name in ("WALLET_REAL_MONEY_ENABLED", "SHARED_WALLET_ENABLED",
                     "WALLET_P2P_ENABLED", "WALLET_PARTNER_P2P_ENABLED"):
            self.assertIn(f'{name} = parse_bool_env("{name}", False)', src)
