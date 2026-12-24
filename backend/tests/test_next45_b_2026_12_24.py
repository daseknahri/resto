"""Kepoli next45 Track B: fingerprint lane-canonical choices.

Carried (next44 residual): the marketplace lane falls back to
pickup for an unknown fulfillment_type and ignores locale
entirely, yet the fingerprint kept both distinct -- a same-key
retry respelling either false-mismatched instead of replaying.
Direct locale ``ary`` writes the WhatsApp message in Arabic
exactly like ``ar`` but fingerprinted apart.
Fresh: with a table_slug the direct lane forces
fulfillment_type=table whatever the client sent, yet the
fingerprint distinguished pickup/delivery/blank beside the same
slug. The fingerprint now canonicalises exactly what each lane
does; garbage lanes stay distinct. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next45BTests(TransactionTestCase):
    def test_marketplace_fulfillment_fallback_canonical(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1}],
                "fulfillment_type": "pickup"}
        clean = fp(base, source="marketplace")
        # Unknown / blank / case respellings all land on pickup.
        for value in ("table", "express", "", "  ", "PICKUP",
                      " Pickup "):
            with self.subTest(value=value):
                self.assertEqual(
                    fp({**base, "fulfillment_type": value},
                       source="marketplace"), clean)
        self.assertEqual(
            fp({"items": base["items"]}, source="marketplace"), clean)
        # Delivery still differs; garbage type stays distinct
        # (the strict-text lane refuses it, never a replay).
        self.assertNotEqual(
            fp({**base, "fulfillment_type": "delivery"},
               source="marketplace"), clean)
        self.assertNotEqual(
            fp({**base, "fulfillment_type": 123},
               source="marketplace"), clean)
        # Direct lane unchanged: unknown fulfillment is refused
        # there, so it must not merge onto pickup.
        self.assertNotEqual(
            fp({**base, "fulfillment_type": "express"}),
            fp(base))

    def test_marketplace_locale_ignored_direct_ary_is_ar(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1}],
                "fulfillment_type": "pickup", "locale": "en"}
        clean = fp(base, source="marketplace")
        for locale in ("fr", "EN", "ary", "", 123, ["en"]):
            with self.subTest(locale=locale):
                self.assertEqual(
                    fp({**base, "locale": locale},
                       source="marketplace"), clean)
        # Direct: ary and ar write the same Arabic message.
        self.assertEqual(
            fp({**base, "locale": "ary"}), fp({**base, "locale": "ar"}))
        self.assertEqual(
            fp({**base, "locale": " ary "}), fp({**base, "locale": "ar"}))
        # Other direct locales stay exact/distinct.
        self.assertNotEqual(
            fp({**base, "locale": "ARY"}), fp({**base, "locale": "ar"}))
        self.assertNotEqual(
            fp({**base, "locale": "fr"}), fp({**base, "locale": "ar"}))

    def test_table_slug_forces_table_fulfillment(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1}],
                "table_slug": "t1", "fulfillment_type": "table"}
        clean = fp(base)
        for value in ("pickup", "delivery", "", "TABLE"):
            with self.subTest(value=value):
                self.assertEqual(
                    fp({**base, "fulfillment_type": value}), clean)
        self.assertEqual(
            fp({"items": base["items"], "table_slug": "t1"}), clean)
        # A different table still differs; garbage fulfillment
        # beside a slug stays distinct (ChoiceField refuses it).
        self.assertNotEqual(fp({**base, "table_slug": "t2"}), clean)
        self.assertNotEqual(
            fp({**base, "fulfillment_type": 123}), clean)
        # No slug: fulfillment keeps its exact lane.
        self.assertNotEqual(
            fp({"items": base["items"], "fulfillment_type": "pickup"}),
            fp({"items": base["items"], "fulfillment_type": "table"}))
