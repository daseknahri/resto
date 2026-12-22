from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from sales.views import (
    AdminTenantLifecycleView,
    AdminTenantListView,
    AdminTenantSettingsExportView,
    AdminTenantSettingsImportView,
    AdminTenantTimelineView,
)


def _passthrough_cm():
    cm = Mock()
    cm.__enter__ = Mock(return_value=None)
    cm.__exit__ = Mock(return_value=False)
    return cm


def _admin_user():
    return Mock(is_authenticated=True, is_superuser=False, is_staff=False, is_platform_admin=True, pk=1, id=1)


def _domains_manager(primary_domain="demo.ibnbatoutaweb.com"):
    primary = SimpleNamespace(domain=primary_domain)
    primary_qs = SimpleNamespace(first=lambda: primary)
    fallback_qs = SimpleNamespace(first=lambda: primary)
    return SimpleNamespace(
        filter=lambda **kwargs: primary_qs,
        order_by=lambda *args, **kwargs: fallback_qs,
    )


def _tenant_stub(*, tenant_id=1, slug="demo", schema_name="demo", lifecycle_status="active", is_active=True):
    return SimpleNamespace(
        id=tenant_id,
        pk=tenant_id,
        name="Demo Restaurant",
        slug=slug,
        schema_name=schema_name,
        is_active=is_active,
        lifecycle_status=lifecycle_status,
        suspended_at=None,
        canceled_at=None,
        canceled_reason="",
        created_on=datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc),
        plan=SimpleNamespace(code="starter", name="Starter"),
        owner=SimpleNamespace(username="owner_demo"),
        domains=_domains_manager(),
        save=Mock(),
    )


