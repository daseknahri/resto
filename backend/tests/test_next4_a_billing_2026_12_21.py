"""Kepoli next4 gap-hunt Track A (21 Dec 2026): billing/selling/signup.

1. enforce_subscriptions validates --grace-days before apply side
   effects (sync + reminder emails).
2. Settling the suspended invoice while a newer invoice is in grace
   lifts the billing suspension to ACTIVE; billing_state judges
   effective (not stored) invoice status.
3. Signup: phone abuse counter keys on the normalized number, name /
   password length bounds are validation errors, an unusable requested
   slug is refused, a canceled tenant retry is 409 (not fake success),
   partial-signup heal treats alias plan rows as starter.
4. heal_open_ended_subscriptions: latest subscription only, canceled
   tenants skipped, tenant.owner is an owner-role account.
5. Downgrade targets stay requestable with a pending downgrade
   (reschedule), menu-only current tier name matches its code, admin
   tenant list shows the trialing/latest subscription end date.
6. Django admin: invoice ledger registered read-only; TenantAdmin
   plan/lifecycle edits align billing (arrears on cancel, anchor
   shift on reactivate, menu-only + sub plan + future reprice).
Wallet real money stays OFF; nothing here touches prod.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TransactionTestCase
from django.utils import timezone


def _tenant(slug, plan, owner=None, **kw):
    from tenancy.models import Tenant

    t = Tenant(schema_name=slug, name=slug.title(), slug=slug, plan=plan,
               owner=owner, **kw)
    t.auto_create_schema = False
    t.save()
    return t


class Next4ABase(TransactionTestCase):
    def setUp(self):
        from tenancy.models import Plan

        self.today = timezone.localdate()
        self.plans = {}
        for code, name, price in (
            ("starter", "Basic", "99.00"),
            ("growth", "Online ordering", "149.00"),
            ("pro", "Pro", "249.00"),
        ):
            plan, _ = Plan.objects.get_or_create(code=code, defaults={"name": name})
            plan.name = name
            plan.price_monthly = Decimal(price)
            plan.currency = "MAD"
            plan.is_active = True
            plan.save()
            self.plans[code] = plan

    def _user(self, username, role, tenant=None, **kw):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        return User.objects.create_user(
            username=username,
            email=f"{username}@next4a.ma",
            password="test-pass-123",
            role=role,
            tenant_id=tenant.id if tenant else None,
            **kw,
        )

    def _call(self, view, method, path, user=None, tenant=None, data=None, **kwargs):
        from rest_framework.test import APIRequestFactory, force_authenticate

        factory = APIRequestFactory()
        request = getattr(factory, method)(path, data or {}, format="json")
        if user is not None:
            force_authenticate(request, user=user)
        if tenant is not None:
            request.tenant = tenant
        return view.as_view()(request, **kwargs)

    def _invoice(self, tenant, plan, amount, start, status="due", days=30):
        from sales.models import SubscriptionInvoice

        return SubscriptionInvoice.objects.create(
            tenant=tenant, plan=plan, amount=Decimal(amount), currency="MAD",
            period_start=start, period_end=start + timedelta(days=days),
            due_date=start, status=status,
        )

    def _profile(self, tenant, menu_only=False):
        from tenancy.models import Profile

        return Profile.objects.create(tenant=tenant, menu_only_mode=menu_only)


class EnforceAndSyncTests(Next4ABase):
    def test_negative_grace_rejected_before_apply_side_effects(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError

        tenant = _tenant("n4a-enforce", self.plans["starter"])
        self._profile(tenant, menu_only=True)
        with patch("sales.billing.sync_tenant_billing") as sync, patch(
            "sales.billing.maybe_send_billing_reminder"
        ) as remind:
            with self.assertRaises(CommandError):
                call_command(
                    "enforce_subscriptions", apply=True, grace_days=-1
                )
        sync.assert_not_called()
        remind.assert_not_called()

    def test_grace_after_suspended_settled_reactivates_lifecycle(self):
        from sales.billing import sync_tenant_billing
        from sales.models import Subscription
        from tenancy.models import Tenant

        tenant = _tenant(
            "n4a-grace", self.plans["starter"],
            lifecycle_status=Tenant.LifecycleStatus.SUSPENDED,
            is_active=True,
            payment_overdue_since=timezone.now() - timedelta(days=20),
        )
        self._profile(tenant, menu_only=True)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="active",
            start_date=self.today - timedelta(days=40),
            end_date=self.today + timedelta(days=20),
        )
        # Oldest (suspended) invoice settled; newer one is in grace.
        self._invoice(
            tenant, self.plans["starter"], "99.00",
            self.today - timedelta(days=40), status="paid",
        )
        self._invoice(
            tenant, self.plans["starter"], "99.00",
            self.today - timedelta(days=3), status="overdue",
        )
        state = sync_tenant_billing(tenant)
        self.assertEqual(state["status"], "grace")
        row = Tenant.objects.get(pk=tenant.pk)
        self.assertEqual(row.lifecycle_status, Tenant.LifecycleStatus.ACTIVE)
        self.assertIsNotNone(row.payment_overdue_since)

    def test_billing_state_uses_effective_status_without_sync(self):
        from sales.billing import billing_state
        from sales.models import Subscription

        tenant = _tenant("n4a-effective", self.plans["starter"])
        self._profile(tenant, menu_only=True)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="active",
            start_date=self.today - timedelta(days=40),
            end_date=self.today - timedelta(days=10),
        )
        # Stored "due" but due 20 days ago: past the 7-day grace.
        self._invoice(
            tenant, self.plans["starter"], "99.00",
            self.today - timedelta(days=20), status="due",
        )
        state = billing_state(tenant)
        self.assertEqual(state["status"], "suspended")
        self.assertTrue(state["is_suspended"])
        self.assertEqual(state["current_invoice"]["status"], "suspended")
        self.assertEqual(state["arrears"]["stage"], "suspended")


class SignupTests(Next4ABase):
    def _signup(self, **over):
        from sales.billing_views import PublicSignupView

        data = {
            "restaurant_name": "Next Four Place",
            "email": "owner@next4a-signup.ma",
            "phone": "0612345680",
            "password": "Str0ng!pass9",
            "plan_code": "basic",
        }
        data.update(over)
        return self._call(
            PublicSignupView, "post", "/api/public/signup/", None, None, data
        )

    def test_signup_length_bounds_and_unusable_slug_are_validation(self):
        resp = self._signup(restaurant_name="x" * 201)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn("restaurant_name", resp.data["errors"])
        resp = self._signup(password="Aa1!" + "x" * 300)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn("password", resp.data["errors"])
        resp = self._signup(slug="!!!")
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn("slug", resp.data["errors"])

    def test_phone_counter_keys_on_normalized_number(self):
        from django.core.cache import cache

        cache.clear()
        # Existing-account refusals still count attempts; rotating the
        # phone format must not reset the per-phone bucket.
        from django.contrib.auth import get_user_model

        tenant = _tenant("n4a-counter", self.plans["starter"])
        self._profile(tenant, menu_only=True)
        User = get_user_model()
        User.objects.create_user(
            username="owner@next4a-signup.ma",
            email="owner@next4a-signup.ma",
            password="test-pass-123",
            role=User.Roles.TENANT_OWNER,
            tenant_id=tenant.id,
        )
        formats = ["0612345681", "+212612345681", "00212612345681",
                   "06 12 34 56 81", "+212 612-345-681"]
        for phone in formats:
            resp = self._signup(
                email="owner@next4a-signup.ma", phone=phone,
                password="wrong-pass-123",
            )
            self.assertIn(resp.status_code, (409, 429), resp.data)
        resp = self._signup(
            email="other@next4a-signup.ma", phone="0612345681",
        )
        self.assertEqual(resp.status_code, 429, resp.data)
        cache.clear()

    def test_canceled_tenant_retry_is_not_fake_success(self):
        from django.contrib.auth import get_user_model

        from tenancy.models import Tenant

        tenant = _tenant(
            "n4a-canceled", self.plans["starter"],
            lifecycle_status=Tenant.LifecycleStatus.CANCELED,
            is_active=False,
        )
        self._profile(tenant, menu_only=True)
        owner = self._user(
            "n4a-canceled-owner", get_user_model().Roles.TENANT_OWNER, tenant
        )
        resp = self._signup(email=owner.email, password="test-pass-123")
        self.assertEqual(resp.status_code, 409, resp.data)
        self.assertEqual(resp.data["code"], "tenant_canceled")

    def test_heal_partial_signup_alias_plan_sets_menu_only(self):
        from django.contrib.auth import get_user_model

        from sales.billing_views import _heal_partial_self_signup
        from sales.models import Lead, Subscription
        from tenancy.models import Plan, Profile

        alias, _ = Plan.objects.get_or_create(
            code="menu_whatsapp", defaults={"name": "Menu WhatsApp alias"}
        )
        alias.price_monthly = Decimal("99.00")
        alias.currency = "MAD"
        alias.is_active = True
        alias.save()
        tenant = _tenant("n4a-healalias", alias)
        owner = self._user(
            "n4a-heal-owner", get_user_model().Roles.TENANT_OWNER, tenant
        )
        Lead.objects.create(
            name="Heal Alias", email=owner.email, phone="+212612345682",
            source="self_signup", plan=alias, tenant=tenant,
        )
        Subscription.objects.create(
            tenant=tenant, plan=alias, status="active",
            start_date=self.today, end_date=None, trial_ends_at=None,
        )
        healed = _heal_partial_self_signup(
            tenant, owner, owner.email, "+212612345682"
        )
        self.assertTrue(healed)
        self.assertTrue(Profile.objects.get(tenant=tenant).menu_only_mode)


class HealCommandTests(Next4ABase):
    def test_heal_skips_canceled_and_stale_subscription(self):
        from sales.management.commands.heal_open_ended_subscriptions import (
            open_ended_provisioned_tenants,
        )
        from sales.models import Lead, Subscription
        from tenancy.models import Tenant

        canceled = _tenant(
            "n4a-healcancel", self.plans["starter"],
            lifecycle_status=Tenant.LifecycleStatus.CANCELED,
            is_active=False,
        )
        self._profile(canceled, menu_only=True)
        Lead.objects.create(
            name="Canceled", email="c@next4a.ma", source="admin",
            plan=self.plans["starter"], tenant=canceled,
        )
        Subscription.objects.create(
            tenant=canceled, plan=self.plans["starter"], status="active",
            start_date=self.today, end_date=None, trial_ends_at=None,
        )
        stale = _tenant("n4a-healstale", self.plans["starter"])
        self._profile(stale, menu_only=True)
        Lead.objects.create(
            name="Stale", email="s@next4a.ma", source="admin",
            plan=self.plans["starter"], tenant=stale,
        )
        Subscription.objects.create(
            tenant=stale, plan=self.plans["starter"], status="active",
            start_date=self.today - timedelta(days=60),
            end_date=None, trial_ends_at=None,
        )
        Subscription.objects.create(
            tenant=stale, plan=self.plans["starter"], status="active",
            start_date=self.today, end_date=self.today + timedelta(days=30),
        )
        slugs = [t.slug for t, _s, _l in open_ended_provisioned_tenants()]
        self.assertNotIn("n4a-healcancel", slugs)
        self.assertNotIn("n4a-healstale", slugs)


class TargetsAndAdminListTests(Next4ABase):
    def test_downgrade_targets_requestable_with_pending_and_name(self):
        from django.contrib.auth import get_user_model

        from sales.models import Subscription
        from sales.views import TierUpgradeTargetsView

        tenant = _tenant("n4a-targets", self.plans["pro"])
        self._profile(tenant, menu_only=True)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["pro"], status="active",
            start_date=self.today - timedelta(days=5),
            end_date=self.today + timedelta(days=25),
            pending_plan=self.plans["growth"],
            pending_plan_effective_date=self.today + timedelta(days=25),
        )
        owner = self._user(
            "n4a-targets-owner", get_user_model().Roles.TENANT_OWNER, tenant
        )
        resp = self._call(
            TierUpgradeTargetsView, "get", "/api/tier-upgrade-targets/",
            owner, tenant,
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["current_tier_code"], "basic")
        self.assertEqual(resp.data["current_tier_name"], "Basic")

    def test_pending_downgrade_target_can_be_rescheduled(self):
        from django.contrib.auth import get_user_model

        from sales.models import Subscription
        from sales.views import TierUpgradeTargetsView

        tenant = _tenant("n4a-resched", self.plans["pro"])
        self._profile(tenant, menu_only=False)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["pro"], status="active",
            start_date=self.today - timedelta(days=5),
            end_date=self.today + timedelta(days=25),
            pending_plan=self.plans["growth"],
            pending_plan_effective_date=self.today + timedelta(days=25),
        )
        owner = self._user(
            "n4a-resched-owner", get_user_model().Roles.TENANT_OWNER, tenant
        )
        resp = self._call(
            TierUpgradeTargetsView, "get", "/api/tier-upgrade-targets/",
            owner, tenant,
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        basic = next(
            t for t in resp.data["downgrade_targets"] if t["code"] == "basic"
        )
        self.assertTrue(basic["can_request"])

    def test_admin_tenant_list_shows_trialing_end_date(self):
        from django.contrib.auth import get_user_model

        from sales.models import Subscription
        from sales.views import AdminTenantListView

        tenant = _tenant("n4a-adminlist", self.plans["starter"])
        self._profile(tenant, menu_only=True)
        end = self.today + timedelta(days=14)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="trialing",
            start_date=self.today, end_date=end,
            trial_ends_at=timezone.now() + timedelta(days=14),
        )
        admin = self._user(
            "n4a-list-admin", get_user_model().Roles.PLATFORM_SUPERADMIN,
            is_superuser=True, is_staff=True,
        )
        resp = self._call(
            AdminTenantListView, "get",
            "/api/admin-tenants/?q=n4a-adminlist", admin,
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        row = next(
            r for r in resp.data["results"] if r["slug"] == "n4a-adminlist"
        )
        self.assertEqual(row["subscription_end_date"], end.isoformat())


class DjangoAdminTests(Next4ABase):
    def test_invoice_admin_registered_read_only(self):
        from django.contrib import admin

        from sales.models import SubscriptionInvoice

        self.assertIn(SubscriptionInvoice, admin.site._registry)
        model_admin = admin.site._registry[SubscriptionInvoice]
        self.assertFalse(model_admin.has_add_permission(None))
        self.assertFalse(model_admin.has_delete_permission(None))
        self.assertIn("status", model_admin.readonly_fields)
        self.assertIn("amount", model_admin.readonly_fields)

    def test_tenant_admin_plan_change_aligns_billing(self):
        from django.contrib import admin
        from unittest.mock import MagicMock

        from sales.models import Subscription
        from tenancy.models import Profile, Tenant

        tenant = _tenant("n4a-adminplan", self.plans["pro"])
        self._profile(tenant, menu_only=False)
        sub = Subscription.objects.create(
            tenant=tenant, plan=self.plans["pro"], status="active",
            start_date=self.today - timedelta(days=5),
            end_date=self.today + timedelta(days=25),
            pending_plan=self.plans["growth"],
            pending_plan_effective_date=self.today + timedelta(days=25),
        )
        renewal = self._invoice(
            tenant, self.plans["pro"], "249.00",
            self.today + timedelta(days=25),
        )
        obj = Tenant.objects.get(pk=tenant.pk)
        obj.plan = self.plans["starter"]
        model_admin = admin.site._registry[Tenant]
        with patch.object(model_admin, "message_user", MagicMock()):
            model_admin.save_model(MagicMock(), obj, MagicMock(), change=True)
        self.assertTrue(Profile.objects.get(tenant=tenant).menu_only_mode)
        sub.refresh_from_db()
        self.assertEqual(sub.plan_id, self.plans["starter"].id)
        self.assertIsNone(sub.pending_plan_id)
        renewal.refresh_from_db()
        self.assertEqual(renewal.amount, Decimal("99.00"))
        self.assertEqual(renewal.plan_id, self.plans["starter"].id)

    def test_tenant_admin_cancel_materialises_and_reactivate_shifts(self):
        from django.contrib import admin
        from unittest.mock import MagicMock

        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Tenant

        tenant = _tenant("n4a-admincancel", self.plans["pro"])
        self._profile(tenant, menu_only=False)
        sub = Subscription.objects.create(
            tenant=tenant, plan=self.plans["pro"], status="active",
            start_date=self.today - timedelta(days=90),
            end_date=self.today - timedelta(days=60),
        )
        model_admin = admin.site._registry[Tenant]
        obj = Tenant.objects.get(pk=tenant.pk)
        obj.lifecycle_status = Tenant.LifecycleStatus.CANCELED
        obj.is_active = False
        with patch.object(model_admin, "message_user", MagicMock()):
            model_admin.save_model(MagicMock(), obj, MagicMock(), change=True)
        self.assertGreaterEqual(
            SubscriptionInvoice.objects.filter(tenant=tenant).count(), 2
        )
        self.assertEqual(
            Tenant.objects.get(pk=tenant.pk).lifecycle_status,
            Tenant.LifecycleStatus.CANCELED,
        )
        obj = Tenant.objects.get(pk=tenant.pk)
        obj.lifecycle_status = Tenant.LifecycleStatus.ACTIVE
        obj.is_active = True
        with patch.object(model_admin, "message_user", MagicMock()):
            model_admin.save_model(MagicMock(), obj, MagicMock(), change=True)
        sub.refresh_from_db()
        self.assertEqual(sub.end_date, self.today)
