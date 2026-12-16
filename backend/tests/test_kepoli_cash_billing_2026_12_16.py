"""Kepoli/Rostoy decisions 16 Dec 2026: auto-provision trial + cash billing.

Covers: invoice generation idempotency, due->overdue(grace)->suspended,
cash recording reactivates + audit, guard classifier (owner billing/export
stay open), signup validation/uniqueness/reserved slug, brand split.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone


def _tenant(slug, plan):
    from tenancy.models import Tenant

    t = Tenant(schema_name=slug, name=slug.title(), slug=slug, plan=plan)
    t.auto_create_schema = False
    t.save()
    return t


class BillingLifecycleTests(TransactionTestCase):
    def setUp(self):
        from tenancy.models import Plan

        self.plan = Plan.objects.create(
            name="Basic", code="starter", price_monthly=Decimal("99.00"), currency="MAD"
        )

    def test_trial_invoice_due_grace_suspended_then_cash_reactivates(self):
        from sales.billing import record_cash_payment, sync_tenant_billing
        from sales.models import AdminAuditLog, Subscription, SubscriptionInvoice
        from tenancy.models import Tenant

        tenant = _tenant("cash-resto", self.plan)
        trial_end = timezone.now() + timedelta(days=14)
        Subscription.objects.create(
            tenant=tenant, plan=self.plan, status="trialing",
            trial_ends_at=trial_end, end_date=trial_end.date(),
        )
        state = sync_tenant_billing(tenant)
        self.assertEqual(state["status"], "trialing")
        self.assertEqual(state["amount_due"], "99.00")
        # Idempotent generation: syncing again never double-bills.
        sync_tenant_billing(tenant)
        self.assertEqual(SubscriptionInvoice.objects.filter(tenant=tenant).count(), 1)
        invoice = SubscriptionInvoice.objects.get(tenant=tenant)
        self.assertEqual(invoice.status, "due")
        self.assertEqual(invoice.due_date, trial_end.date())

        # Trial ended 3 days ago: overdue inside grace, still operating.
        past = timezone.now() - timedelta(days=3)
        Subscription.objects.filter(tenant=tenant).update(
            trial_ends_at=past, end_date=past.date()
        )
        SubscriptionInvoice.objects.filter(pk=invoice.pk).update(
            period_start=past.date(), due_date=past.date(),
            period_end=past.date() + timedelta(days=30),
        )
        state = sync_tenant_billing(tenant)
        self.assertEqual(state["status"], "grace")
        self.assertFalse(state["is_suspended"])
        self.assertIsNotNone(Tenant.objects.get(pk=tenant.pk).payment_overdue_since)

        # Grace elapsed unpaid: suspended.
        long_past = timezone.now() - timedelta(days=10)
        Subscription.objects.filter(tenant=tenant).update(
            trial_ends_at=long_past, end_date=long_past.date()
        )
        SubscriptionInvoice.objects.filter(pk=invoice.pk).update(
            period_start=long_past.date(), due_date=long_past.date(),
            period_end=long_past.date() + timedelta(days=30),
        )
        state = sync_tenant_billing(tenant)
        self.assertEqual(state["status"], "suspended")
        self.assertEqual(
            Tenant.objects.get(pk=tenant.pk).lifecycle_status,
            Tenant.LifecycleStatus.SUSPENDED,
        )

        # Wrong cash amount refused; exact cash reactivates + audits.
        with self.assertRaises(ValueError):
            record_cash_payment(invoice.id, actor=None, amount="50.00")
        paid = record_cash_payment(invoice.id, actor=None, amount="99.00", note="cash at shop")
        self.assertEqual(paid.status, "paid")
        self.assertEqual(paid.payment_method, "cash")
        self.assertIsNotNone(paid.paid_at)
        t = Tenant.objects.get(pk=tenant.pk)
        self.assertEqual(t.lifecycle_status, Tenant.LifecycleStatus.ACTIVE)
        self.assertIsNone(t.payment_overdue_since)
        sub = Subscription.objects.get(tenant=tenant)
        self.assertEqual(sub.status, "active")
        self.assertIsNone(sub.trial_ends_at)
        self.assertTrue(
            AdminAuditLog.objects.filter(
                action="subscription_cash_recorded", tenant_id=tenant.id
            ).exists()
        )
        # Re-recording is idempotent.
        again = record_cash_payment(invoice.id, actor=None, amount="99.00")
        self.assertEqual(again.status, "paid")

    def test_legacy_open_ended_tenant_never_suspended(self):
        from sales.billing import sync_tenant_billing
        from sales.models import Subscription

        tenant = _tenant("legacy-resto", self.plan)
        Subscription.objects.create(tenant=tenant, plan=self.plan, status="active", end_date=None)
        state = sync_tenant_billing(tenant)
        self.assertFalse(state["is_suspended"])
        self.assertIsNone(state["amount_due"])


class GuardClassifierTests(SimpleTestCase):
    def test_blocked_and_allowed_surfaces(self):
        from sales.billing import billing_blocked

        self.assertTrue(billing_blocked("/api/place-order/", "POST"))
        self.assertTrue(billing_blocked("/api/order-handoff/", "POST"))
        self.assertTrue(billing_blocked("/api/staff/orders/", "GET"))
        self.assertTrue(billing_blocked("/api/categories/", "GET"))
        self.assertTrue(billing_blocked("/api/owner/orders/3/status/", "POST"))
        # Owner escape hatches stay open: login, billing, export, profile.
        self.assertFalse(billing_blocked("/api/login/", "POST"))
        self.assertFalse(billing_blocked("/api/owner/billing/", "GET"))
        self.assertFalse(billing_blocked("/api/owner/data-export/", "GET"))
        self.assertFalse(billing_blocked("/api/owner/orders/", "GET"))


class BrandSplitTests(SimpleTestCase):
    def test_kepoli_platform_rostoy_vertical(self):
        from config.brand import BRAND, PLATFORM_NAME, VERTICAL_NAME

        self.assertEqual(PLATFORM_NAME, "Kepoli")
        self.assertEqual(VERTICAL_NAME, "Rostoy")
        self.assertEqual(BRAND["platform"]["name"], "Kepoli")
        self.assertEqual(BRAND["verticals"]["restaurant"]["name"], "Rostoy")


class SignupGuardTests(TransactionTestCase):
    def setUp(self):
        from tenancy.models import Plan

        Plan.objects.create(name="Basic", code="starter", price_monthly=Decimal("99.00"))
        Plan.objects.create(name="Pro", code="pro", price_monthly=Decimal("249.00"), is_active=True)

    def _post(self, payload):
        from rest_framework.test import APIRequestFactory

        from sales.billing_views import PublicSignupView

        request = APIRequestFactory().post("/api/public/signup/", payload, format="json")
        return PublicSignupView.as_view()(request)

    def test_validation_and_reserved_slug(self):
        resp = self._post(
            {
                "restaurant_name": "X", "email": "bad", "phone": "123",
                "password": "short", "plan_code": "growth", "slug": "admin",
            }
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("slug", resp.data["errors"])
        self.assertIn("plan_code", resp.data["errors"])

    def test_existing_email_conflict_and_retry_idempotency(self):
        from django.contrib.auth import get_user_model

        from tenancy.models import Plan

        tenant = _tenant("retry-resto", Plan.objects.get(code="starter"))
        User = get_user_model()
        user = User.objects.create(
            username="owner@example.com", email="owner@example.com",
            role=User.Roles.TENANT_OWNER, tenant=tenant,
        )
        user.set_password("correct-horse-9")
        user.save()
        base = {
            "restaurant_name": "Retry Resto", "email": "owner@example.com",
            "phone": "0612345678", "plan_code": "basic",
        }
        # Wrong password: conflict, no duplicate tenant.
        resp = self._post({**base, "password": "wrong-password-9"})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "email_exists")
        # Correct password retry: returns the same tenant, creates nothing.
        with patch("sales.billing_views.provision_lead") as provision:
            resp = self._post({**base, "password": "correct-horse-9"})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.data["created"])
        self.assertEqual(resp.data["tenant"]["slug"], "retry-resto")
        provision.assert_not_called()
