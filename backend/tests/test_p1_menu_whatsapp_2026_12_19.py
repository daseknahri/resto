"""Product 1 (menu-only) surface guard, 19 Dec 2026 ruling.

P1 = online menu; orders + reservations go to owner WhatsApp; owner
dashboard is the menu builder only. Pure classifier tests (no DB):
the reservations board and POS surfaces stay blocked, while the menu
builder, QR/menu management, WhatsApp handoff and billing stay open.
"""
from django.test import SimpleTestCase

from tenancy.menu_only import menu_only_blocked


class P1MenuWhatsappGuardTests(SimpleTestCase):
    def test_reservations_board_blocked(self):
        for path in (
            "/api/owner/reservations/",
            "/api/owner/reservations/7/",
            "/api/owner/reservations/export/",
            "/api/owner/reservations/bulk-status/",
            "/api/v1/owner/reservations/",
        ):
            self.assertTrue(menu_only_blocked(path, "GET"), path)

    def test_pos_surfaces_still_blocked(self):
        for path in (
            "/api/place-order/", "/api/checkout-intent/", "/api/tables/",
            "/api/staff/orders/", "/api/owner/wallet/", "/api/waitlist/",
            "/api/availability/",
        ):
            self.assertTrue(menu_only_blocked(path, "POST"), path)

    def test_p1_surfaces_stay_open(self):
        for path in (
            "/api/order-handoff/", "/api/owner/dishes/",
            "/api/owner/categories/", "/api/owner/profile/",
            "/api/analytics/summary/", "/api/owner/data-export/",
        ):
            self.assertFalse(menu_only_blocked(path, "GET"), path)
