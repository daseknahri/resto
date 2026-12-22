"""
Tests for misc admin/owner views:
  - RepairTenantLinkView        POST /api/repair-tenant-link/
  - AdminWalletListView         GET  /api/admin/wallets/
  - AdminCreateDeliveryJobView  POST /api/admin/delivery-jobs/

All tests are unit-level (SimpleTestCase + mocks — no real DB).
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.db import IntegrityError

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.views import RepairTenantLinkView, AdminCreateDeliveryJobView
from menu.views import AdminWalletListView
from accounts.models import User


# ── Helpers ───────────────────────────────────────────────────────────────────

def _admin():
    u = MagicMock()
    u.__class__ = User
    u.is_authenticated = True
    u.is_platform_admin = True
    u.is_superuser = True
    u.is_staff = True
    return u


def _non_admin():
    u = MagicMock()
    u.__class__ = User
    u.is_authenticated = True
    u.is_platform_admin = False
    u.is_superuser = False
    u.is_staff = False
    return u


def _owner_user(tenant_id=None):
    u = MagicMock(spec=User)
    u.__class__ = User
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.tenant = None
    u.id = 5
    u.email = "owner@example.com"
    u.Roles = User.Roles
    return u


def _tenant(tenant_id=1, schema_name="tenant1"):
    return SimpleNamespace(id=tenant_id, schema_name=schema_name)


def _make_job(pk=1):
    j = MagicMock()
    j.pk = pk
    j.id = pk
    j.status = "searching"
    j.driver = None
    j.tenant_id = 1
    j.order_number = "ORD-001"
    j.delivery_address = "123 St"
    j.pickup_address = "456 Ave"
    j.delivery_lat = None
    j.delivery_lng = None
    j.pickup_lat = None
    j.pickup_lng = None
    j.delivery_fee = "5.00"
    j.driver_payout = "3.00"
    j.assigned_at = None
    j.picked_up_at = None
    j.delivered_at = None
    j.failed_at = None
    j.is_terminal = False
    j.customer_driver_rating = None
    j.customer_driver_note = ""
    j.driver_customer_rating = None
    j.driver_customer_note = ""
    j.restaurant_driver_rating = None
    j.restaurant_driver_note = ""
    j.created_at = MagicMock()
    j.created_at.isoformat.return_value = "2026-05-01T10:00:00+00:00"
    return j


# ── RepairTenantLinkView ──────────────────────────────────────────────────────

class RepairTenantLinkViewTests(SimpleTestCase):
    """M-16: the repair is platform-admin-only — the old self-service caller
    (a dangling owner claiming the request tenant) is now refused."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = RepairTenantLinkView.as_view()

    def _post(self, user=None, data=None):
        req = self.factory.post(
            "/api/repair-tenant-link/",
            data if data is not None else {"user_id": 5, "tenant_id": 1},
            format="json",
        )
        req.user = user or _admin()
        return self.view(req)

    def _mocks(self, target, tenant):
        """Patch User.objects.get -> target, Tenant.objects.get -> tenant."""
        user_patcher = patch("accounts.models.User.objects")
        tenant_patcher = patch("tenancy.models.Tenant.objects")
        mock_user_objs = user_patcher.start()
        mock_tenant_objs = tenant_patcher.start()
        self.addCleanup(user_patcher.stop)
        self.addCleanup(tenant_patcher.stop)
        mock_user_objs.get.return_value = target
        mock_tenant_objs.get.return_value = tenant
        return mock_user_objs, mock_tenant_objs

    def test_non_admin_returns_403(self):
        resp = self._post(user=_non_admin())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_dangling_owner_cannot_repair_own_link_returns_403(self):
        # The M-16 regression: the old self-service caller is refused.
        resp = self._post(user=_owner_user(tenant_id=None))
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_missing_fields_returns_400(self):
        resp = self._post(data={})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "missing_fields")

    def test_user_not_found_returns_404(self):
        with patch("accounts.models.User.objects") as mock_user_objs:
            mock_user_objs.get.side_effect = User.DoesNotExist
            resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(resp.data["code"], "user_not_found")

    def test_tenant_not_found_returns_404(self):
        from tenancy.models import Tenant

        target = _owner_user(tenant_id=None)
        with patch("accounts.models.User.objects") as mock_user_objs:
            mock_user_objs.get.return_value = target
            with patch("tenancy.models.Tenant.objects") as mock_tenant_objs:
                mock_tenant_objs.get.side_effect = Tenant.DoesNotExist
                resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(resp.data["code"], "tenant_not_found")

    def test_non_owner_target_returns_400(self):
        target = _owner_user(tenant_id=None)
        target.role = User.Roles.TENANT_STAFF
        self._mocks(target, _tenant())
        resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "not_owner")

    def test_already_linked_returns_200(self):
        target = _owner_user(tenant_id=1)  # already has tenant_id
        self._mocks(target, _tenant())
        with patch("accounts.views.serialize_user_session", return_value={"id": 5}):
            resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["detail"], "Already linked.")

    def test_conflict_if_another_owner_exists_returns_409(self):
        target = _owner_user(tenant_id=None)
        other_owner = MagicMock()
        mock_user_objs, _ = self._mocks(target, _tenant())
        mock_user_objs.filter.return_value.exclude.return_value.first.return_value = other_owner
        resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["code"], "conflict")

    def test_successful_repair_links_tenant_returns_200_and_audits(self):
        target = _owner_user(tenant_id=None)
        tenant = _tenant()
        mock_user_objs, _ = self._mocks(target, tenant)
        mock_user_objs.filter.return_value.exclude.return_value.first.return_value = None
        with patch("accounts.views.serialize_user_session", return_value={"id": 5}), patch(
            "accounts.views.log_admin_action"
        ) as mock_log:
            resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["detail"], "Tenant link repaired.")
        self.assertEqual(target.tenant, tenant)
        target.save.assert_called_once_with(update_fields=["tenant"])
        mock_log.assert_called_once()
        self.assertEqual(mock_log.call_args[1]["action"], "tenant_owner_linked")


