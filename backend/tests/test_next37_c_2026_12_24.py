"""Kepoli next37 Track C: driver transition optional-text strict.

Carried (next36 residual): failure_note / return_reason in the
driver status transition str()-coerced garbage, storing reprs
("['x']") as the audited note. Fresh: cash_short_reason did the
same and a list repr passed the >=3-char short-cash reason gate.
All three (plus the reason alias return_reason falls back to)
now refuse bad_<key> before the row lock; real strings pass
through to the normal transition checks. Wallet OFF.
"""
from types import SimpleNamespace

from django.test import TransactionTestCase


class Next37CTests(TransactionTestCase):
    def _patch(self, data):
        from accounts.views import DriverJobStatusUpdateView

        from accounts.models import Customer

        driver = Customer(id=1, is_driver=True)
        return DriverJobStatusUpdateView().patch(
            SimpleNamespace(data=data, user=driver, FILES={}),
            job_id=999999)

    def test_failure_note_return_reason_nonstring_refused(self):
        for data, code in (
                ({"status": "failed", "failure_reason": "other",
                  "failure_note": ["x"]}, "bad_failure_note"),
                ({"status": "failed", "failure_reason": "other",
                  "failure_note": 123}, "bad_failure_note"),
                ({"status": "returning", "return_reason": ["x"]},
                 "bad_return_reason"),
                ({"status": "returning", "reason": {"r": "x"}},
                 "bad_reason")):
            with self.subTest(data=data):
                resp = self._patch(data)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)

    def test_cash_short_reason_nonstring_refused(self):
        for bad in (["refused"], 123, True):
            with self.subTest(cash_short_reason=bad):
                resp = self._patch(
                    {"status": "delivered", "cash_short_reason": bad})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_cash_short_reason")

    def test_string_text_passes_to_transition_checks(self):
        # Clean strings are not refused as bad text: the unknown job
        # 404s as before.
        resp = self._patch({"status": "failed",
                            "failure_reason": "other",
                            "failure_note": "customer absent"})
        self.assertEqual(resp.status_code, 404, resp.data)
