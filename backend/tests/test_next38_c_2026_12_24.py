"""Kepoli next38 Track C: rejection/release/frozen-resolve text.

Carried (next37 residual): the driver rejection reason outside the
status transition str()-coerced garbage, storing "['x']" as the
audited driver_rejection_reason and revoking the driver anyway.
Fresh: the job-release reason and the admin frozen-resolve
food_transfer_note / reason did the same -- a list repr passed the
required-note/reason gates in resolve_frozen_job and was stored.
All now refuse bad_<key> before any mutation; real strings pass
through to the normal checks. Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import TransactionTestCase


class Next38CTests(TransactionTestCase):
    def _driver(self, phone):
        from accounts.models import Customer

        return Customer.objects.create(
            name="N38C Driver", phone=phone, phone_verified=True,
            is_driver=True, driver_approved=True,
            is_driver_online=True, wallet_balance=Decimal("0.00"))

    def test_rejection_reason_nonstring_refused_driver_unchanged(self):
        from accounts.views import AdminDriverApprovalView

        driver = self._driver("+212600038101")
        for bad in (["papers fake"], 123, True, {"r": "x"}):
            with self.subTest(reason=bad):
                req = SimpleNamespace(
                    data={"reason": bad}, user=None,
                    path=f"/api/admin/drivers/{driver.id}/reject/")
                resp = AdminDriverApprovalView().post(req, driver.id)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_reason")
                driver.refresh_from_db()
                self.assertTrue(driver.is_driver)
                self.assertTrue(driver.driver_approved)
                self.assertEqual(driver.driver_rejection_reason, "")

    def test_release_reason_nonstring_refused(self):
        from accounts.views import DriverJobReleaseView

        driver = self._driver("+212600038102")
        for bad in (["too far"], 123, True):
            with self.subTest(reason=bad):
                resp = DriverJobReleaseView().post(
                    SimpleNamespace(data={"reason": bad}, user=driver),
                    job_id=999999)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_reason")
        # Clean string passes through to the normal job lookup.
        resp = DriverJobReleaseView().post(
            SimpleNamespace(data={"reason": "too far"}, user=driver),
            job_id=999999)
        self.assertNotEqual(resp.data.get("code"), "bad_reason")

    def test_frozen_resolve_text_nonstring_refused(self):
        from accounts.views import AdminResolveFrozenJobView

        for data, code in (
                ({"action": "fail", "reason": ["customer gone"]},
                 "bad_reason"),
                ({"action": "fail", "reason": 123}, "bad_reason"),
                ({"action": "reassign", "driver_id": 1,
                  "food_transfer_note": ["handed over"]},
                 "bad_food_transfer_note"),
                ({"action": "reassign", "driver_id": 1,
                  "food_transfer_note": 123},
                 "bad_food_transfer_note")):
            with self.subTest(data=data):
                resp = AdminResolveFrozenJobView().post(
                    SimpleNamespace(data=data, user=None), job_id=999999)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)
        # Clean strings pass through to the normal job lookup.
        resp = AdminResolveFrozenJobView().post(
            SimpleNamespace(
                data={"action": "fail", "reason": "customer gone"},
                user=None),
            job_id=999999)
        self.assertNotIn(resp.data.get("code"),
                         ("bad_reason", "bad_food_transfer_note"))
