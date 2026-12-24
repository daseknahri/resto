"""Kepoli next42 Track B: fingerprint URL-case + huge-garbage lanes.

Fresh: delivery_location_url fingerprinted lower-cased through the
generic text norm, while checkout stores the URL verbatim and URL
paths/queries are case-sensitive -- a same-key replay pointing at a
different (case-changed) map pin returned the first order. Carried
(next41 int-crash lane, adjacent): a >4300-digit int in a text/money/
token/schedule/bool/coord/container/course lane still crashed the
fingerprint on repr()/json.dumps in the bad-lane formatting, before
the replay try-block (a 500). Garbage now fingerprints distinctly,
clean respellings still match. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next42BTests(TransactionTestCase):
    def test_fingerprint_location_url_case_distinct(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1}]}
        clean = fp({**base,
                    "delivery_location_url":
                        "https://maps.example/Place/AbC?pin=XyZ"})
        self.assertEqual(
            fp({**base,
                "delivery_location_url":
                    "  https://maps.example/Place/AbC?pin=XyZ  "}), clean)
        self.assertEqual(
            fp({**base,
                "delivery_location_url":
                    "HTTPS://MAPS.EXAMPLE/Place/AbC?pin=XyZ"}), clean)
        self.assertNotEqual(
            fp({**base,
                "delivery_location_url":
                    "https://maps.example/place/abc?pin=xyz"}), clean)
        self.assertNotEqual(
            fp({**base, "delivery_location_url": 123}), clean)

    def test_fingerprint_huge_int_garbage_no_crash(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        huge = 10 ** 5000
        base = {"items": [{"slug": "tagine", "qty": 1}]}
        clean = fp(base)
        lanes = [
            {**base, "customer_name": huge},
            {**base, "tip_amount": huge},
            {**base, "customer_phone": huge},
            {**base, "participant_token": huge},
            {**base, "scheduled_for": huge},
            {**base, "guest_cod": huge},
            {**base, "delivery_lat": huge},
            {**base, "branch": huge},
            {"items": [{"slug": huge, "qty": 1}]},
            {"items": [huge]},
            {"items": huge},
            {"items": [{"slug": "tagine", "qty": 1, "course": huge}]},
        ]
        for lane in lanes:
            with self.subTest(lane=list(lane)):
                self.assertNotEqual(fp(lane), clean)
