"""Kepoli next46 Track B: fingerprint marketplace-ignored lanes.

Fresh (next45 family): the marketplace lane never reads
table_slug / table_label / promo_code / participant_token /
fired_course / promo_opt_out, nor an item's seat / course (course
is snapshotted from the category) -- yet the fingerprint kept
them all distinct, so a same-key marketplace retry respelling any
of them false-mismatched instead of replaying, the exact failure
next45 fixed for marketplace locale. Marketplace now
canonicalises those ignored lanes away; the direct lane, which
does read them, keeps them distinct. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next46BTests(TransactionTestCase):
    def test_marketplace_ignored_top_level_lanes_canonical(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1}],
                "fulfillment_type": "pickup", "restaurant": "demo"}
        clean = fp(base, source="marketplace")
        ignored = (
            {"table_slug": "t1"}, {"table_slug": 123},
            {"table_label": "Table 1"}, {"table_label": ["x"]},
            {"promo_code": "SAVE10"}, {"promo_code": 123},
            {"participant_token": "tok-abc"},
            {"participant_token": 123},
            {"fired_course": 2}, {"fired_course": "x"},
            {"promo_opt_out": True}, {"promo_opt_out": "yes"},
        )
        for extra in ignored:
            with self.subTest(extra=extra):
                self.assertEqual(
                    fp({**base, **extra}, source="marketplace"), clean)
        # Direct lane reads every one of these: still distinct.
        direct_clean = fp(base)
        for extra in ({"table_slug": "t1"}, {"table_label": "Table 1"},
                      {"promo_code": "SAVE10"},
                      {"participant_token": "tok-abc"},
                      {"fired_course": 2}, {"promo_opt_out": True}):
            with self.subTest(extra=extra):
                self.assertNotEqual(fp({**base, **extra}), direct_clean)

    def test_marketplace_ignored_item_seat_course_canonical(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1}],
                "fulfillment_type": "pickup", "restaurant": "demo"}
        clean = fp(base, source="marketplace")
        for item in ({"slug": "tagine", "qty": 1, "seat": 3},
                     {"slug": "tagine", "qty": 1, "course": 2},
                     {"slug": "tagine", "qty": 1, "seat": "x",
                      "course": "y"}):
            with self.subTest(item=item):
                self.assertEqual(
                    fp({**base, "items": [item]},
                       source="marketplace"), clean)
        # Item lanes marketplace does read still differ there.
        for item in ({"slug": "couscous", "qty": 1},
                     {"slug": "tagine", "qty": 2},
                     {"slug": "tagine", "qty": 1, "note": "spicy"},
                     {"slug": "tagine", "qty": 1, "option_ids": [5]}):
            with self.subTest(item=item):
                self.assertNotEqual(
                    fp({**base, "items": [item]},
                       source="marketplace"), clean)
        # Direct seat/course stay distinct.
        self.assertNotEqual(
            fp({**base, "items": [{"slug": "tagine", "qty": 1,
                                   "seat": 3}]}), fp(base))
        self.assertNotEqual(
            fp({**base, "items": [{"slug": "tagine", "qty": 1,
                                   "course": 2}]}), fp(base))