# ── AdminWalletListView ───────────────────────────────────────────────────────

class AdminWalletListViewTests(SimpleTestCase):
    def setUp(self):
        # The view is behind AdminPIIThrottle (cache-backed): start each test with a clean bucket
        # so accumulated hits can never 429 a test (see test-throttle-cache-accumulation).
        from django.core.cache import cache
        cache.clear()
        # The PII read audit writes an AdminAuditLog row; stub it so SimpleTestCase never
        # touches the DB (and so tests can assert on the call).
        patcher = patch("menu.views.log_admin_action")
        self.mock_log = patcher.start()
        self.addCleanup(patcher.stop)
        self.factory = APIRequestFactory()
        self.view = AdminWalletListView.as_view()

    def _get(self, user=None, params=None):
        req = self.factory.get("/api/admin/wallets/", params or {})
        req.user = user or _admin()
        return self.view(req)

    def _empty_get(self, user=None, params=None):
        """GET against an empty mocked Customer queryset."""
        with patch("accounts.models.Customer") as mock_cust:
            qs = MagicMock()
            mock_cust.objects.filter.return_value.order_by.return_value = qs
            qs.filter.return_value = qs  # a ?search= narrows the queryset again
            qs.count.return_value = 0
            qs.__getitem__ = lambda s, k: []
            return self._get(user=user, params=params)

    def test_non_admin_returns_403(self):
        resp = self._get(user=_non_admin())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.mock_log.assert_not_called()

    # ── Audit / throttle completeness (admin PII read) ───────────────────────
    def test_uses_platform_admin_permission_and_pii_throttle(self):
        from accounts.throttles import AdminPIIThrottle
        from sales.permissions import IsPlatformAdmin
        self.assertEqual(AdminWalletListView.permission_classes, [IsPlatformAdmin])
        self.assertIn(AdminPIIThrottle, AdminWalletListView.throttle_classes)

    def test_superuser_without_platform_admin_role_still_allowed(self):
        """IsPlatformAdmin keeps the superuser bypass the inline check had."""
        u = _non_admin()
        u.is_superuser = True
        self.assertEqual(self._empty_get(user=u).status_code, status.HTTP_200_OK)

    def test_platform_admin_who_is_not_superuser_still_allowed(self):
        u = _non_admin()
        u.is_platform_admin = True
        self.assertEqual(self._empty_get(user=u).status_code, status.HTTP_200_OK)

    def test_get_writes_customer_pii_viewed_audit_without_pii(self):
        from sales.models import AdminAuditLog
        resp = self._empty_get(params={"search": "ali", "min_balance": "5", "page": 2})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.mock_log.assert_called_once()
        kwargs = self.mock_log.call_args[1]
        self.assertEqual(kwargs["action"], AdminAuditLog.Actions.CUSTOMER_PII_VIEWED)
        self.assertEqual(kwargs["target_repr"], "wallet_list")
        self.assertEqual(
            kwargs["metadata"],
            {"query": "ali", "min_balance": "5", "count": 0, "page": 2},
        )

    def test_audit_metadata_never_carries_customer_rows(self):
        """Only filters + counts are logged — never a customer's name/email/phone/balance."""
        customer = MagicMock()
        customer.id = 1
        customer.name = "Ali Hassan"
        customer.email = "ali@example.com"
        customer.phone = "0612345678"
        customer.wallet_balance = "50.00"
        with patch("accounts.models.Customer") as mock_cust:
            qs = mock_cust.objects.filter.return_value.order_by.return_value
            qs.count.return_value = 1
            qs.__getitem__ = lambda s, k: [customer]
            self._get()
        flat = repr(self.mock_log.call_args[1]["metadata"])
        for secret in ("Ali Hassan", "ali@example.com", "0612345678", "50.00"):
            self.assertNotIn(secret, flat)

    def test_returns_wallet_list_structure(self):
        customer = MagicMock()
        customer.id = 1
        customer.name = "Ali Hassan"
        customer.email = "ali@example.com"
        customer.phone = "0612345678"
        customer.wallet_balance = "50.00"

        with patch("accounts.models.Customer") as mock_cust:
            qs = mock_cust.objects.filter.return_value.order_by.return_value
            qs.count.return_value = 1
            qs.__getitem__ = lambda s, k: [customer]
            resp = self._get()

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("total", resp.data)
        self.assertIn("results", resp.data)
        self.assertIn("page", resp.data)
        self.assertEqual(resp.data["results"][0]["name"], "Ali Hassan")
        self.assertEqual(resp.data["results"][0]["email"], "ali@example.com")

    def test_empty_results(self):
        with patch("accounts.models.Customer") as mock_cust:
            qs = MagicMock()
            mock_cust.objects.filter.return_value.order_by.return_value = qs
            qs.count.return_value = 0
            qs.__getitem__ = lambda s, k: []
            resp = self._get()

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["total"], 0)
        self.assertEqual(resp.data["results"], [])

    def test_pagination_params(self):
        with patch("accounts.models.Customer") as mock_cust:
            qs = MagicMock()
            mock_cust.objects.filter.return_value.order_by.return_value = qs
            qs.count.return_value = 0
            qs.__getitem__ = lambda s, k: []
            resp = self._get(params={"page": 2, "page_size": 10})

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["page"], 2)
        self.assertEqual(resp.data["page_size"], 10)

    def test_min_balance_filter(self):
        with patch("accounts.models.Customer") as mock_cust:
            qs = MagicMock()
            mock_cust.objects.filter.return_value.order_by.return_value = qs
            qs.count.return_value = 0
            qs.__getitem__ = lambda s, k: []
            resp = self._get(params={"min_balance": "10.00"})

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # min_balance filter is applied in the queryset
        mock_cust.objects.filter.assert_called()


