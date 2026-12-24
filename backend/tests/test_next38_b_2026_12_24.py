"""Kepoli next38 Track B: fingerprint phone/token/schedule/coord.

Carried (next37 residual): the phone / participant-token /
scheduled_for / coordinate fingerprint lanes still str()-normalised,
so garbage lanes collapsed onto clean ones (phone 612345678 ==
"0612345678", token 123 == "123", coord ["33.5"] == "['33.5']",
schedule list == its repr) and a same-key replay with a changed
garbage lane returned the first order. Non-string lanes (numeric
coords excepted) now fingerprint distinctly; clean respellings
still match.
Fresh: the items / option_ids containers were iterated blindly --
items="ab" fingerprinted as two char entries, items=123 crashed,
option_ids="12" read as options {1, 2} and option_ids=5 crashed.
Non-list containers and non-dict entries now fingerprint
distinctly instead of crashing or collapsing. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next38BTests(TransactionTestCase):
    def test_fingerprint_carried_lanes_garbage_distinct(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1}],
                "customer_phone": "0612345678",
                "participant_token": "123",
                "scheduled_for": "2026-12-25T19:00:00+00:00",
                "delivery_lat": "33.500000", "delivery_lng": -7.6}
        clean = fp(base)
        # Harmless respellings still match.
        self.assertEqual(
            fp({**base, "customer_phone": "+212612345678"}), clean)
        self.assertEqual(fp({**base, "delivery_lat": 33.5}), clean)
        self.assertEqual(
            fp({**base, "scheduled_for": "2026-12-25T20:00:00+01:00"}),
            clean)
        for changed in (
                {**base, "customer_phone": 612345678},
                {**base, "customer_phone": ["0612345678"]},
                {**base, "participant_token": 123},
                {**base, "participant_token": ["123"]},
                {**base, "scheduled_for": 1766689200},
                {**base, "scheduled_for": ["2026-12-25T19:00:00+00:00"]},
                {**base, "delivery_lat": ["33.5"]},
                {**base, "delivery_lat": True},
                {**base, "delivery_lat": float("inf")},
                {**base, "delivery_lng": {"lng": -7.6}}):
            with self.subTest(changed=changed):
                self.assertNotEqual(fp(changed), clean)
        # Garbage string vs its list repr must differ too.
        self.assertNotEqual(
            fp({**base, "delivery_lat": "['33.5']"}),
            fp({**base, "delivery_lat": ["33.5"]}))
        self.assertNotEqual(
            fp({**base, "scheduled_for": "['2026-12-25']"}),
            fp({**base, "scheduled_for": ["2026-12-25"]}))

    def test_fingerprint_item_containers_garbage_distinct(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1,
                           "option_ids": [1, 2]}]}
        clean = fp(base)
        self.assertEqual(fp({"items": [{"slug": "tagine", "qty": 1,
                                        "option_ids": [2, 1, 1]}]}),
                         clean)
        for changed in (
                {"items": "tagine"},
                {"items": 123},
                {"items": {"slug": "tagine"}},
                {"items": ["tagine"]},
                {"items": [123]},
                {"items": [{"slug": "tagine", "qty": 1,
                            "option_ids": "12"}]},
                {"items": [{"slug": "tagine", "qty": 1,
                            "option_ids": 12}]},
                {"items": [{"slug": "tagine", "qty": 1,
                            "option_ids": {"1": True, "2": True}}]}):
            with self.subTest(changed=changed):
                self.assertNotEqual(fp(changed), clean)
