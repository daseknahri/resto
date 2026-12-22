"""Kepoli next13 Track C: admin customer PATCH atomicity + address prune.

Fresh: AdminCustomerDetailView PATCH saved is_suspended BEFORE
validating name/phone/email, so a PATCH that answered 400 (bad
email) had already suspended the customer/driver; and
name/phone/email lists were str()-coerced into the identity row
("['x']"). Validate everything strict before any save/audit.
Carried (history addresses blanked at read): the 30-day driver
history expiry only blanked delivery_address in the serializer --
the exact address, pin and dropoff detail stayed in the DB
forever. New prune_driver_history_addresses command blanks them
for terminal jobs ended >30 days ago (dry-run supported, bounded
batch); recent and in-flight jobs are untouched.
Wallet OFF.
"""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate


class AdminCustomerPatchAtomicTests(SimpleTestCase):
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
                patch("accounts.views.log_admin_action"):
            cust_m.objects.get.return_value = customer
            cust_m.objects.filter.return_value.exclude.return_value.exists.return_value = False
            resp = AdminCustomerDetailView.as_view()(req, customer_id=7)
        return resp, customer, audit_m

    def test_bad_profile_field_400_no_suspend_saved(self):
        resp, customer, audit_m = self._patch(
            {"is_suspended": True, "email": "not-an-email"})
        self.assertEqual(resp.status_code, 400)
        customer.save.assert_not_called()
        audit_m.assert_not_called()
        self.assertFalse(customer.is_suspended)

    def test_list_identity_fields_400_no_save(self):
        for data in ({"name": ["x"]}, {"phone": ["+2126"]},
                     {"email": ["a@b.ma"]},
                     {"is_suspended": True, "name": ["x"]}):
            with self.subTest(data=data):
                resp, customer, audit_m = self._patch(data)
                self.assertEqual(resp.status_code, 400)
                customer.save.assert_not_called()
                audit_m.assert_not_called()

    def test_valid_patch_still_applies(self):
        resp, customer, _audit = self._patch(
            {"is_suspended": True, "name": "New Name"})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(customer.is_suspended)
        self.assertEqual(customer.name, "New Name")
        self.assertFalse(customer.is_driver_online)


class PruneDriverHistoryAddressesTests(TransactionTestCase):
    def _job(self, order, status, **kw):
        from accounts.models import DeliveryJob

        defaults = dict(
            tenant_id=7, order_number=order, status=status,
            pickup_address="Restaurant, Tangier",
            delivery_address="12 Rue Exacte, Tangier",
            delivery_lat=35.78, delivery_lng=-5.81,
            dropoff_quarter="Medina", dropoff_landmark="blue door",
            dropoff_floor="2", dropoff_instructions="call on arrival")
        defaults.update(kw)
        return DeliveryJob.objects.create(**defaults)

    def test_prune_blanks_old_terminal_only(self):
        from accounts.models import DeliveryJob
        from django.core.management import call_command

        now = timezone.now()
        old = self._job("N13C-OLD", DeliveryJob.Status.DELIVERED,
                        delivered_at=now - timedelta(days=40))
        legacy = self._job("N13C-LEG", DeliveryJob.Status.FAILED,
                           failed_at=None)
        DeliveryJob.objects.filter(pk=legacy.pk).update(
            created_at=now - timedelta(days=40))
        recent = self._job("N13C-NEW", DeliveryJob.Status.DELIVERED,
                           delivered_at=now - timedelta(days=2))
        inflight = self._job("N13C-FLY", DeliveryJob.Status.PICKED_UP)
        DeliveryJob.objects.filter(pk=inflight.pk).update(
            created_at=now - timedelta(days=40))

        call_command("prune_driver_history_addresses", "--dry-run")
        old.refresh_from_db()
        self.assertEqual(old.delivery_address, "12 Rue Exacte, Tangier")

        call_command("prune_driver_history_addresses")
        for job in (old, legacy):
            job.refresh_from_db()
            self.assertEqual(job.delivery_address, "")
            self.assertIsNone(job.delivery_lat)
            self.assertIsNone(job.delivery_lng)
            self.assertEqual(job.dropoff_quarter, "")
            self.assertEqual(job.dropoff_landmark, "")
            self.assertEqual(job.dropoff_floor, "")
            self.assertEqual(job.dropoff_instructions, "")
            # Restaurant pickup is public business data, kept.
            self.assertEqual(job.pickup_address, "Restaurant, Tangier")
        for job in (recent, inflight):
            job.refresh_from_db()
            self.assertEqual(job.delivery_address, "12 Rue Exacte, Tangier")
