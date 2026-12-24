"""Kepoli next39 Track B: fingerprint int/course garbage lanes.

Fresh (same family as next36-38): ``_idem_norm_int`` returned the
lane default for a garbage string, so qty="abc" fingerprinted as
qty=1, seat="x" as seat=0, redeem_points="x" as 0, fired_course
"x" as 0 and option_ids=["x"] as no options -- a same-key replay
with a changed garbage lane returned the first order. The item
``course`` lane likewise collapsed every non-int (\"1\", True, 1.0,
list) onto missing/None. Garbage now fingerprints distinctly;
clean respellings (qty "2", seat "0", option "3", course 1) still
match. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next39BTests(TransactionTestCase):
    def test_fingerprint_int_garbage_string_distinct(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1, "seat": 0,
                           "option_ids": [3]}],
                "redeem_points": 0, "fired_course": 0}
        clean = fp(base)
        # Clean respellings still match.
        self.assertEqual(fp({"items": [{"slug": "tagine", "qty": "1",
                                        "seat": "0",
                                        "option_ids": ["3"]}],
                             "redeem_points": "0",
                             "fired_course": "0"}), clean)
        def _item(**over):
            item = {"slug": "tagine", "qty": 1, "seat": 0,
                    "option_ids": [3]}
            item.update(over)
            return {**base, "items": [item]}

        for changed in (
                _item(qty="abc"),
                _item(qty="1.5"),
                _item(seat="x"),
                _item(option_ids=["x"]),
                _item(option_ids=[3, "x"]),
                {**base, "redeem_points": "x"},
                {**base, "fired_course": "x"}):
            with self.subTest(changed=changed):
                self.assertNotEqual(fp(changed), clean)
        # Two different garbage lanes must not collapse either.
        self.assertNotEqual(fp(_item(qty="abc")),
                            fp(_item(qty="xyz")))

    def test_fingerprint_course_garbage_distinct(self):
        from menu.order_service import checkout_idempotency_fingerprint as fp

        base = {"items": [{"slug": "tagine", "qty": 1, "course": 1}]}
        clean = fp(base)
        missing = fp({"items": [{"slug": "tagine", "qty": 1}]})
        self.assertNotEqual(clean, missing)
        # Integrator union (heavy31): course "1" is a serializer-
        # accepted digit-string respelling (heavy30 B pin), like
        # qty "1" above; true garbage stays distinct.
        self.assertEqual(
            fp({"items": [{"slug": "tagine", "qty": 1,
                           "course": "1"}]}), clean)
        for bad in (True, 1.0, ["1"], {"course": 1}, "1.5", "x"):
            with self.subTest(course=bad):
                changed = fp({"items": [{"slug": "tagine", "qty": 1,
                                         "course": bad}]})
                self.assertNotEqual(changed, clean)
                self.assertNotEqual(changed, missing)
