"""Kepoli next13 Track A: admin delivery-pricing strictness + reactivate truth.

Fresh: AdminTenantDeliveryView PATCH bool()-coerced
platform_delivery_enabled ("false" enrolled the tenant in the platform
delivery network), str()-coerced delivery_zone_description (a list
stored as "['x']"), and float()-coerced delivery_radius_km=True to
1.0 km. Strict bool/text/number, 400 before any save.
Carried (reactivate override window): admin reactivate flipped a
tenant with suspended arrears to ACTIVE, but the very next billing
sync (guard / owner billing / cron) re-suspended it -- the override
never let it trade, it only flickered the marketplace listing and
lied in the admin response/audit. Reactivate now syncs before
answering, so the returned state is the truthful one (hard stop
lifted; billing suspension stands until arrears are settled).
Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate


def _passthrough_cm():
    cm = Mock()
    cm.__enter__ = Mock(return_value=None)
    cm.__exit__ = Mock(return_value=False)
    return cm


class AdminDeliveryStrictTests(SimpleTestCase):
    def _patch(self, data):
        from sales.views import AdminTenantDeliveryView

        profile = SimpleNamespace(
            delivery_enabled=True, platform_delivery_enabled=False,
            delivery_fee=Decimal("0.00"), delivery_base_fee=Decimal("0.00"),
            delivery_per_km=Decimal("0.00"),
            delivery_free_over=Decimal("0.00"),
            delivery_minimum_order=Decimal("0.00"),
            delivery_radius_km=None, delivery_zone_description="",
            delivery_commission_pct=Decimal("0.00"),
            marketplace_commission_pct=Decimal("0.10"), save=Mock())
        tenant = SimpleNamespace(
            id=1, pk=1, slug="demo", name="Demo", schema_name="demo")
        req = APIRequestFactory().patch(
            "/api/admin-tenants/1/delivery/", data, format="json")
        force_authenticate(req, user=Mock(
            is_authenticated=True, is_superuser=False, is_staff=False,
            is_platform_admin=True, pk=1, id=1))
        with patch("tenancy.models.Profile") as prof_m, \
                patch("sales.views.schema_context",
                      lambda *a, **k: _passthrough_cm()), \
                patch("sales.views.get_object_or_404",
                      return_value=tenant), \
                patch("sales.views.log_admin_action"):
            prof_m.objects.filter.return_value.first.return_value = profile
            resp = AdminTenantDeliveryView.as_view()(req, tenant_id=1)
        return resp, profile

    def test_false_string_bool_list_text_bool_radius_400_no_save(self):
        for data in (
            {"platform_delivery_enabled": "false"},
            {"platform_delivery_enabled": 0},
            {"delivery_zone_description": ["medina"]},
            {"delivery_radius_km": True},
        ):
            with self.subTest(data=data):
                resp, profile = self._patch(data)
                self.assertEqual(resp.status_code, 400)
                profile.save.assert_not_called()
                self.assertFalse(profile.platform_delivery_enabled)

    def test_real_bool_and_text_still_apply(self):
        resp, profile = self._patch({
            "platform_delivery_enabled": True,
            "delivery_zone_description": "medina",
            "delivery_radius_km": 5})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(profile.platform_delivery_enabled)
        self.assertEqual(profile.delivery_zone_description, "medina")
        self.assertEqual(profile.delivery_radius_km, 5.0)


class ReactivateTruthfulStateTests(TransactionTestCase):
    def setUp(self):
        from django.core.cache import cache
        from tenancy.models import Plan

        cache.clear()
        self.today = timezone.localdate()
        plan, _ = Plan.objects.get_or_create(
            code="starter", defaults={"name": "Basic"})
        plan.name = "Basic"
        plan.price_monthly = Decimal("99.00")
        plan.currency = "MAD"
        plan.billing_period = "monthly"
        plan.is_active = True
        plan.save()
        self.plan = plan

    def _tenant(self, slug, **kw):
        from tenancy.models import Tenant

        t = Tenant(schema_name=slug, name=slug.title(), slug=slug,
                   plan=self.plan, **kw)
        t.auto_create_schema = False
        t.save()
        return t

    def _reactivate(self, tenant):
        from accounts.models import User
        from sales.views import AdminTenantLifecycleView

        admin = User.objects.create_user(
            username=f"n13a-admin-{tenant.slug}",
            email=f"n13a-{tenant.slug}@next13a.ma",
            password="x" * 12, is_superuser=True)
        req = APIRequestFactory().put(
            f"/api/admin-tenants/{tenant.id}/lifecycle/",
            {"action": "reactivate"}, format="json")
        force_authenticate(req, user=admin)
        return AdminTenantLifecycleView.as_view()(req, tenant_id=tenant.id)

    def test_reactivate_with_suspended_arrears_reports_billing_suspension(self):
        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Tenant

        overdue_since = timezone.now() - timedelta(days=12)
        tenant = self._tenant(
            "n13a-react", is_active=False,
            lifecycle_status=Tenant.LifecycleStatus.SUSPENDED,
            suspended_at=timezone.now(),
            payment_overdue_since=overdue_since)
        start = self.today - timedelta(days=50)
        inv = SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plan, amount=Decimal("99.00"),
            currency="MAD", period_start=start,
            period_end=start + timedelta(days=30), due_date=start,
            status=SubscriptionInvoice.Status.SUSPENDED)
        Subscription.objects.create(
            tenant=tenant, plan=self.plan, status="active",
            end_date=inv.period_end)
        resp = self._reactivate(tenant)
        self.assertEqual(resp.status_code, 200)
        tenant.refresh_from_db()
        # Hard stop lifted (is_active True) but the billing suspension
        # is the truthful state until the arrears invoice is settled:
        # no ACTIVE flicker that the next sync would undo.
        self.assertTrue(tenant.is_active)
        self.assertEqual(tenant.lifecycle_status,
                         Tenant.LifecycleStatus.SUSPENDED)
        self.assertEqual(tenant.payment_overdue_since, overdue_since)
        self.assertIn("arrears", resp.data["detail"].lower())

    def test_reactivate_paid_up_stays_active(self):
        from sales.models import SubscriptionInvoice
        from tenancy.models import Tenant

        tenant = self._tenant(
            "n13a-paid", is_active=False,
            lifecycle_status=Tenant.LifecycleStatus.SUSPENDED,
            suspended_at=timezone.now())
        start = self.today - timedelta(days=40)
        SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plan, amount=Decimal("99.00"),
            currency="MAD", period_start=start,
            period_end=start + timedelta(days=30), due_date=start,
            status=SubscriptionInvoice.Status.PAID)
        resp = self._reactivate(tenant)
        self.assertEqual(resp.status_code, 200)
        tenant.refresh_from_db()
        self.assertEqual(tenant.lifecycle_status,
                         Tenant.LifecycleStatus.ACTIVE)
