"""Kepoli next14 Track C: admin suspend/driver strict + doc-notify dedupe.

Fresh: AdminCustomerDetailView PATCH bool()-coerced is_suspended /
is_driver -- "false" SUSPENDED the customer/driver (and took them
offline) or made a non-driver a driver, the exact opposite of the
admin's intent, saved + audited. Strict boolean, 400 before any
save/audit (parity with the next13 profile-leg validation).
Carried (doc-notify rate): check_car_doc_expiry's 12-14 day warning
window re-pushed the same licence/insurance warning on up to 3
consecutive daily runs. One warning per (driver, doc, expiry date)
via a cache claim; a failed/undelivered push releases the claim so
the next daily run retries inside the window.
Wallet OFF.
"""
import datetime
from io import StringIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory, force_authenticate


class AdminCustomerBoolStrictTests(SimpleTestCase):
    def _patch(self, data):
        from accounts.views import AdminCustomerDetailView

        customer = SimpleNamespace(
            id=7, pk=7, name="Old", phone="+212600000000",
            email="old@example.ma", is_suspended=False, is_driver=True,
            is_driver_online=True, phone_digits="600000000",
            save=MagicMock())
        req = APIRequestFactory().patch(
            "/api/admin/customers/7/", data, format="json")
        force_authenticate(req, user=SimpleNamespace(
            is_authenticated=True, is_superuser=True, is_staff=True,
            is_platform_admin=True, id=1, pk=1))
        with patch("accounts.views.Customer") as cust_m, \
                patch("accounts.views._audit_customer_action") as audit_m, \
                patch("accounts.views.log_admin_action") as log_m, \
                patch("accounts.views._reopen_driver_delivery_jobs",
                      return_value=[]) as reopen_m:
            cust_m.objects.get.return_value = customer
            cust_m.objects.filter.return_value.exclude.return_value \
                .exists.return_value = False
            resp = AdminCustomerDetailView.as_view()(req, customer_id=7)
        return resp, customer, audit_m, log_m, reopen_m

    def test_false_string_suspend_or_driver_400_no_save(self):
        for data in (
            {"is_suspended": "false"},
            {"is_suspended": 0},
            {"is_driver": "false"},
            {"is_driver": 1},
            {"is_suspended": "false", "name": "New"},
        ):
            with self.subTest(data=data):
                resp, customer, audit_m, log_m, reopen_m = self._patch(data)
                self.assertEqual(resp.status_code, 400)
                customer.save.assert_not_called()
                audit_m.assert_not_called()
                log_m.assert_not_called()
                reopen_m.assert_not_called()
                self.assertFalse(customer.is_suspended)
                self.assertTrue(customer.is_driver)
                self.assertTrue(customer.is_driver_online)

    def test_real_bools_still_apply(self):
        resp, customer, _a, _l, _r = self._patch({"is_suspended": True})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(customer.is_suspended)
        self.assertFalse(customer.is_driver_online)
        resp, customer, _a, _l, reopen_m = self._patch(
            {"is_driver": False})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(customer.is_driver)
        reopen_m.assert_called_once()


class DocExpiryWarningDedupeTests(SimpleTestCase):
    def _run(self, driver, push):
        from accounts.management.commands.check_car_doc_expiry import (
            Command)

        cmd = Command()
        cmd.stdout = StringIO()
        cmd.stderr = StringIO()
        with patch("accounts.push.send_driver_doc_expiry_push_sync",
                   push), \
                patch("django_tenants.utils.schema_context") as ctx_m, \
                patch("accounts.models.Customer") as cust_m:
            ctx_m.return_value.__enter__ = lambda s: s
            ctx_m.return_value.__exit__ = MagicMock(return_value=False)
            # Expire + de-approval retry sweeps empty, warning sweep has driver.
            cust_m.objects.filter.return_value.filter.side_effect = [
                [], [], [driver]]
            cmd.handle(dry_run=False)
        return cmd.stdout.getvalue()

    def _driver(self):
        today = datetime.date.today()
        return MagicMock(
            id=11, driver_car_approved=True,
            driver_licence_expiry=today + datetime.timedelta(days=13),
            driver_insurance_expiry=None)

    def test_warning_sent_once_per_expiry(self):
        from django.core.cache import cache

        cache.clear()
        push = MagicMock(return_value=1)
        driver = self._driver()
        self._run(driver, push)
        self._run(driver, push)
        self.assertEqual(push.call_count, 1)

    def test_failed_warning_releases_claim_for_retry(self):
        from django.core.cache import cache

        cache.clear()
        driver = self._driver()
        self._run(driver, MagicMock(return_value=0))
        push = MagicMock(return_value=1)
        self._run(driver, push)
        self.assertEqual(push.call_count, 1)
        # And now it is claimed: a third run does not re-push.
        self._run(driver, push)
        self.assertEqual(push.call_count, 1)
