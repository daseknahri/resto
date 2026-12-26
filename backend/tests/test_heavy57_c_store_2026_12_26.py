"""Heavy57 C store (26 Dec 2026): fresh store gaps off heavy56-integrate.

Proven gaps on 9736f92f:
- Legacy applied_promotion_name snapshot: promo name/description/code
  are medicine-judged at apply time since heavy48, but a stored
  snapshot from before that (or an import) still ships verbatim to
  the customer on every marketplace emitter (place-order success,
  both idempotency replays, marketplace order status) --
  "Doliprane -20%" advertised a medicine on the customer's own
  receipt/status. Customer emitters scrub it; owner/staff payloads
  keep the stored text (same lane as heavy56 owner_note).
- commission_amount (the platform's cut of the order) ships to the
  marketplace customer on place-order success + both idempotency
  replays. No customer FE surface reads it (owner billing reads the
  statement endpoint); it is internal money-split state, like
  cost_price on the catalogue. Owner payloads keep it.
Parapharmacy promo names pass; restaurant controls unchanged.
Medicines stay blocked; wallet untouched.
"""
from django.test import SimpleTestCase

MED_PROMO = "Doliprane -20% today"
PARA_PROMO = "Creme hydratante -20% today"


class PromotionNameSnapshotTests(SimpleTestCase):
    def test_public_promotion_name_scrubs_medicine_passes_para(self):
        from menu.pharmacy_guard import public_promotion_name

        self.assertEqual(public_promotion_name(MED_PROMO), "")
        self.assertEqual(public_promotion_name(PARA_PROMO), PARA_PROMO)
        self.assertEqual(public_promotion_name(""), "")
        self.assertEqual(public_promotion_name(None), "")

    def test_customer_emitters_use_the_scrub(self):
        # Source pins: no marketplace customer emitter may ship the
        # raw stored snapshot. Owner payloads (menu.views) keep it.
        import inspect

        import accounts.views as accounts_views

        src = inspect.getsource(accounts_views)
        self.assertNotIn(
            '"applied_promotion_name": _existing.applied_promotion_name',
            src)
        self.assertNotIn(
            '"applied_promotion_name": _winner.applied_promotion_name',
            src)
        self.assertNotIn(
            '"applied_promotion_name": order.applied_promotion_name',
            src)
        self.assertIn("public_promotion_name(", src)


class CommissionCustomerLeakTests(SimpleTestCase):
    def test_customer_emitters_do_not_ship_commission(self):
        import inspect

        import accounts.views as accounts_views
        import menu.views as menu_views

        accounts_src = inspect.getsource(accounts_views)
        self.assertNotIn('"commission_amount":', accounts_src)
        # Owner order list/detail keep the commission (owner money).
        menu_src = inspect.getsource(menu_views)
        self.assertIn(
            '"commission_amount": str(order.commission_amount)',
            menu_src)
