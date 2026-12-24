"""Kepoli next47 Track B: marketplace truncation/qty/option lanes.

Carried (next46 residual): the marketplace lane truncates its
strict-text fields (name 80 / note 300 / address 180 / item note
120 etc.), clamps item qty to 1..99 through int() (1.9 -> 1), and
refuses option ids that are not digit-shaped -- yet the fingerprint
modelled none of it, so a same-key retry differing only past a
truncation point, or respelling qty 100 as 99, false-mismatched,
while a refused option spelling (-1 / 5.0 / "+5") collapsed onto
the clean order. Marketplace now canonicalises exactly those
lanes; direct keeps its own distinct spellings. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next47BTests(TransactionTestCase):
    def _fp(self, data, source="marketplace"):
        from menu.order_service import \
            checkout_idempotency_fingerprint as fp
        return fp(data, source=source)

    def test_marketplace_text_truncation_canonical(self):
        base = {"items": [{"slug": "tagine", "qty": 1}],
                "fulfillment_type": "pickup", "restaurant": "demo"}
        lanes = (
            ("customer_name", 80), ("customer_note", 300),
            ("delivery_address", 180), ("delivery_quarter", 120),
            ("delivery_landmark", 200), ("delivery_floor", 60),
            ("delivery_instructions", 300),
            ("delivery_location_url", 500),
            ("payment_method", 30), ("restaurant", 200),
        )
        for key, limit in lanes:
            with self.subTest(key=key):
                # URL lane keeps a valid scheme/host prefix.
                prefix = ("https://maps.example/" if key.endswith("url")
                          else "x")
                head = (prefix + "a" * limit)[:limit]
                clean = self._fp({**base, key: head})
                self.assertEqual(
                    self._fp({**base, key: head + "DIFFERENT-TAIL"}),
                    clean)
                # A difference inside the kept window still differs.
                inside = head[:-1] + ("b" if head[-1] != "b" else "c")
                self.assertNotEqual(
                    self._fp({**base, key: inside}), clean)
                # Garbage type is refused by the lane: distinct.
                self.assertNotEqual(
                    self._fp({**base, key: 123}), clean)
        # Phone truncates at 30 before the phone normalisation.
        phone = "+212612345678" + " " * 20
        self.assertEqual(
            self._fp({**base, "customer_phone": phone + "999"}),
            self._fp({**base, "customer_phone": phone}))
        # Direct lane does not truncate: tail still distinct there.
        name = "a" * 80
        self.assertNotEqual(
            self._fp({**base, "customer_name": name + "tail"},
                     source="direct"),
            self._fp({**base, "customer_name": name}, source="direct"))

    def test_marketplace_item_note_qty_option_canonical(self):
        base = {"items": [{"slug": "tagine", "qty": 1}],
                "fulfillment_type": "pickup", "restaurant": "demo"}
        clean = self._fp(base)
        # Item note: str()-coerced then truncated at 120.
        note = "n" * 120
        self.assertEqual(
            self._fp({**base, "items": [{
                "slug": "tagine", "qty": 1, "note": note + "tail"}]}),
            self._fp({**base, "items": [{
                "slug": "tagine", "qty": 1, "note": note}]}))
        self.assertEqual(
            self._fp({**base, "items": [{
                "slug": "tagine", "qty": 1, "note": 123}]}),
            self._fp({**base, "items": [{
                "slug": "tagine", "qty": 1, "note": "123"}]}))
        # Qty: 1..99 clamp, exactly the lane. Heavy36 B pin flip:
        # heavy32-C made execution refuse bool/fractional qty, so
        # 1.9/True/99.9 fingerprint garbage-distinct, not as the
        # clamped clean qty (a refused replay returned the order).
        for qty in (0, -5, "1"):
            with self.subTest(qty=qty):
                self.assertEqual(
                    self._fp({**base, "items": [{
                        "slug": "tagine", "qty": qty}]}), clean)
        qty99 = self._fp({**base, "items": [{
            "slug": "tagine", "qty": 99}]})
        for qty in (100, 1000):
            with self.subTest(qty=qty):
                self.assertEqual(
                    self._fp({**base, "items": [{
                        "slug": "tagine", "qty": qty}]}), qty99)
        # Refused qty spellings stay distinct from the clean order.
        for qty in ("x", "1.5", None, "", [1]):
            with self.subTest(qty=qty):
                self.assertNotEqual(
                    self._fp({**base, "items": [{
                        "slug": "tagine", "qty": qty}]}), clean)
        # Direct qty keeps 100 / 1.9 distinct from 99 / 1.
        self.assertNotEqual(
            self._fp({**base, "items": [{"slug": "tagine", "qty": 100}]},
                     source="direct"),
            self._fp({**base, "items": [{"slug": "tagine", "qty": 99}]},
                     source="direct"))
        # Option ids: digit-shaped only; refused spellings distinct.
        opt5 = self._fp({**base, "items": [{
            "slug": "tagine", "qty": 1, "option_ids": [5]}]})
        self.assertEqual(
            self._fp({**base, "items": [{
                "slug": "tagine", "qty": 1, "option_ids": ["05"]}]}),
            opt5)
        for bad in (-1, 5.0, "+5", " 5", "x", True):
            with self.subTest(option_id=bad):
                self.assertNotEqual(
                    self._fp({**base, "items": [{
                        "slug": "tagine", "qty": 1,
                        "option_ids": [bad]}]}),
                    opt5 if bad != -1 else clean)