# ── AdminCreateDeliveryJobView ────────────────────────────────────────────────

class AdminCreateDeliveryJobViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = AdminCreateDeliveryJobView.as_view()
        # R11-D4: the create gate reads the tenant-schema order; the
        # pre-existing tests drive the view with a mocked DeliveryJob and
        # no order row, so default the read to a live delivery order.
        self._read_order = patch("accounts.views._read_admin_order",
                                 return_value=("ready", "delivery"))
        self._read_order.start()
        self.addCleanup(self._read_order.stop)
        # Next7-C P1 gate: fixture tenant is delivery-tier (P2+);
        # mocked Tenant rows carry no plan and would fail-close to P1.
        self._not_p1 = patch("accounts.views._tenant_is_p1",
                             return_value=False)
        self._not_p1.start()
        self.addCleanup(self._not_p1.stop)

    def _post(self, data, user=None):
        req = self.factory.post("/api/admin/delivery-jobs/", data, format="json")
        req.user = user or _admin()
        return self.view(req)

    def test_non_admin_returns_403(self):
        resp = self._post(
            {"tenant_id": 1, "order_number": "ORD-001"},
            user=_non_admin(),
        )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_missing_tenant_id_returns_400(self):
        resp = self._post({"order_number": "ORD-001"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_missing_order_number_returns_400(self):
        resp = self._post({"tenant_id": 1})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_duplicate_job_returns_409(self):
        with patch("accounts.models.DeliveryJob") as mock_dj:
            mock_dj.objects.filter.return_value.exists.return_value = True
            resp = self._post({"tenant_id": 1, "order_number": "ORD-001"})
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)

    def test_create_race_returns_409_not_500(self):
        """R8-26: the second create in a double-submit race hits the unique
        (tenant_id, order_number) constraint — the endpoint must answer
        409 with the same "already exists" body, never a 500."""
        with patch("accounts.models.DeliveryJob") as mock_dj:
            mock_dj.objects.filter.return_value.exists.return_value = False
            mock_dj.objects.create.side_effect = IntegrityError("duplicate key")
            resp = self._post({
                "tenant_id": 1,
                "order_number": "ORD-NEW",
                "delivery_address": "123 Main St",
                "pickup_address": "456 Kitchen Ave",
            })
        self.assertEqual(resp.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(resp.data["detail"], "A delivery job already exists for this order.")

    def test_double_submit_one_201_one_409(self):
        """R8-26: two concurrent POSTs for the same order → one 201, one
        409 (never a 500); exactly one DeliveryJob is created."""
        job = _make_job()
        with patch("accounts.models.DeliveryJob") as mock_dj:
            mock_dj.objects.filter.return_value.exists.return_value = False
            mock_dj.objects.create.side_effect = [job, IntegrityError("duplicate key")]
            with patch("accounts.views._serialize_delivery_job", return_value={"id": 1}):
                first = self._post({
                    "tenant_id": 1,
                    "order_number": "ORD-NEW",
                    "delivery_address": "123 Main St",
                    "pickup_address": "456 Kitchen Ave",
                })
                second = self._post({
                    "tenant_id": 1,
                    "order_number": "ORD-NEW",
                    "delivery_address": "123 Main St",
                    "pickup_address": "456 Kitchen Ave",
                })
        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        self.assertEqual(second.status_code, status.HTTP_409_CONFLICT)
        # Two attempts, one successful create: exactly one job exists.
        self.assertEqual(mock_dj.objects.create.call_count, 2)

    def test_creates_job_returns_201(self):
        job = _make_job()
        with patch("accounts.models.DeliveryJob") as mock_dj:
            mock_dj.objects.filter.return_value.exists.return_value = False
            mock_dj.objects.create.return_value = job
            with patch("accounts.views._serialize_delivery_job", return_value={"id": 1}):
                resp = self._post({
                    "tenant_id": 1,
                    "order_number": "ORD-NEW",
                    "delivery_address": "123 Main St",
                    "pickup_address": "456 Kitchen Ave",
                })
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

    def test_scheduled_order_skips_broadcast_push(self):
        """R9-07: admin creates a job for an order that still reads SCHEDULED
        → 201 (the job is created), but no broadcast push goes out — nobody
        can accept it (R8-24), so the push would summon drivers to a phantom
        job. start_dispatch is already a no-op there via R8-24."""
        job = _make_job()
        with patch("accounts.models.DeliveryJob") as mock_dj, \
                patch("accounts.dispatch._order_is_scheduled", return_value=True), \
                patch("accounts.push.push_new_job_to_drivers") as mock_push:
            mock_dj.objects.filter.return_value.exists.return_value = False
            mock_dj.objects.create.return_value = job
            with patch("accounts.views._serialize_delivery_job", return_value={"id": 1}):
                resp = self._post({
                    "tenant_id": 1,
                    "order_number": "ORD-NEW",
                    "delivery_address": "123 Main St",
                    "pickup_address": "456 Kitchen Ave",
                })
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        mock_push.assert_not_called()

    def test_live_order_still_broadcasts(self):
        """R9-07 control: a live (non-SCHEDULED) order → 201 and the broadcast
        push fires exactly once, as today."""
        job = _make_job()
        with patch("accounts.models.DeliveryJob") as mock_dj, \
                patch("accounts.dispatch._order_is_scheduled", return_value=False), \
                patch("accounts.driver_realtime.offer_payload",
                      return_value={"job_id": 1}) as mock_offer, \
                patch("accounts.push.push_new_job_to_drivers") as mock_push:
            mock_dj.objects.filter.return_value.exists.return_value = False
            mock_dj.objects.create.return_value = job
            with patch("accounts.views._serialize_delivery_job", return_value={"id": 1}):
                resp = self._post({
                    "tenant_id": 1,
                    "order_number": "ORD-NEW",
                    "delivery_address": "123 Main St",
                    "pickup_address": "456 Kitchen Ave",
                })
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        # Next6-C: job-scoped broadcast -- offer payload carries the
        # stale/declined/released/owner/COD exclusions + dedupe.
        mock_offer.assert_called_once_with(job)
        mock_push.assert_called_once_with(None, offer={"job_id": 1})


    def test_create_stamps_food_ready(self):
        """R12-D05: admin creates a job for a CONFIRMED order with an ETA →
        the food-ready stamp fires with the order's ready minutes."""
        from types import SimpleNamespace
        job = _make_job()
        tenant = SimpleNamespace(id=1, schema_name="resto1")
        order = MagicMock()
        order.order_number = "ORD-NEW"
        with patch("accounts.models.DeliveryJob") as mock_dj, \
                patch("tenancy.models.Tenant") as mock_tenant, \
                patch("menu.models.Order") as mock_order_m, \
                patch("django_tenants.utils.schema_context"), \
                patch("menu.views._delivery_job_ready_minutes", return_value=25), \
                patch("accounts.delivery_service.set_delivery_job_food_ready") as mirror:
            mock_dj.objects.filter.return_value.exists.return_value = False
            mock_dj.objects.create.return_value = job
            mock_tenant.objects.filter.return_value.select_related.return_value.first.return_value = tenant
            mock_order_m.objects.filter.return_value.first.return_value = order
            with patch("accounts.views._serialize_delivery_job", return_value={"id": 1}):
                resp = self._post({
                    "tenant_id": 1,
                    "order_number": "ORD-NEW",
                    "delivery_address": "123 Main St",
                    "pickup_address": "456 Kitchen Ave",
                })
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        mirror.assert_called_once_with(1, "ORD-NEW", 25)

    def test_create_stamp_failure_is_best_effort(self):
        """R12-D05: the food-ready stamp failing must never fail the create."""
        job = _make_job()
        with patch("accounts.models.DeliveryJob") as mock_dj, \
                patch("tenancy.models.Tenant") as mock_tenant, \
                patch("accounts.delivery_service.set_delivery_job_food_ready") as mirror:
            mock_dj.objects.filter.return_value.exists.return_value = False
            mock_dj.objects.create.return_value = job
            mock_tenant.objects.filter.side_effect = Exception("tenant down")
            with patch("accounts.views._serialize_delivery_job", return_value={"id": 1}):
                resp = self._post({
                    "tenant_id": 1,
                    "order_number": "ORD-NEW",
                    "delivery_address": "123 Main St",
                    "pickup_address": "456 Kitchen Ave",
                })
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        mirror.assert_not_called()
    def test_order_number_uppercased(self):
        job = _make_job()
        with patch("accounts.models.DeliveryJob") as mock_dj:
            mock_dj.objects.filter.return_value.exists.return_value = False
            mock_dj.objects.create.return_value = job
            with patch("accounts.views._serialize_delivery_job", return_value={"id": 1}):
                self._post({
                    "tenant_id": 1,
                    "order_number": "ord-lowercase",
                })
        _, kwargs = mock_dj.objects.create.call_args
        self.assertEqual(kwargs["order_number"], "ORD-LOWERCASE")