class _TenantQuerySet:
    def __init__(self, rows):
        self.rows = list(rows)

    def select_related(self, *args, **kwargs):
        return self

    def prefetch_related(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def exclude(self, **kwargs):
        schema_name = kwargs.get("schema_name")
        if schema_name:
            filtered = [row for row in self.rows if getattr(row, "schema_name", None) != schema_name]
            return _TenantQuerySet(filtered)
        return self

    def filter(self, *args, **kwargs):
        return self

    def annotate(self, *args, **kwargs):
        return self

    def distinct(self):
        return self

    def count(self):
        return len(self.rows)

    def values(self, *field_names):
        """Return rows as dicts of the requested fields (annotations return None)."""
        return [
            {f: getattr(row, f, None) for f in field_names}
            for row in self.rows
        ]

    def __getitem__(self, item):
        if isinstance(item, slice):
            return _TenantQuerySet(self.rows[item])
        return self.rows[item]


class _AuditQuerySet:
    def __init__(self, rows):
        self.rows = list(rows)

    def select_related(self, *args, **kwargs):
        return self

    def filter(self, **kwargs):
        tenant_id = kwargs.get("tenant_id")
        if tenant_id is None:
            return self
        return _AuditQuerySet([row for row in self.rows if getattr(getattr(row, "tenant", None), "id", None) == tenant_id])

    def order_by(self, *args, **kwargs):
        return self

    def count(self):
        return len(self.rows)

    def __getitem__(self, item):
        return self.rows[item]


class AdminTenantLifecycleTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.lifecycle_view = AdminTenantLifecycleView.as_view()
        self.list_view = AdminTenantListView.as_view()
        self.timeline_view = AdminTenantTimelineView.as_view()
        self.settings_export_view = AdminTenantSettingsExportView.as_view()
        self.settings_import_view = AdminTenantSettingsImportView.as_view()

    @patch("sales.views.log_admin_action")
    @patch("sales.views.get_object_or_404")
    @patch("sales.views.schema_context")
    def test_suspend_tenant(self, schema_context_mock, get_object_or_404_mock, log_admin_action_mock):
        schema_context_mock.return_value = _passthrough_cm()
        tenant = _tenant_stub(lifecycle_status="active", is_active=True)
        get_object_or_404_mock.return_value = tenant

        request = self.factory.put(
            "/api/admin-tenants/1/lifecycle/",
            {"action": "suspend", "reason": "invoice overdue"},
            format="json",
        )
        force_authenticate(request, user=_admin_user())
        response = self.lifecycle_view(request, tenant_id=1)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["detail"], "Tenant suspended.")
        self.assertFalse(tenant.is_active)
        self.assertEqual(tenant.lifecycle_status, "suspended")
        tenant.save.assert_called_once()
        log_admin_action_mock.assert_called_once()

    @patch("accounts.views._bust_public_list_cache")
    @patch("sales.views.log_admin_action")
    @patch("sales.views.get_object_or_404")
    @patch("sales.views.schema_context")
    def test_suspend_busts_public_list_cache(
        self, schema_context_mock, get_object_or_404_mock, log_admin_action_mock, bust_mock
    ):
        """CHANGE 2a: suspending a tenant drops it from the active-only listing filter,
        so the admin toggle must bust the public marketplace/directory list cache."""
        schema_context_mock.return_value = _passthrough_cm()
        get_object_or_404_mock.return_value = _tenant_stub(lifecycle_status="active", is_active=True)

        request = self.factory.put(
            "/api/admin-tenants/1/lifecycle/",
            {"action": "suspend", "reason": "invoice overdue"},
            format="json",
        )
        force_authenticate(request, user=_admin_user())
        response = self.lifecycle_view(request, tenant_id=1)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        bust_mock.assert_called_once_with()

    @patch("sales.billing.shift_billing_anchor_after_cancel")
    @patch("accounts.views._bust_public_list_cache")
    @patch("sales.views.log_admin_action")
    @patch("sales.views.get_object_or_404")
    @patch("sales.views.schema_context")
    def test_reactivate_busts_public_list_cache(
        self, schema_context_mock, get_object_or_404_mock, log_admin_action_mock, bust_mock,
        shift_mock,
    ):
        """Reactivating returns a tenant to the active listing → must bust the cache."""
        schema_context_mock.return_value = _passthrough_cm()
        get_object_or_404_mock.return_value = _tenant_stub(lifecycle_status="suspended", is_active=False)

        request = self.factory.put(
            "/api/admin-tenants/1/lifecycle/",
            {"action": "reactivate"},
            format="json",
        )
        force_authenticate(request, user=_admin_user())
        response = self.lifecycle_view(request, tenant_id=1)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        bust_mock.assert_called_once_with()

    @patch("accounts.views._bust_public_list_cache")
    @patch("sales.views.log_admin_action")
    @patch("sales.views.get_object_or_404")
    @patch("sales.views.schema_context")
    def test_cancel_busts_public_list_cache(
        self, schema_context_mock, get_object_or_404_mock, log_admin_action_mock, bust_mock
    ):
        """Canceling drops a tenant from the active listing → must bust the cache."""
        schema_context_mock.return_value = _passthrough_cm()
        get_object_or_404_mock.return_value = _tenant_stub(lifecycle_status="active", is_active=True)

        request = self.factory.put(
            "/api/admin-tenants/1/lifecycle/",
            {"action": "cancel", "reason": "owner closed shop"},
            format="json",
        )
        force_authenticate(request, user=_admin_user())
        response = self.lifecycle_view(request, tenant_id=1)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        bust_mock.assert_called_once_with()

    @patch("accounts.views._bust_public_list_cache", side_effect=RuntimeError("cache down"))
    @patch("sales.views.log_admin_action")
    @patch("sales.views.get_object_or_404")
    @patch("sales.views.schema_context")
    def test_lifecycle_bust_failure_is_swallowed(
        self, schema_context_mock, get_object_or_404_mock, log_admin_action_mock, bust_mock
    ):
        """A failing list-cache bust must not break the admin toggle (best-effort)."""
        schema_context_mock.return_value = _passthrough_cm()
        get_object_or_404_mock.return_value = _tenant_stub(lifecycle_status="active", is_active=True)

        request = self.factory.put(
            "/api/admin-tenants/1/lifecycle/",
            {"action": "suspend", "reason": "invoice overdue"},
            format="json",
        )
        force_authenticate(request, user=_admin_user())
        response = self.lifecycle_view(request, tenant_id=1)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["detail"], "Tenant suspended.")

    @patch("sales.views.get_object_or_404")
    @patch("sales.views.schema_context")
    def test_cancel_requires_reason(self, schema_context_mock, get_object_or_404_mock):
        schema_context_mock.return_value = _passthrough_cm()
        get_object_or_404_mock.return_value = _tenant_stub()

        request = self.factory.put(
            "/api/admin-tenants/1/lifecycle/",
            {"action": "cancel", "reason": ""},
            format="json",
        )
        force_authenticate(request, user=_admin_user())
        response = self.lifecycle_view(request, tenant_id=1)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("reason", response.data)

    @patch("sales.billing.shift_billing_anchor_after_cancel")
    @patch("sales.views.log_admin_action")
    @patch("sales.views.get_object_or_404")
    @patch("sales.views.schema_context")
    def test_reactivate_tenant(self, schema_context_mock, get_object_or_404_mock, log_admin_action_mock, shift_mock):
        schema_context_mock.return_value = _passthrough_cm()
        tenant = _tenant_stub(lifecycle_status="suspended", is_active=False)
        tenant.suspended_at = datetime(2026, 3, 7, 12, 0, tzinfo=timezone.utc)
        get_object_or_404_mock.return_value = tenant

        request = self.factory.put(
            "/api/admin-tenants/1/lifecycle/",
            {"action": "reactivate"},
            format="json",
        )
        force_authenticate(request, user=_admin_user())
        response = self.lifecycle_view(request, tenant_id=1)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["detail"], "Tenant reactivated.")
        shift_mock.assert_called_once()
        self.assertTrue(tenant.is_active)
        self.assertEqual(tenant.lifecycle_status, "active")
        self.assertIsNone(tenant.suspended_at)
        tenant.save.assert_called_once()
        log_admin_action_mock.assert_called_once()

    @patch("sales.views.schema_context")
    @patch("sales.views.Tenant.objects")
    def test_list_returns_paginated_tenants(self, tenant_objects, schema_context_mock):
        schema_context_mock.return_value = _passthrough_cm()
        rows = [
            _tenant_stub(tenant_id=1, slug="alpha", schema_name="alpha"),
            _tenant_stub(tenant_id=2, slug="beta", schema_name="beta"),
            _tenant_stub(tenant_id=3, slug="public", schema_name="public"),
        ]
        tenant_objects.select_related.return_value = _TenantQuerySet(rows)

        request = self.factory.get("/api/admin-tenants/?page=1&page_size=10")
        force_authenticate(request, user=_admin_user())
        response = self.list_view(request)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["pagination"]["page"], 1)
        self.assertEqual(response.data["pagination"]["total"], 2)
        self.assertEqual(len(response.data["results"]), 2)

    @patch("sales.views.get_object_or_404")
    @patch("sales.views.schema_context")
    @patch("sales.views.AdminAuditLog.objects")
    def test_tenant_timeline_returns_paginated_entries(self, audit_objects, schema_context_mock, get_object_or_404_mock):
        schema_context_mock.return_value = _passthrough_cm()
        tenant = _tenant_stub(tenant_id=8, slug="alpha", schema_name="alpha")
        get_object_or_404_mock.return_value = tenant

        actor = SimpleNamespace(username="superadmin")
        entries = [
            SimpleNamespace(
                id=1,
                action="tenant_deactivated",
                actor=actor,
                tenant=tenant,
                lead=None,
                target_repr="tenant:alpha",
                ip_address=None,
                metadata={"lifecycle_action": "suspend"},
                created_at=datetime(2026, 3, 8, 12, 0, tzinfo=timezone.utc),
            ),
            SimpleNamespace(
                id=2,
                action="tenant_reactivated",
                actor=actor,
                tenant=tenant,
                lead=None,
                target_repr="tenant:alpha",
                ip_address=None,
                metadata={"lifecycle_action": "reactivate"},
                created_at=datetime(2026, 3, 8, 13, 0, tzinfo=timezone.utc),
            ),
            SimpleNamespace(
                id=3,
                action="activation_resent",
                actor=actor,
                tenant=tenant,
                lead=SimpleNamespace(name="Demo Lead"),
                target_repr="tenant:alpha",
                ip_address=None,
                metadata={},
                created_at=datetime(2026, 3, 8, 14, 0, tzinfo=timezone.utc),
            ),
        ]
        audit_objects.select_related.return_value = _AuditQuerySet(entries)

        request = self.factory.get("/api/admin-tenants/8/timeline/?page=1&page_size=2")
        force_authenticate(request, user=_admin_user())
        response = self.timeline_view(request, tenant_id=8)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["pagination"]["page"], 1)
        self.assertEqual(response.data["pagination"]["total"], 3)
        self.assertEqual(response.data["pagination"]["total_pages"], 2)
        self.assertTrue(response.data["pagination"]["has_next"])
        self.assertEqual(len(response.data["results"]), 2)

    @patch("sales.views.log_admin_action")
    @patch("sales.views._build_tenant_settings_export_payload")
    @patch("sales.views.get_object_or_404")
    @patch("sales.views.schema_context")
    def test_tenant_settings_export_returns_payload(
        self,
        schema_context_mock,
        get_object_or_404_mock,
        export_payload_mock,
        log_admin_action_mock,
    ):
        schema_context_mock.return_value = _passthrough_cm()
        tenant = _tenant_stub(tenant_id=9, slug="alpha", schema_name="alpha")
        get_object_or_404_mock.return_value = tenant
        export_payload_mock.return_value = {
            "version": 1,
            "tenant": {"slug": "alpha"},
            "profile": {"tagline": "Demo"},
            "categories": [{"name": "Main"}],
            "table_links": [{"label": "T1"}],
        }

        request = self.factory.get("/api/admin-tenants/9/settings-export/")
        force_authenticate(request, user=_admin_user())
        response = self.settings_export_view(request, tenant_id=9)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["tenant"]["slug"], "alpha")
        self.assertEqual(len(response.data["categories"]), 1)
        export_payload_mock.assert_called_once()
        log_admin_action_mock.assert_called_once()

    @patch("sales.views.log_admin_action")
    @patch("sales.views._apply_tenant_settings_import")
    @patch("sales.views.get_object_or_404")
    @patch("sales.views.schema_context")
    def test_tenant_settings_import_returns_summary(
        self,
        schema_context_mock,
        get_object_or_404_mock,
        import_apply_mock,
        log_admin_action_mock,
    ):
        schema_context_mock.return_value = _passthrough_cm()
        tenant = _tenant_stub(tenant_id=9, slug="alpha", schema_name="alpha")
        get_object_or_404_mock.return_value = tenant
        import_apply_mock.return_value = {
            "profile_updated": True,
            "categories": 2,
            "dishes": 8,
            "options": 12,
            "table_links": 4,
        }

        request = self.factory.post(
            "/api/admin-tenants/9/settings-import/",
            {"mode": "replace", "payload": {"profile": {"tagline": "Updated"}}},
            format="json",
        )
        force_authenticate(request, user=_admin_user())
        response = self.settings_import_view(request, tenant_id=9)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["summary"]["categories"], 2)
        import_apply_mock.assert_called_once_with(
            tenant=tenant,
            payload={"profile": {"tagline": "Updated"}},
            commit=True,
        )
        log_admin_action_mock.assert_called_once()

    @patch("sales.views.get_object_or_404")
    @patch("sales.views.schema_context")
    def test_tenant_settings_import_rejects_unsupported_mode(self, schema_context_mock, get_object_or_404_mock):
        schema_context_mock.return_value = _passthrough_cm()
        get_object_or_404_mock.return_value = _tenant_stub(tenant_id=9, slug="alpha", schema_name="alpha")

        request = self.factory.post(
            "/api/admin-tenants/9/settings-import/",
            {"mode": "merge", "payload": {"profile": {"tagline": "Updated"}}},
            format="json",
        )
        force_authenticate(request, user=_admin_user())
        response = self.settings_import_view(request, tenant_id=9)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Unsupported mode", response.data["detail"])

    @patch("sales.views.log_admin_action")
    @patch("sales.views._apply_tenant_settings_import")
    @patch("sales.views.get_object_or_404")
    @patch("sales.views.schema_context")
    def test_tenant_settings_import_dry_run_uses_non_commit_mode(
        self,
        schema_context_mock,
        get_object_or_404_mock,
        import_apply_mock,
        log_admin_action_mock,
    ):
        schema_context_mock.return_value = _passthrough_cm()
        tenant = _tenant_stub(tenant_id=10, slug="beta", schema_name="beta")
        get_object_or_404_mock.return_value = tenant
        import_apply_mock.return_value = {
            "profile_updated": True,
            "categories": 1,
            "dishes": 2,
            "options": 3,
            "table_links": 1,
        }

        request = self.factory.post(
            "/api/admin-tenants/10/settings-import/",
            {"mode": "dry_run", "payload": {"profile": {"tagline": "Preview"}}},
            format="json",
        )
        force_authenticate(request, user=_admin_user())
        response = self.settings_import_view(request, tenant_id=10)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["mode"], "dry_run")
        self.assertIn("No changes were saved", response.data["detail"])
        import_apply_mock.assert_called_once_with(
            tenant=tenant,
            payload={"profile": {"tagline": "Preview"}},
            commit=False,
        )
        log_admin_action_mock.assert_called_once()
