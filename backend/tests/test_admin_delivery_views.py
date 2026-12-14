"""
Tests for admin delivery-related views:
  - AdminDeliveryZoneListCreateView  GET/POST /api/admin/delivery-zones/
  - AdminDeliveryZoneDetailView      GET/PATCH/DELETE /api/admin/delivery-zones/<id>/
  - AdminDriverListView              GET /api/admin/drivers/
  - AdminPlatformAnalyticsView       GET /api/admin/platform-analytics/
  - AdminDeliveryJobListView         GET /api/admin/delivery-jobs/
  - OwnerDeliveryZoneView            GET /api/owner/delivery-zone/
  - OwnerDeliveryRadiusUpdateView    PATCH /api/owner/delivery-radius/

All tests are unit-level (SimpleTestCase + mocks — no real DB).
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.views import (
    AdminDeliveryZoneListCreateView,
    AdminDeliveryZoneDetailView,
    AdminDriverListView,
    AdminPlatformAnalyticsView,
    AdminDeliveryJobListView,
    OwnerDeliveryZoneView,
    OwnerDeliveryRadiusUpdateView,
)
from accounts.models import User
from sales.models import AdminAuditLog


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
    return u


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
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.Roles = User.Roles
    return u


def _tenant(tenant_id=1, schema_name="tenant1"):
    return SimpleNamespace(id=tenant_id, schema_name=schema_name)


def _make_zone(zone_id=1):
    z = MagicMock()
    z.id = zone_id
    z.name = "Downtown"
    z.city = "Casablanca"
    z.polygon = [{"lat": 33.5, "lng": -7.6}, {"lat": 33.6, "lng": -7.5}, {"lat": 33.5, "lng": -7.5}]
    z.center_lat = 33.55
    z.center_lng = -7.55
    z.approx_radius_km = 5.0
    z.is_active = True
    z.fee_tiers = []
    z.created_at = MagicMock()
    z.created_at.isoformat.return_value = "2026-01-01T00:00:00+00:00"
    return z


def _sc_mock():
    """schema_context mock for use in with statements."""
    ctx = MagicMock()
    ctx.__enter__ = lambda s: None
    ctx.__exit__ = lambda s, *a: None
    return ctx


# ── AdminDeliveryZoneListCreateView ───────────────────────────────────────────

class AdminDeliveryZoneListCreateViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = AdminDeliveryZoneListCreateView.as_view()

    def _get(self, user=None):
        req = self.factory.get("/api/admin/delivery-zones/")
        req.user = user or _admin()
        return req

    def _post(self, data, user=None):
        req = self.factory.post("/api/admin/delivery-zones/", data, format="json")
        req.user = user or _admin()
        return req

    def test_get_non_admin_returns_403(self):
        req = self._get(user=_non_admin())
        with patch("django_tenants.utils.schema_context", return_value=_sc_mock()):
            resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_post_non_admin_returns_403(self):
        req = self._post({"name": "Zone"}, user=_non_admin())
        with patch("django_tenants.utils.schema_context", return_value=_sc_mock()):
            resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_post_missing_name_returns_400(self):
        req = self._post({
            "city": "Casablanca",
            "polygon": [{"lat": 33.5, "lng": -7.6}, {"lat": 33.6, "lng": -7.5}, {"lat": 33.5, "lng": -7.5}],
        })
        with patch("django_tenants.utils.schema_context", return_value=_sc_mock()):
            resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_post_invalid_polygon_returns_400(self):
        req = self._post({
            "name": "Zone",
            "city": "Casablanca",
            "polygon": [{"lat": 33.5, "lng": -7.6}],  # < 3 points
        })
        with patch("django_tenants.utils.schema_context", return_value=_sc_mock()):
            resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_get_returns_list(self):
        zone = _make_zone()
        req = self._get()
        with patch("accounts.models.DeliveryZone") as mock_dz:
            mock_dz.objects.all.return_value = [zone]
            with patch("django_tenants.utils.schema_context", return_value=_sc_mock()):
                with patch("accounts.views._serialize_zone", side_effect=lambda z: {"id": z.id}):
                    resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIsInstance(resp.data, list)

    def test_post_creates_zone_returns_201(self):
        zone = _make_zone()
        req = self._post({
            "name": "Downtown",
            "city": "Casablanca",
            "polygon": [{"lat": 33.5, "lng": -7.6}, {"lat": 33.6, "lng": -7.5}, {"lat": 33.5, "lng": -7.5}],
        })
        with patch("accounts.models.DeliveryZone") as mock_dz:
            mock_dz.objects.create.return_value = zone
            with patch("django_tenants.utils.schema_context", return_value=_sc_mock()):
                with patch("accounts.views._serialize_zone", side_effect=lambda z: {"id": z.id}):
                    resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

    def test_post_writes_audit_log(self):
        """A delivery zone sets fee_tiers (what customers are charged) — creating one is a
        money-affecting config write that must land in AdminAuditLog."""
        zone = _make_zone()
        req = self._post({
            "name": "Downtown",
            "city": "Casablanca",
            "polygon": [{"lat": 33.5, "lng": -7.6}, {"lat": 33.6, "lng": -7.5}, {"lat": 33.5, "lng": -7.5}],
            "fee_tiers": [{"min_km": 0, "fee": "10"}],
        })
        with patch("accounts.models.DeliveryZone") as mock_dz, \
             patch("accounts.views.log_admin_action") as mock_log:
            mock_dz.objects.create.return_value = zone
            with patch("django_tenants.utils.schema_context", return_value=_sc_mock()):
                with patch("accounts.views._serialize_zone", side_effect=lambda z: {"id": z.id}):
                    resp = self.view(req)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        mock_log.assert_called_once()
        kwargs = mock_log.call_args[1]
        self.assertEqual(kwargs["action"], AdminAuditLog.Actions.DELIVERY_ZONE_CREATED)
        self.assertEqual(kwargs["target_repr"], f"zone:{zone.id}")
        self.assertEqual(kwargs["metadata"]["city"], zone.city)
        self.assertIn("fee_tiers", kwargs["metadata"])


# ── AdminDeliveryZoneDetailView ───────────────────────────────────────────────

class AdminDeliveryZoneDetailViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = AdminDeliveryZoneDetailView.as_view()

    def _get(self, zone_id, user=None):
        req = self.factory.get(f"/api/admin/delivery-zones/{zone_id}/")
        req.user = user or _admin()
        return self.view(req, zone_id=zone_id)

    def _patch(self, zone_id, data, user=None):
        req = self.factory.patch(f"/api/admin/delivery-zones/{zone_id}/", data, format="json")
        req.user = user or _admin()
        return self.view(req, zone_id=zone_id)

    def _delete(self, zone_id, user=None):
        req = self.factory.delete(f"/api/admin/delivery-zones/{zone_id}/")
        req.user = user or _admin()
        return self.view(req, zone_id=zone_id)

    def test_get_non_admin_returns_403(self):
        resp = self._get(1, user=_non_admin())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_delete_non_admin_returns_403(self):
        resp = self._delete(1, user=_non_admin())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_get_not_found_returns_404(self):
        with patch("accounts.models.DeliveryZone") as mock_dz:
            mock_dz.DoesNotExist = Exception
            mock_dz.objects.get.side_effect = mock_dz.DoesNotExist
            with patch("django_tenants.utils.schema_context", return_value=_sc_mock()):
                resp = self._get(999)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_not_found_returns_404(self):
        with patch("accounts.models.DeliveryZone") as mock_dz:
            mock_dz.DoesNotExist = Exception
            mock_dz.objects.get.side_effect = mock_dz.DoesNotExist
            with patch("django_tenants.utils.schema_context", return_value=_sc_mock()):
                resp = self._delete(999)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_get_returns_zone(self):
        zone = _make_zone()
        with patch("accounts.models.DeliveryZone") as mock_dz:
            mock_dz.objects.get.return_value = zone
            with patch("django_tenants.utils.schema_context", return_value=_sc_mock()):
                with patch("accounts.views._serialize_zone", return_value={"id": 1}):
                    resp = self._get(1)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_patch_updates_name_returns_200(self):
        zone = _make_zone()
        with patch("accounts.models.DeliveryZone") as mock_dz:
            mock_dz.objects.get.return_value = zone
            with patch("django_tenants.utils.schema_context", return_value=_sc_mock()):
                with patch("accounts.views._serialize_zone", return_value={"id": 1}):
                    resp = self._patch(1, {"name": "Uptown"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        zone.save.assert_called_once()

    def test_delete_returns_204(self):
        zone = _make_zone()
        with patch("accounts.models.DeliveryZone") as mock_dz:
            mock_dz.objects.get.return_value = zone
            with patch("django_tenants.utils.schema_context", return_value=_sc_mock()):
                resp = self._delete(1)
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT)

    def test_patch_writes_audit_log(self):
        """Editing a zone's fee_tiers changes what customers are charged — must be audited."""
        zone = _make_zone()
        with patch("accounts.models.DeliveryZone") as mock_dz, \
             patch("accounts.views.log_admin_action") as mock_log:
            mock_dz.objects.get.return_value = zone
            with patch("django_tenants.utils.schema_context", return_value=_sc_mock()):
                with patch("accounts.views._serialize_zone", return_value={"id": 1}):
                    resp = self._patch(1, {"fee_tiers": [{"min_km": 0, "fee": "12"}]})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mock_log.assert_called_once()
        kwargs = mock_log.call_args[1]
        self.assertEqual(kwargs["action"], AdminAuditLog.Actions.DELIVERY_ZONE_UPDATED)
        self.assertEqual(kwargs["target_repr"], "zone:1")
        self.assertIn("fee_tiers", kwargs["metadata"]["changed_fields"])

    def test_patch_no_change_does_not_audit(self):
        """A no-op PATCH (no recognized fields) changes nothing, so it writes no audit row."""
        zone = _make_zone()
        with patch("accounts.models.DeliveryZone") as mock_dz, \
             patch("accounts.views.log_admin_action") as mock_log:
            mock_dz.objects.get.return_value = zone
            with patch("django_tenants.utils.schema_context", return_value=_sc_mock()):
                with patch("accounts.views._serialize_zone", return_value={"id": 1}):
                    resp = self._patch(1, {"unknown_field": "x"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        mock_log.assert_not_called()

    def test_delete_writes_audit_log(self):
        """Deleting a zone must be audited (snapshotting the fee schedule it removed)."""
        zone = _make_zone(zone_id=3)
        with patch("accounts.models.DeliveryZone") as mock_dz, \
             patch("accounts.views.log_admin_action") as mock_log:
            mock_dz.objects.get.return_value = zone
            with patch("django_tenants.utils.schema_context", return_value=_sc_mock()):
                resp = self._delete(3)
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT)
        zone.delete.assert_called_once()
        mock_log.assert_called_once()
        kwargs = mock_log.call_args[1]
        self.assertEqual(kwargs["action"], AdminAuditLog.Actions.DELIVERY_ZONE_DELETED)
        self.assertEqual(kwargs["target_repr"], "zone:3")
        self.assertIn("fee_tiers", kwargs["metadata"])


# ── AdminDriverListView ───────────────────────────────────────────────────────

class AdminDriverListViewTests(SimpleTestCase):
    def setUp(self):
        # AdminPIIThrottle is cache-backed: clean bucket per test (no 429 accumulation).
        from django.core.cache import cache
        cache.clear()
        # The KYC-docs read audit writes an AdminAuditLog row; stub it so SimpleTestCase never
        # touches the DB (and so tests can assert on the call).
        patcher = patch("accounts.views.log_admin_action")
        self.mock_log = patcher.start()
        self.addCleanup(patcher.stop)
        self.factory = APIRequestFactory()
        self.view = AdminDriverListView.as_view()

    def _get(self, user=None):
        req = self.factory.get("/api/admin/drivers/")
        req.user = user or _admin()
        return self.view(req)

    def test_non_admin_returns_403(self):
        resp = self._get(user=_non_admin())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_returns_empty_list_when_no_drivers(self):
        with patch("accounts.models.Customer") as mock_cust:
            mock_cust.objects.filter.return_value.order_by.return_value = []
            mock_cust.objects.filter.return_value.count.return_value = 0
            # A2-08 stats chain a second .filter() off the mocked queryset.
            mock_cust.objects.filter.return_value.filter.return_value.count.return_value = 0
            mock_cust.objects.filter.return_value.filter.return_value.filter.return_value.count.return_value = 0
            with patch("accounts.models.DeliveryJob") as mock_dj:
                mock_dj.objects.filter.return_value.count.return_value = 0
                resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Run 8 G3a A2-08: the list is the envelope {results, total, limit, stats}.
        self.assertEqual(resp.data["results"], [])
        self.assertEqual(resp.data["total"], 0)
        self.assertEqual(resp.data["limit"], 200)
        self.assertEqual(resp.data["stats"], {"total": 0, "online": 0, "online_stale": 0, "pending": 0, "total_deliveries": 0})

    def test_returns_driver_list(self):
        driver = MagicMock()
        driver.id = 1
        driver.name = "Ali"
        driver.phone = "0612345678"
        driver.email = "ali@example.com"
        driver.is_driver_online = True
        driver.driver_lat = 33.5
        driver.driver_lng = -7.6
        driver.driver_position_updated_at = None
        driver.created_at = MagicMock()
        driver.created_at.isoformat.return_value = "2026-01-01T00:00:00+00:00"

        with patch("accounts.models.Customer") as mock_cust:
            mock_cust.objects.filter.return_value.order_by.return_value = [driver]
            mock_cust.objects.filter.return_value.count.return_value = 1
            with patch("accounts.models.DeliveryJob") as mock_dj, \
                 patch("accounts.models.DriverPayout") as mock_dp:
                mock_dj.objects.filter.return_value.values.return_value.annotate.return_value = []
                mock_dj.objects.filter.return_value.count.return_value = 0
                mock_dp.objects.filter.return_value.values.return_value.annotate.return_value = []
                resp = self._get()

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Run 8 G3a A2-08: the list is the envelope {results, total, limit, stats}.
        self.assertEqual(len(resp.data["results"]), 1)
        self.assertEqual(resp.data["results"][0]["name"], "Ali")
        self.assertEqual(resp.data["total"], 1)
        self.assertEqual(resp.data["limit"], 200)

    def test_response_shape(self):
        driver = MagicMock()
        driver.id = 1
        driver.name = "Ali"
        driver.phone = "0612345678"
        driver.email = "ali@example.com"
        driver.is_driver_online = False
        driver.driver_lat = None
        driver.driver_lng = None
        driver.driver_position_updated_at = None
        driver.created_at = MagicMock()
        driver.created_at.isoformat.return_value = "2026-01-01T00:00:00+00:00"

        with patch("accounts.models.Customer") as mock_cust:
            mock_cust.objects.filter.return_value.order_by.return_value = [driver]
            mock_cust.objects.filter.return_value.count.return_value = 1
            with patch("accounts.models.DeliveryJob") as mock_dj, \
                 patch("accounts.models.DriverPayout") as mock_dp:
                mock_dj.objects.filter.return_value.values.return_value.annotate.return_value = []
                mock_dj.objects.filter.return_value.count.return_value = 0
                mock_dp.objects.filter.return_value.values.return_value.annotate.return_value = []
                resp = self._get()

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Run 8 G3a A2-08: rows live in results; stats are computed over the full set.
        d = resp.data["results"][0]
        self.assertEqual(set(resp.data["stats"]), {"total", "online", "online_stale", "pending", "total_deliveries"})
        for field in ("id", "name", "phone", "email", "is_online", "driver_lat", "driver_lng",
                      "total_jobs", "completed_jobs", "avg_rating"):
            self.assertIn(field, d, f"Missing field: {field}")

    # ── Audit / throttle completeness (KYC docs + phone/email/GPS) ───────────
    def test_has_pii_throttle(self):
        from accounts.throttles import AdminPIIThrottle
        self.assertIn(AdminPIIThrottle, AdminDriverListView.throttle_classes)

    def test_non_admin_403_writes_no_audit(self):
        self._get(user=_non_admin())
        self.mock_log.assert_not_called()

    def test_get_writes_car_docs_viewed_audit_with_count_only(self):
        """The payload carries licence/insurance URLs + contact + GPS, so every read is audited
        under CAR_DOCS_VIEWED — and the audit row itself must hold no driver PII."""
        driver = MagicMock()
        driver.id = 1
        driver.name = "Ali"
        driver.phone = "0612345678"
        driver.email = "ali@example.com"
        driver.driver_licence_url = "https://files.example/licence-secret.jpg"
        driver.driver_insurance_url = "https://files.example/insurance-secret.jpg"
        driver.is_driver_online = False
        driver.driver_lat = None
        driver.driver_lng = None
        driver.driver_position_updated_at = None
        driver.created_at = MagicMock()
        driver.created_at.isoformat.return_value = "2026-01-01T00:00:00+00:00"

        with patch("accounts.models.Customer") as mock_cust:
            mock_cust.objects.filter.return_value.order_by.return_value = [driver]
            with patch("accounts.models.DeliveryJob") as mock_dj, \
                 patch("accounts.models.DriverPayout") as mock_dp:
                mock_dj.objects.filter.return_value.values.return_value.annotate.return_value = []
                mock_dp.objects.filter.return_value.values.return_value.annotate.return_value = []
                resp = self._get()

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.mock_log.assert_called_once()
        kwargs = self.mock_log.call_args[1]
        self.assertEqual(kwargs["action"], AdminAuditLog.Actions.CAR_DOCS_VIEWED)
        self.assertEqual(kwargs["target_repr"], "admin:driver_list")
        self.assertEqual(kwargs["metadata"], {"count": 1})
        flat = repr(kwargs)
        for secret in ("0612345678", "ali@example.com", "licence-secret", "insurance-secret"):
            self.assertNotIn(secret, flat)

    def test_empty_list_is_still_audited(self):
        with patch("accounts.models.Customer") as mock_cust:
            mock_cust.objects.filter.return_value.order_by.return_value = []
            with patch("accounts.models.DeliveryJob"):
                self._get()
        self.mock_log.assert_called_once()
        self.assertEqual(self.mock_log.call_args[1]["metadata"], {"count": 0})


# ── AdminPlatformAnalyticsView ────────────────────────────────────────────────

class AdminPlatformAnalyticsViewTests(SimpleTestCase):
    def setUp(self):
        # The view now caches its aggregate payload under a single global key. Clear it before
        # each test so a payload built from another test's mocks can't be served here (the known
        # "DB tests on cached endpoints must cache.clear() in setUp" pattern).
        from django.core.cache import cache
        cache.clear()
        self.factory = APIRequestFactory()
        self.view = AdminPlatformAnalyticsView.as_view()

    def _get(self, user=None):
        req = self.factory.get("/api/admin/platform-analytics/")
        req.user = user or _admin()
        return self.view(req)

    def test_non_admin_returns_403(self):
        resp = self._get(user=_non_admin())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_returns_analytics_structure(self):
        _zero_agg = {"total": 0, "delivered": 0, "failed": 0, "active": 0, "searching": 0,
                     "avg_rating": None, "total_fees": None, "total_payouts": None}
        _zero_zone = {"total": 0, "active": 0}
        _zero_fs = {"total": 0, "active": 0, "total_redemptions": None}
        _zero_wallet = {"total_balance": None}
        _zero_txn = {"total": 0, "total_bonus": None, "total_payments": None}

        with patch("tenancy.models.Tenant") as mock_tenant:
            mock_tenant.objects.all.return_value.count.return_value = 5
            mock_tenant.objects.all.return_value.filter.return_value.count.return_value = 3

            with patch("accounts.models.Customer") as mock_cust:
                mock_cust.objects.count.return_value = 100
                # .filter(is_driver=True).aggregate(...) serves both the driver-count stats
                # (total/online) and driver_owed (Sum wallet_balance -> "s").
                mock_cust.objects.filter.return_value.aggregate.return_value = {
                    "total": 10, "online": 2, "total_balance": None, "s": None,
                }
                mock_cust.objects.aggregate.return_value = {"total_balance": None}

                with patch("accounts.models.DeliveryJob") as mock_dj:
                    mock_dj.objects.aggregate.return_value = _zero_agg
                    mock_dj.objects.exclude.return_value.count.return_value = 0

                    with patch("accounts.models.DeliveryZone") as mock_dz:
                        mock_dz.objects.aggregate.return_value = _zero_zone

                        with patch("accounts.models.PlatformFlashSale") as mock_fs:
                            mock_fs.objects.aggregate.return_value = _zero_fs

                            with patch("accounts.models.WalletTransaction") as mock_wt, \
                                 patch("accounts.models.DriverPayout") as mock_dp, \
                                 patch("accounts.models.RideRequest") as mock_rr:
                                mock_wt.objects.aggregate.return_value = _zero_txn
                                # driver_paid reads CASHOUT rows (Sum amount -> "s").
                                mock_wt.objects.filter.return_value.aggregate.return_value = {"s": None}
                                mock_dp.objects.aggregate.return_value = {"s": None}
                                _zero_ride = {"total": 0, "completed": 0, "cancelled": 0,
                                              "wallet_paid": 0, "fare_gmv": None}
                                mock_rr.objects.aggregate.return_value = _zero_ride
                                mock_rr.objects.exclude.return_value.count.return_value = 0

                                resp = self._get()

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        for section in ("tenants", "customers", "deliveries", "zones", "flash_sales", "wallet", "rides"):
            self.assertIn(section, resp.data, f"Missing section: {section}")


class AdminPlatformAnalyticsDriverOwedTests(SimpleTestCase):
    """OWNER-DECISION #2 (reporting accuracy): the financials block's driver-money figures.

    driver_owed is the platform's ACTUAL liability = the direct Sum of driver wallet balances
    (Customer.filter(is_driver=True).aggregate(Sum("wallet_balance"))), NOT `earned - paid`
    derived from DriverPayout. driver_paid is the total of all CASHOUT wallet transactions
    (both direct payouts and self-service cash-outs), not just DriverPayout rows.
    """

    def setUp(self):
        # The view caches its payload under a single global key; each method here runs the real
        # build with distinct mocks and asserts on the resulting numbers AND on the ORM call_args.
        # Clear the cache so no method is served a prior method's cached build (which would also
        # skip the ORM calls these assertions inspect).
        from django.core.cache import cache
        cache.clear()

    def _run(self, *, driver_wallet_sum, cashout_sum, delivered_earned):
        from decimal import Decimal

        Tenant = MagicMock()
        Tenant.objects.all.return_value.count.return_value = 1
        Tenant.objects.all.return_value.filter.return_value.count.return_value = 1
        Tenant.objects.aggregate.return_value = {"s": Decimal("0")}

        Cust = MagicMock()
        Cust.objects.count.return_value = 5
        # Shared by the driver-count stats (total/online) and driver_owed (Sum wallet_balance -> "s").
        Cust.objects.filter.return_value.aggregate.return_value = {
            "total": 4, "online": 2, "s": driver_wallet_sum,
        }
        Cust.objects.aggregate.return_value = {"total_balance": Decimal("0")}

        DJ = MagicMock()
        DJ.objects.aggregate.return_value = {
            "total": 10, "delivered": 6, "failed": 1, "searching": 1,
            "avg_rating": None, "total_fees": Decimal("0"), "total_payouts": Decimal("0"),
        }
        DJ.objects.exclude.return_value.count.return_value = 2
        # driver_earned: DeliveryJob.filter(status="delivered").aggregate(Sum(driver_payout) -> "s").
        DJ.objects.filter.return_value.aggregate.return_value = {"s": delivered_earned}

        DZone = MagicMock()
        DZone.objects.aggregate.return_value = {"total": 0, "active": 0}

        FS = MagicMock()
        FS.objects.aggregate.return_value = {"total": 0, "active": 0, "total_redemptions": 0}

        Ride = MagicMock()
        Ride.objects.aggregate.return_value = {
            "total": 0, "completed": 0, "cancelled": 0, "wallet_paid": 0, "fare_gmv": Decimal("0"),
        }
        Ride.objects.exclude.return_value.count.return_value = 0

        WT = MagicMock()
        WT.Type.CASHOUT = "cashout"
        WT.objects.aggregate.return_value = {
            "total": 0, "total_bonus": Decimal("0"), "total_payments": Decimal("0"),
        }
        WT.objects.filter.return_value.values.return_value.annotate.return_value = []
        # driver_paid: WalletTransaction.filter(type=CASHOUT).aggregate(Sum(amount) -> "s").
        WT.objects.filter.return_value.aggregate.return_value = {"s": cashout_sum}

        DP = MagicMock()  # DriverPayout must NOT be consulted for driver_owed/driver_paid.

        with patch("tenancy.models.Tenant", Tenant), \
             patch("accounts.models.Customer", Cust), \
             patch("accounts.models.DeliveryJob", DJ), \
             patch("accounts.models.DeliveryZone", DZone), \
             patch("accounts.models.PlatformFlashSale", FS), \
             patch("accounts.models.RideRequest", Ride), \
             patch("accounts.models.WalletTransaction", WT), \
             patch("accounts.models.DriverPayout", DP):
            # A-15: the view reads request.query_params for period scoping; a bare
            # MagicMock returns a mock for .get("period"), which fails validation
            # (400). An empty dict = no params = historic all-time payload.
            _req = MagicMock()
            _req.query_params = {}
            resp = AdminPlatformAnalyticsView().get(_req)
        return resp, Cust, WT, DP

    def test_driver_owed_is_direct_wallet_balance_sum(self):
        from decimal import Decimal
        from django.db.models import Sum

        resp, Cust, WT, DP = self._run(
            driver_wallet_sum=Decimal("123.45"),
            cashout_sum=Decimal("77.77"),
            delivered_earned=Decimal("500.00"),
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        fin = resp.data["financials"]

        # driver_owed comes straight from the driver wallet-balance Sum, NOT earned - paid
        # (which would be 500.00 - 77.77 = 422.23).
        self.assertEqual(fin["driver_owed"], 123.45)
        self.assertNotEqual(fin["driver_owed"], 422.23)

        # It must be the Sum over wallet_balance on the is_driver filter.
        owed_calls = [
            c for c in Cust.objects.filter.return_value.aggregate.call_args_list
            if "s" in c.kwargs
        ]
        self.assertTrue(owed_calls, "driver_owed did not aggregate over the is_driver queryset")
        expr = owed_calls[0].kwargs["s"]
        self.assertIsInstance(expr, Sum)
        self.assertEqual(expr.source_expressions[0].name, "wallet_balance")

        # is_driver=True is the filter used for driver accounts.
        self.assertTrue(
            any(c.kwargs.get("is_driver") is True for c in Cust.objects.filter.call_args_list),
            "driver_owed must filter Customer by is_driver=True",
        )

    def test_driver_paid_is_cashout_sum_not_driver_payout(self):
        from decimal import Decimal
        from django.db.models import Sum

        resp, Cust, WT, DP = self._run(
            driver_wallet_sum=Decimal("123.45"),
            cashout_sum=Decimal("77.77"),
            delivered_earned=Decimal("500.00"),
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        fin = resp.data["financials"]
        self.assertEqual(fin["driver_paid"], 77.77)
        self.assertEqual(fin["driver_earned"], 500.00)

        # driver_paid filters WalletTransaction on the CASHOUT type and sums the amount.
        self.assertTrue(
            any(c.kwargs.get("type") == "cashout" for c in WT.objects.filter.call_args_list),
            "driver_paid must filter WalletTransaction by type=CASHOUT",
        )
        paid_expr = WT.objects.filter.return_value.aggregate.call_args.kwargs["s"]
        self.assertIsInstance(paid_expr, Sum)
        self.assertEqual(paid_expr.source_expressions[0].name, "amount")

        # Regression: the view no longer derives any driver-money figure from DriverPayout.
        DP.objects.aggregate.assert_not_called()

    def test_driver_owed_never_negative_when_wallets_empty(self):
        from decimal import Decimal

        # No driver wallet balances and no cash-outs -> owed clamps to 0.0 (can't go negative),
        # even though delivered earnings are large. This is the whole point of Option A.
        resp, Cust, WT, DP = self._run(
            driver_wallet_sum=None,
            cashout_sum=None,
            delivered_earned=Decimal("999.00"),
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["financials"]["driver_owed"], 0.0)


class AdminPlatformAnalyticsCacheTests(SimpleTestCase):
    """PERF: the ~15 aggregates are cached under a single global key.

    The view takes NO request inputs — no query params, no date range, no tenant scoping (every
    queried model is a SHARED_APPS single public-schema table, so the result is identical for
    every admin and every subdomain). So the key is intentionally singular and collision-free:
      - a repeated call within the TTL is served from cache (the DB aggregates run once), and
      - once the entry lapses (simulated via cache.clear), the rebuild reflects fresh data —
        i.e. the single key is not permanently stale and never serves a wrong scope.
    """

    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def _mocks(self, *, total_tenants):
        """Build a full set of ORM mocks (same shape the other analytics tests use) with a
        controllable tenant count so a rebuild can be observed to pick up new data."""
        from decimal import Decimal

        Tenant = MagicMock()
        Tenant.objects.all.return_value.count.return_value = total_tenants
        Tenant.objects.all.return_value.filter.return_value.count.return_value = 0
        Tenant.objects.aggregate.return_value = {"s": Decimal("0")}

        Cust = MagicMock()
        Cust.objects.count.return_value = 0
        Cust.objects.filter.return_value.aggregate.return_value = {"total": 0, "online": 0, "s": None}
        Cust.objects.aggregate.return_value = {"total_balance": None}

        DJ = MagicMock()
        DJ.objects.aggregate.return_value = {
            "total": 0, "delivered": 0, "failed": 0, "searching": 0,
            "avg_rating": None, "total_fees": None, "total_payouts": None,
        }
        DJ.objects.exclude.return_value.count.return_value = 0
        DJ.objects.filter.return_value.aggregate.return_value = {"s": None}

        DZone = MagicMock()
        DZone.objects.aggregate.return_value = {"total": 0, "active": 0}

        FS = MagicMock()
        FS.objects.aggregate.return_value = {"total": 0, "active": 0, "total_redemptions": 0}

        Ride = MagicMock()
        Ride.objects.aggregate.return_value = {
            "total": 0, "completed": 0, "cancelled": 0, "wallet_paid": 0, "fare_gmv": Decimal("0"),
        }
        Ride.objects.exclude.return_value.count.return_value = 0

        WT = MagicMock()
        WT.Type.CASHOUT = "cashout"
        WT.objects.aggregate.return_value = {"total": 0, "total_bonus": None, "total_payments": None}
        WT.objects.filter.return_value.values.return_value.annotate.return_value = []
        WT.objects.filter.return_value.aggregate.return_value = {"s": None}

        DP = MagicMock()
        return Tenant, Cust, DJ, DZone, FS, Ride, WT, DP

    def _call(self, mocks):
        Tenant, Cust, DJ, DZone, FS, Ride, WT, DP = mocks
        with patch("tenancy.models.Tenant", Tenant), \
             patch("accounts.models.Customer", Cust), \
             patch("accounts.models.DeliveryJob", DJ), \
             patch("accounts.models.DeliveryZone", DZone), \
             patch("accounts.models.PlatformFlashSale", FS), \
             patch("accounts.models.RideRequest", Ride), \
             patch("accounts.models.WalletTransaction", WT), \
             patch("accounts.models.DriverPayout", DP):
            _req = MagicMock()
            _req.query_params = {}
            return AdminPlatformAnalyticsView().get(_req)

    def test_second_call_hits_cache_and_runs_aggregates_once(self):
        mocks = self._mocks(total_tenants=5)
        tenant_mock = mocks[0]

        r1 = self._call(mocks)
        r2 = self._call(mocks)

        self.assertEqual(r1.status_code, status.HTTP_200_OK)
        self.assertEqual(r2.status_code, status.HTTP_200_OK)
        # Same key both times → the second call is a cache HIT, so the whole aggregate build ran
        # exactly once across the two requests (the tenant-count aggregate fired a single time).
        self.assertEqual(tenant_mock.objects.all.return_value.count.call_count, 1)
        # And both responses carry the identical cached payload.
        self.assertEqual(r1.data, r2.data)
        self.assertEqual(r1.data["tenants"]["total"], 5)

    def test_rebuild_after_ttl_lapse_reflects_fresh_data(self):
        from django.core.cache import cache

        r1 = self._call(self._mocks(total_tenants=5))
        self.assertEqual(r1.data["tenants"]["total"], 5)

        # New underlying data, but the same key is still cached within the TTL → the stale (5)
        # value is served. This proves the single global key is what governs the response.
        fresh = self._mocks(total_tenants=9)
        r2 = self._call(fresh)
        self.assertEqual(r2.data["tenants"]["total"], 5)

        # Simulate the TTL lapsing: the rebuild now sees the fresh count. So the single key is
        # never permanently stale, and it never collides across differing scopes (there is only
        # one scope — the platform).
        cache.clear()
        r3 = self._call(fresh)
        self.assertEqual(r3.data["tenants"]["total"], 9)


# ── AdminDeliveryJobListView ──────────────────────────────────────────────────

class AdminDeliveryJobListViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = AdminDeliveryJobListView.as_view()

    def _get(self, user=None, params=None):
        url = "/api/admin/delivery-jobs/"
        req = self.factory.get(url, params or {})
        req.user = user or _admin()
        return self.view(req)

    def test_non_admin_returns_403(self):
        resp = self._get(user=_non_admin())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_returns_empty_list(self):
        with patch("accounts.models.DeliveryJob") as mock_dj:
            qs = MagicMock()
            mock_dj.objects.select_related.return_value.order_by.return_value = qs
            qs.filter.return_value = qs
            qs.__getitem__ = lambda s, k: []
            resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_status_filter_applied(self):
        with patch("accounts.models.DeliveryJob") as mock_dj:
            qs = MagicMock()
            mock_dj.objects.select_related.return_value.order_by.return_value = qs
            filtered_qs = MagicMock()
            qs.filter.return_value = filtered_qs
            filtered_qs.filter.return_value = filtered_qs
            filtered_qs.__getitem__ = lambda s, k: []
            with patch("accounts.views._serialize_delivery_job", return_value={}):
                resp = self._get(params={"status": "assigned"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        qs.filter.assert_called()

    def test_non_numeric_tenant_id_returns_400(self):
        """Live-hardening: ?tenant_id=abc would ValueError when the queryset evaluates (only the
        <int:> path params are converter-guarded) → 500. Coerced to a clean 400."""
        with patch("accounts.models.DeliveryJob") as mock_dj:
            qs = MagicMock()
            mock_dj.objects.select_related.return_value.order_by.return_value = qs
            qs.filter.return_value = qs
            qs.__getitem__ = lambda s, k: []
            resp = self._get(params={"tenant_id": "abc"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_has_pii_throttle(self):
        from accounts.throttles import AdminPIIThrottle
        self.assertIn(AdminPIIThrottle, AdminDeliveryJobListView.throttle_classes)

    @patch("sales.audit.AdminAuditLog.objects.create")
    def test_pii_audit_log_recorded(self, mock_create):
        """GET must write a DELIVERY_JOB_PII_VIEWED audit entry."""
        from sales.models import AdminAuditLog
        with patch("accounts.models.DeliveryJob") as mock_dj:
            qs = MagicMock()
            mock_dj.objects.select_related.return_value.order_by.return_value = qs
            qs.filter.return_value = qs
            qs.__getitem__ = lambda s, k: []
            self._get()
        mock_create.assert_called_once()
        call_kwargs = mock_create.call_args[1]
        self.assertEqual(call_kwargs["action"], AdminAuditLog.Actions.DELIVERY_JOB_PII_VIEWED)
        self.assertEqual(call_kwargs["target_repr"], "admin:delivery_job_list")


# ── OwnerDeliveryZoneView ─────────────────────────────────────────────────────

class OwnerDeliveryZoneViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerDeliveryZoneView.as_view()

    def _get(self, user=None, tenant=None):
        req = self.factory.get("/api/owner/delivery-zone/")
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req)

    def test_outsider_returns_403(self):
        resp = self._get(user=_outsider())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_no_zone_returns_null(self):
        profile = MagicMock()
        profile.delivery_zone_id = None
        profile.delivery_radius_km = 5.0

        with patch("tenancy.models.Profile") as mock_profile:
            mock_profile.objects.filter.return_value.first.return_value = profile
            with patch("django_tenants.utils.schema_context", return_value=_sc_mock()):
                resp = self._get()

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIsNone(resp.data["zone"])
        self.assertEqual(resp.data["delivery_radius_km"], 5.0)

    def test_with_zone_returns_zone_data(self):
        profile = MagicMock()
        profile.delivery_zone_id = 1
        profile.delivery_radius_km = 3.0

        zone = _make_zone()

        with patch("tenancy.models.Profile") as mock_profile:
            mock_profile.objects.filter.return_value.first.return_value = profile
            with patch("accounts.models.DeliveryZone") as mock_dz:
                mock_dz.objects.get.return_value = zone
                mock_dz.DoesNotExist = Exception
                with patch("django_tenants.utils.schema_context", return_value=_sc_mock()):
                    with patch("accounts.views._serialize_zone", return_value={"id": 1}):
                        resp = self._get()

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIsNotNone(resp.data["zone"])


# ── OwnerDeliveryRadiusUpdateView ─────────────────────────────────────────────

class OwnerDeliveryRadiusUpdateViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerDeliveryRadiusUpdateView.as_view()

    def _patch(self, data, user=None, tenant=None):
        req = self.factory.patch("/api/owner/delivery-radius/", data, format="json")
        req.user = user or _owner()
        req.tenant = tenant or _tenant()
        return self.view(req)

    def test_outsider_returns_403(self):
        resp = self._patch({"delivery_radius_km": 5.0}, user=_outsider())
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_negative_radius_returns_400(self):
        resp = self._patch({"delivery_radius_km": -1.0})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_radius_returns_400(self):
        resp = self._patch({"delivery_radius_km": "bad"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_valid_radius_returns_200(self):
        with patch("tenancy.models.Profile") as mock_profile:
            mock_profile.objects.filter.return_value.update.return_value = 1
            with patch("django_tenants.utils.schema_context", return_value=_sc_mock()):
                resp = self._patch({"delivery_radius_km": 10.0})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["delivery_radius_km"], 10.0)

    def test_zero_radius_returns_none(self):
        with patch("tenancy.models.Profile") as mock_profile:
            mock_profile.objects.filter.return_value.update.return_value = 1
            with patch("django_tenants.utils.schema_context", return_value=_sc_mock()):
                resp = self._patch({"delivery_radius_km": 0})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIsNone(resp.data["delivery_radius_km"])
class AdminDeliveryJobListOrderStatusTests(SimpleTestCase):
    """R7-07: the admin list ships each job's order status so the board can
    gate redispatch on resolved orders."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = AdminDeliveryJobListView.as_view()

    def _get(self, user=None, params=None):
        req = self.factory.get("/api/admin/delivery-jobs/", params or {})
        req.user = user or _admin()
        return self.view(req)

    def test_list_carries_order_status_per_job(self):
        job = MagicMock()
        job.tenant_id = 3
        job.order_number = "1042"
        job.driver_id = None
        with patch("accounts.models.DeliveryJob") as mock_dj, \
                patch("accounts.views._serialize_delivery_job",
                      return_value={"id": 9001, "tenant_id": 3,
                                    "order_number": "1042"}) as _ser, \
                patch("accounts.views._batch_business_types",
                      return_value={3: "restaurant"}), \
                patch("accounts.views._batch_restaurant_phones",
                      return_value={3: ""}), \
                patch("tenancy.models.Tenant") as mock_tenant, \
                patch("menu.models.Order") as mock_order, \
                patch("django_tenants.utils.schema_context",
                      return_value=_sc_mock()):
            qs = MagicMock()
            mock_dj.objects.select_related.return_value.order_by.return_value = qs
            qs.filter.return_value = qs
            qs.count.return_value = 1
            qs.__getitem__ = lambda s, k: [job]
            # One values_list return serves both the tenant-name enrichment
            # (id, name) and the schema lookup (id, schema_name).
            mock_tenant.objects.filter.return_value.values_list.return_value = [(3, "resto3")]
            mock_order.objects.filter.return_value.values_list.return_value = [("1042", "completed")]
            resp = self._get()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["results"][0]["order_status"], "completed")
        self.assertEqual(resp.data["results"][0]["tenant_name"], "resto3")
