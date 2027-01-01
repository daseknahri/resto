"""next147-A1 tier-matrix proof (1 Jan 2027) -- proof only, no door build.

Product (P1 menu_whatsapp 99 / P2 online_ordering 149 / P3 full_pos 249)
x door matrix over the backend truth sources: ``tenancy.product_gating``
route buckets, ``tenancy.tiering`` capabilities, and the confirm-centre
permission helper. The frontend half (router blocked-route sets +
OwnerLayout doors) lives in
``frontend/src/router/__tests__/TierMatrixNext147A1.test.js``.

Current truth at base 2e89342c: every backend cell below is GREEN,
including P2 staff-account management (``/api/owner/staff/`` is a p2
bucket) and P2 staff confirm permission (``_can_manage_orders`` already
accepts same-tenant ``perm_manage_orders`` staff, no clock-in). The
drift is frontend-only and is exactly 2 cells, marked ``it.fails``
(expected-fail) in the FE file so the recount is not blocked:

1. P2 staff-manage FE door -- router blocks ``owner-staff`` on P2 and
   OwnerLayout hides the staff link on P2, contradicting the BE bucket.
2. P2 staff confirm surface -- tenant staff are confined to the waiter
   app (P2-blocked), so an invited P2 confirmer reaches nothing.

Opening those doors is next147-A2, gated on jyoti YES -- not built here.
Wallet stays OFF on every tier (licence gate) regardless of bucket.
Menu is never walled on any tier.
"""
from types import SimpleNamespace

from django.conf import settings
from django.test import SimpleTestCase

from tenancy.product_gating import classify_route, product_blocked
from tenancy.tiering import PRODUCTS, plan_entitlements

P1, P2, P3 = "menu_whatsapp", "online_ordering", "full_pos"
ALL = (P1, P2, P3)

# door -> (representative BE paths, tiers allowed through the product gate)
DOORS = {
    "menu_publish": (
        ["/api/dishes/", "/api/owner/menu/import/", "/api/owner/sections/"],
        ALL,
    ),
    "whatsapp_orders": (["/api/order-handoff/", "/api/reorder-resolve/"], ALL),
    "confirm_centre": (["/api/owner/orders/confirmation-queue/"], (P2, P3)),
    # BE intent: P2 includes owner staff-account management. The FE door
    # hiding it on P2 is RED cell 1 (FE file, expected-fail).
    "staff_invite_manage_api": (["/api/owner/staff/"], (P2, P3)),
    # Waiter-app staff surface is P3. The P2 confirmer surface (owner
    # orders confirm segment for staff) does not exist yet: RED cell 2.
    "staff_working_surface_api": (["/api/staff/orders/"], (P3,)),
    "delivery_drivers": (
        ["/api/owner/drivers/", "/api/owner/delivery-zone/"],
        (P2, P3),
    ),
    "tables_kitchen": (
        ["/api/owner/tables/", "/api/owner/kitchen/", "/api/tables/"],
        (P3,),
    ),
    "caisse_drawer": (["/api/owner/drawer/open/"], (P3,)),
    "z_report": (["/api/owner/z-report/"], (P3,)),
    "staff_chat": (["/api/owner/chat/"], (P3,)),
    "billing": (["/api/owner/billing/"], ALL),
    # Bucket is P2+; real-money use is licence-gated OFF on all tiers
    # (test_wallet_off_on_every_tier below).
    "wallet_bucket": (["/api/owner/wallet/"], (P2, P3)),
}


