"""
Tests for OwnerDriverListView — GET /api/owner/drivers/ (GAP-5).

The owner-only directory of approved platform drivers: the discovery surface
for driver wallets. A driver with no orders, no jobs and no wallet activity
yet (e.g. a newly approved driver with a zero balance) has no tenant-scoped
row anywhere, so no order/job-derived list can surface them — this directory
can, because drivers are platform workforce (admin-vetted), not customers of
one restaurant.

All tests are unit-level (SimpleTestCase + mocks — no real DB).
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from menu.views import OwnerDriverListView
from accounts.models import User


def _owner(tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.Roles = User.Roles
    return u


def _outsider(tenant_id=99):
    """User from a different tenant (id=99) vs the request tenant (id=1)."""
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.Roles = User.Roles
    return u


def _tenant(tenant_id=1):
    return SimpleNamespace(id=tenant_id)


def _driver(driver_id, name, vehicle="", online=True):
    return SimpleNamespace(
        id=driver_id, name=name, driver_vehicle=vehicle, is_driver_online=online,
    )


class OwnerDriverListViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerDriverListView.as_view()

    def _get(self, params=None, user=None, tenant=None):
        req = self.factory.get("/api/owner/drivers/", params or {}, format="json")
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req)

    def _qs(self, mock_customer_objs, drivers, total=None):
        """Wire the Customer queryset chain: filter -> order_by -> (filter) -> page."""
        qs = MagicMock()
        qs.order_by.return_value = qs
        qs.filter.return_value = qs
        qs.exclude.return_value = qs
        qs.count.return_value = len(drivers) if total is None else total
        qs.__getitem__.return_value = drivers
        mock_customer_objs.filter.return_value = qs
        # Next3-C: base is can_work_qs(Customer.objects.all()).
        mock_customer_objs.all.return_value = qs
        return qs

    def _no_jobs(self, mock_job_objs, counts=None):
        mock_job_objs.filter.return_value.values.return_value.annotate.return_value = (
            counts or []
        )

    def test_outsider_tenant_returns_403(self):
        resp = self._get(user=_outsider())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    @patch("accounts.models.DeliveryJob.objects")
    @patch("accounts.models.Customer.objects")
    def test_empty_directory_returns_200(self, mock_customer_objs, mock_job_objs):
        self._qs(mock_customer_objs, [])
        self._no_jobs(mock_job_objs)
        resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["total"], 0)
        self.assertEqual(resp.data["drivers"], [])
        self.assertEqual(resp.data["page"], 1)
        self.assertEqual(resp.data["page_size"], 50)

    @patch("accounts.models.DeliveryJob.objects")
    @patch("accounts.models.Customer.objects")
    def test_lists_approved_drivers_with_jobs_here(self, mock_customer_objs, mock_job_objs):
        """GAP-5: the working driver (jobs here) AND the zero-balance driver (no
        jobs anywhere) both appear — the directory is the discovery surface the
        test pass was missing."""
        drivers = [_driver(15, "Test Driver", "Motorbike - TEST-01"), _driver(16, "Test Driver Zero", "Motorbike - TEST-00", online=False)]
        self._qs(mock_customer_objs, drivers)
        self._no_jobs(mock_job_objs, counts=[{"driver_id": 15, "c": 7}])
        resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["total"], 2)
        rows = resp.data["drivers"]
        self.assertEqual(rows[0]["id"], 15)
        self.assertEqual(rows[0]["name"], "Test Driver")
        self.assertEqual(rows[0]["driver_vehicle"], "Motorbike - TEST-01")
        self.assertTrue(rows[0]["is_driver_online"])
        self.assertEqual(rows[0]["delivery_jobs_here"], 7)
        self.assertEqual(rows[1]["id"], 16)
        self.assertEqual(rows[1]["delivery_jobs_here"], 0)
        self.assertFalse(rows[1]["is_driver_online"])
        # Discovery surface only: no contact PII and no balance in the list.
        for row in rows:
            self.assertNotIn("phone", row)
            self.assertNotIn("email", row)
            self.assertNotIn("wallet_balance", row)

    @patch("accounts.models.DeliveryJob.objects")
    @patch("accounts.models.Customer.objects")
    def test_only_approved_drivers_listed(self, mock_customer_objs, mock_job_objs):
        """The base filter admits approved drivers only — applicants and
        rejected drivers never appear in the directory."""
        qs = self._qs(mock_customer_objs, [])
        self._no_jobs(mock_job_objs)
        resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # can_work_qs filter carries the approved-driver gate.
        _, kwargs = qs.filter.call_args_list[0]
        self.assertTrue(kwargs.get("is_driver"))
        self.assertTrue(kwargs.get("driver_approved"))

    @patch("accounts.models.DeliveryJob.objects")
    @patch("accounts.models.Customer.objects")
    def test_search_filters_by_name(self, mock_customer_objs, mock_job_objs):
        drivers = [_driver(15, "Test Driver", "Motorbike - TEST-01")]
        qs = self._qs(mock_customer_objs, drivers)
        self._no_jobs(mock_job_objs)
        resp = self._get(params={"search": "test driver"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data["drivers"]), 1)
        name_calls = [
            c for c in qs.filter.call_args_list
            if c.kwargs.get("name__icontains") == "test driver"
        ]
        self.assertEqual(len(name_calls), 1)

    @patch("accounts.models.DeliveryJob.objects")
    @patch("accounts.models.Customer.objects")
    def test_pagination_slices_the_queryset(self, mock_customer_objs, mock_job_objs):
        qs = self._qs(mock_customer_objs, [_driver(16, "Test Driver Zero")], total=2)
        self._no_jobs(mock_job_objs)
        resp = self._get(params={"page": "2", "page_size": "1"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["page"], 2)
        self.assertEqual(resp.data["page_size"], 1)
        qs.__getitem__.assert_called_once_with(slice(1, 2))
