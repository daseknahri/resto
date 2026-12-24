"""Kepoli next40 Track B: fingerprint bool/coord/slug garbage lanes.

Carried (next39 residual): guest_cod / promo_opt_out fingerprinted
"true"/"1"/1 as True while checkout itself is ``is True`` only, so
a same-key replay with a changed garbage bool lane returned the
first order. Only a real True is on; garbage is distinct from both
True and missing/False.
Fresh: a huge-exponent coordinate ("1e999") crashed the
fingerprint on quantize (500 at checkout replay); a falsy garbage
item slug (0/False) fell through to dish_slug and collapsed onto
the clean entry. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next40BTests(TransactionTestCase):
    def test_fingerprint_bool_garbage_distinct(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1}]}
        off = fp(base)
        self.assertEqual(fp({**base, "guest_cod": False,
                             "promo_opt_out": False}), off)
        on = fp({**base, "guest_cod": True, "promo_opt_out": True})
        self.assertNotEqual(on, off)
        for lane in ("guest_cod", "promo_opt_out"):
            for bad in ("true", "1", 1, ["true"], "yes"):
                with self.subTest(lane=lane, bad=bad):
                    changed = fp({**base, lane: bad})
                    self.assertNotEqual(changed, off)
                    self.assertNotEqual(
                        changed, fp({**base, lane: True}))

    def test_fingerprint_huge_coord_no_crash_distinct(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1}],
                "delivery_lat": "33.500000", "delivery_lng": "-7.6"}
        clean = fp(base)
        self.assertEqual(fp({**base, "delivery_lat": 33.5}), clean)
        for bad in ("1e999", "123456789012345678901234567890123",
                    "-1e999"):
            with self.subTest(coord=bad):
                self.assertNotEqual(fp({**base, "delivery_lat": bad}),
                                    clean)

    def test_fingerprint_falsy_garbage_slug_distinct(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        clean = fp({"items": [{"dish_slug": "tagine", "qty": 1}]})
        self.assertEqual(
            fp({"items": [{"slug": "", "dish_slug": "tagine",
                           "qty": 1}]}), clean)
        self.assertEqual(
            fp({"items": [{"slug": "tagine", "qty": 1}]}), clean)
        for bad in (0, False, [], {}):
            with self.subTest(slug=bad):
                self.assertNotEqual(
                    fp({"items": [{"slug": bad,
                                   "dish_slug": "tagine", "qty": 1}]}),
                    clean)