class TierMatrixBackendTests(SimpleTestCase):
    def test_door_matrix(self):
        for door, (paths, allowed) in DOORS.items():
            for path in paths:
                self.assertIsNotNone(classify_route(path), (door, path))
                for code in ALL:
                    with self.subTest(door=door, path=path, product=code):
                        self.assertEqual(
                            product_blocked(path, code),
                            code not in allowed,
                            (door, path, code),
                        )

    def test_menu_never_walled_and_prices(self):
        for code in ALL:
            caps = PRODUCTS[code]["capabilities"]
            self.assertTrue(caps["online_menu"], code)
            self.assertTrue(caps["menu_builder"], code)
            self.assertTrue(caps["whatsapp_orders"], code)
        self.assertEqual(PRODUCTS[P1]["price_monthly_mad"], "99.00")
        self.assertEqual(PRODUCTS[P2]["price_monthly_mad"], "149.00")
        self.assertEqual(PRODUCTS[P3]["price_monthly_mad"], "249.00")
        # Jyoti YES 1 Jan 2027: printed price is TTC on every tier.
        for code in ALL:
            self.assertEqual(PRODUCTS[code]["price_tax_basis"], "TTC", code)

    def test_capability_matrix(self):
        expected = {
            # capability: (P1, P2, P3)
            "in_system_checkout": (False, True, True),
            "order_dashboard": (False, True, True),
            "delivery": (False, True, True),
            "pos": (False, False, True),
            "tables": (False, False, True),
            "waiter": (False, False, True),
            "kitchen": (False, False, True),
            "cashier": (False, False, True),
        }
        for cap, want in expected.items():
            got = tuple(PRODUCTS[c]["capabilities"][cap] for c in ALL)
            self.assertEqual(got, want, cap)

    def test_p1_staff_fully_refused(self):
        for path in ("/api/owner/staff/", "/api/staff/orders/",
                     "/api/owner/orders/confirmation-queue/"):
            self.assertTrue(product_blocked(path, P1), path)

    def test_unknown_product_fails_closed_to_p1(self):
        self.assertTrue(product_blocked("/api/owner/staff/", "nope"))
        self.assertFalse(product_blocked("/api/dishes/", "nope"))

    def test_wallet_off_on_every_tier(self):
        # Licence gate: never both flags on in this environment, and the
        # entitlement surface advertises no shared wallet on any tier.
        self.assertFalse(
            getattr(settings, "SHARED_WALLET_ENABLED", False)
            and getattr(settings, "WALLET_REAL_MONEY_ENABLED", False)
        )
        for plan_code in ("starter", "growth", "pro"):
            plan = SimpleNamespace(
                code=plan_code, can_checkout=True, can_whatsapp_order=True,
                max_languages=1, max_dishes=0, max_staff_accounts=0,
                is_active=True,
            )
            ent = plan_entitlements(plan)
            self.assertFalse(ent["shared_wallet_enabled"], plan_code)


class ConfirmPermissionMatrixTests(SimpleTestCase):
    """BE half of the P2 confirmer cell is already green: confirm
    actions accept same-tenant perm_manage_orders staff (owner too),
    refuse cross-tenant and unpermitted staff. Only the FE surface
    is missing (RED cell 2, FE file). A2 must keep this shape and
    keep void/drawer/z-report/wallet refused for staff."""

    def _request(self, role, tenant_id, manage):
        from accounts.models import User

        user = SimpleNamespace(
            is_authenticated=True, is_superuser=False,
            is_platform_admin=False, tenant_id=tenant_id, role=role,
            perm_manage_orders=manage,
            effective_perm_manage_orders=(
                lambda: role == User.Roles.TENANT_OWNER or manage
            ),
        )
        return SimpleNamespace(user=user, tenant=SimpleNamespace(id=7))

    def test_confirm_permission_cells(self):
        from accounts.models import User
        from menu.confirm_centre import _can_manage_orders

        owner = User.Roles.TENANT_OWNER
        staff = User.Roles.TENANT_STAFF
        self.assertTrue(_can_manage_orders(self._request(owner, 7, False)))
        self.assertTrue(_can_manage_orders(self._request(staff, 7, True)))
        self.assertFalse(_can_manage_orders(self._request(staff, 7, False)))
        self.assertFalse(_can_manage_orders(self._request(staff, 8, True)))
        self.assertFalse(_can_manage_orders(self._request(owner, 8, True)))
