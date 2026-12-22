"""Kepoli P1-next Track A (21 Dec 2026): billing/selling fixes.

1. Upgrade approval on an unpaid/expired base collects arrears +
   prorated difference and settles the base invoices (never free/cheap).
2. Proration basis is the covering invoice amount actually paid, not
   today's plan price.
3. Signup phone uniqueness is an atomic unique claim (no O(N) scan,
   no race); profile numbers are claimed by signal; stale in-flight
   claims reclaim, refused provisioning releases.
5. Pending upgrade requests serialize the live proration quote the
   admin approve prompt prefills.
6. Trial-ending reminders (3d/1d, deduped, no due_soon double-mail)
   and catch-up invoice generation for every elapsed period.
7. _notify_admins_car_docs filters on the role field, not the
   is_platform_admin property (FieldError was swallowed; no emails).
Wallet real money stays OFF; nothing here touches prod.
"""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase
from django.utils import timezone


def _tenant(slug, plan, owner=None):
    from tenancy.models import Tenant

    t = Tenant(schema_name=slug, name=slug.title(), slug=slug, plan=plan, owner=owner)
    t.auto_create_schema = False
    t.save()
    return t


class P1NextABase(TransactionTestCase):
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


class UpgradeBaseArrearsTests(P1NextABase):
    def _unpaid_period(self, tenant, plan, *, amount="99.00", menu_only=True):
        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Profile

        Profile.objects.create(tenant=tenant, menu_only_mode=menu_only)
        start = self.today - timedelta(days=15)
        end = self.today + timedelta(days=15)
        sub = Subscription.objects.create(
            tenant=tenant, plan=plan, status="active",
            start_date=start, end_date=end,
        )
        invoice = SubscriptionInvoice.objects.create(
            tenant=tenant, plan=plan, amount=Decimal(amount), currency="MAD",
            period_start=start, period_end=end, due_date=start,
            status=SubscriptionInvoice.Status.OVERDUE,
        )
        return sub, invoice, start, end

    def test_unpaid_base_upgrade_collects_base_plus_diff_and_settles(self):
        from sales.billing import upgrade_proration_quote
        from sales.models import SubscriptionInvoice
        from sales.services import create_tier_upgrade_request, decide_tier_upgrade_request
        from tenancy.models import Tenant

        tenant = _tenant("p1na-unpaid", self.plans["starter"])
        # Billing-suspended: approval settling arrears must reactivate.
        Tenant.objects.filter(pk=tenant.pk).update(
            lifecycle_status=Tenant.LifecycleStatus.SUSPENDED,
            suspended_at=timezone.now(),
            payment_overdue_since=timezone.now(),
        )
        tenant.refresh_from_db()
        sub, invoice, _start, end = self._unpaid_period(tenant, self.plans["starter"])

        quote = upgrade_proration_quote(tenant, self.plans["starter"], self.plans["growth"])
        # 99 unpaid base + (149-99) x 15/30 = 25 prorated.
        self.assertEqual(quote["base_amount_due"], Decimal("99.00"))
        self.assertEqual(quote["prorated_amount"], Decimal("25.00"))
        self.assertEqual(quote["amount"], Decimal("124.00"))
        self.assertEqual(quote["base_invoice_ids"], [invoice.id])

        req = create_tier_upgrade_request(
            tenant=tenant, requester=None, target_plan_code="growth"
        )
        # Paying only the difference is refused; request stays pending.
        with self.assertRaisesMessage(ValueError, "124.00"):
            decide_tier_upgrade_request(
                request_id=req.id, decision="approve", actor=None,
                invoice_amount="25.00",
            )
        req.refresh_from_db()
        self.assertEqual(req.status, "pending")
        invoice.refresh_from_db()
        self.assertNotEqual(invoice.status, SubscriptionInvoice.Status.PAID)

        result = decide_tier_upgrade_request(
            request_id=req.id, decision="approve", actor=None,
            invoice_amount="124.00",
        )
        self.assertEqual(result.prorated_amount, Decimal("124.00"))
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, SubscriptionInvoice.Status.PAID)
        self.assertIsNotNone(invoice.paid_at)
        tenant.refresh_from_db()
        self.assertEqual(tenant.plan_id, self.plans["growth"].id)
        self.assertEqual(tenant.lifecycle_status, Tenant.LifecycleStatus.ACTIVE)
        self.assertIsNone(tenant.payment_overdue_since)
        sub.refresh_from_db()
        self.assertEqual(sub.end_date, end)

    def test_proration_basis_is_amount_actually_paid_not_today_price(self):
        from sales.billing import upgrade_proration_quote
        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Profile

        tenant = _tenant("p1na-basis", self.plans["starter"])
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        start = self.today - timedelta(days=15)
        end = self.today + timedelta(days=15)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="active",
            start_date=start, end_date=end,
        )
        SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plans["starter"], amount=Decimal("99.00"),
            currency="MAD", period_start=start, period_end=end, due_date=start,
            status=SubscriptionInvoice.Status.PAID,
        )
        # Operator raises starter 99 -> 129 mid-period: the owner paid
        # 99, so the diff is still (149-99) x 15/30 = 25, not 10.
        self.plans["starter"].price_monthly = Decimal("129.00")
        self.plans["starter"].save(update_fields=["price_monthly"])
        quote = upgrade_proration_quote(tenant, self.plans["starter"], self.plans["growth"])
        self.assertEqual(quote["current_amount"], Decimal("99.00"))
        self.assertEqual(quote["amount"], Decimal("25.00"))
        self.assertEqual(quote["base_amount_due"], Decimal("0.00"))

    def test_pending_request_serializes_live_quote_for_admin_prompt(self):
        from sales.serializers import TierUpgradeRequestSerializer
        from sales.services import create_tier_upgrade_request

        tenant = _tenant("p1na-serquote", self.plans["starter"])
        self._unpaid_period(tenant, self.plans["starter"])
        req = create_tier_upgrade_request(
            tenant=tenant, requester=None, target_plan_code="growth"
        )
        data = TierUpgradeRequestSerializer(req).data
        self.assertEqual(data["proration_quote"]["amount"], "124.00")
        self.assertEqual(data["proration_quote"]["base_amount_due"], "99.00")
        self.assertEqual(data["proration_quote"]["prorated_amount"], "25.00")


class CatchUpAndTrialReminderTests(P1NextABase):
    def test_catchup_generates_every_elapsed_period(self):
        from sales.billing import add_one_month, record_payment, sync_tenant_billing
        from sales.models import Subscription, SubscriptionInvoice
        from tenancy.models import Profile, Tenant

        tenant = _tenant("p1na-catchup", self.plans["starter"])
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        # Trial ended ~3 months ago, never paid: only the first invoice
        # exists on record.
        trial_end = self.today - timedelta(days=95)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="trialing",
            trial_ends_at=timezone.now() - timedelta(days=95),
            end_date=trial_end,
        )
        SubscriptionInvoice.objects.create(
            tenant=tenant, plan=self.plans["starter"], amount=Decimal("99.00"),
            currency="MAD", period_start=trial_end,
            period_end=add_one_month(trial_end), due_date=trial_end,
            status=SubscriptionInvoice.Status.DUE,
        )
        state = sync_tenant_billing(tenant)
        invoices = list(
            SubscriptionInvoice.objects.filter(tenant=tenant).order_by("period_start")
        )
        # Every elapsed period materialised, not just the first month.
        self.assertGreaterEqual(len(invoices), 3)
        self.assertEqual(
            state["arrears"]["arrears_count"],
            len([i for i in invoices if i.due_date <= self.today]),
        )
        self.assertEqual(
            Decimal(state["arrears"]["arrears_total"]),
            Decimal("99.00") * state["arrears"]["arrears_count"],
        )
        self.assertEqual(state["status"], "suspended")
        # Idempotent: a second sync creates nothing new.
        sync_tenant_billing(tenant)
        self.assertEqual(
            SubscriptionInvoice.objects.filter(tenant=tenant).count(), len(invoices)
        )
        # Paying only the oldest month does NOT reactivate (arrears left).
        record_payment(invoices[0].id, actor=None, amount="99.00")
        tenant.refresh_from_db()
        self.assertEqual(tenant.lifecycle_status, Tenant.LifecycleStatus.SUSPENDED)
        # Paying every due invoice reactivates even though a future
        # renewal invoice may exist.
        for inv in SubscriptionInvoice.objects.filter(tenant=tenant).exclude(
            status__in=("paid", "void")
        ):
            if inv.due_date <= self.today:
                record_payment(inv.id, actor=None, amount=str(inv.amount))
        tenant.refresh_from_db()
        self.assertEqual(tenant.lifecycle_status, Tenant.LifecycleStatus.ACTIVE)
        self.assertIsNone(tenant.payment_overdue_since)

    def test_trial_ending_reminders_deduped_3d_1d_no_double_mail(self):
        from django.contrib.auth import get_user_model

        from sales.billing import maybe_send_billing_reminder, sync_tenant_billing
        from sales.models import AdminAuditLog, Subscription
        from tenancy.models import Profile

        owner = get_user_model().objects.create_user(
            username="p1na-owner", email="owner@p1na.ma", password="x-password-9"
        )
        tenant = _tenant("p1na-trial", self.plans["starter"], owner=owner)
        Profile.objects.create(tenant=tenant, menu_only_mode=True)
        trial_end_date = self.today + timedelta(days=3)
        Subscription.objects.create(
            tenant=tenant, plan=self.plans["starter"], status="trialing",
            trial_ends_at=timezone.now() + timedelta(days=3),
            end_date=trial_end_date,
        )
        state = sync_tenant_billing(tenant)
        self.assertTrue(state["in_trial"])
        with patch(
            "accounts.messaging.send_renewal_reminder_email", return_value=1
        ) as send:
            self.assertTrue(maybe_send_billing_reminder(tenant, state))
            # Same bucket again: deduped, and no generic due_soon mail.
            self.assertFalse(maybe_send_billing_reminder(tenant, state))
        self.assertEqual(send.call_count, 1)
        self.assertEqual(send.call_args.kwargs["stage"], "trial_ending")
        self.assertEqual(send.call_args.kwargs["amount_due"], "99.00")

        # One day left: a second, distinct warning fires once.
        Subscription.objects.filter(tenant=tenant).update(
            trial_ends_at=timezone.now() + timedelta(days=1),
            end_date=self.today + timedelta(days=1),
        )
        state = sync_tenant_billing(tenant)
        with patch(
            "accounts.messaging.send_renewal_reminder_email", return_value=1
        ) as send:
            self.assertTrue(maybe_send_billing_reminder(tenant, state))
            self.assertFalse(maybe_send_billing_reminder(tenant, state))
        self.assertEqual(send.call_count, 1)
        self.assertEqual(
            AdminAuditLog.objects.filter(
                tenant=tenant,
                action=AdminAuditLog.Actions.BILLING_REMINDER_SENT,
            ).count(),
            2,
        )


class SignupPhoneClaimTests(P1NextABase):
    def setUp(self):
        super().setUp()
        # Identity abuse counters are cache-backed and shared across
        # the test process; isolate them (unique numbers below too).
        from django.core.cache import cache

        cache.clear()

    def _post_signup(self, phone="0612345601", email="new@p1na.ma"):
        from rest_framework.test import APIRequestFactory

        from sales.billing_views import PublicSignupView

        request = APIRequestFactory().post(
            "/api/public/signup/",
            {
                "restaurant_name": "Claim Resto", "email": email,
                "phone": phone, "password": "correct-horse-9",
                "plan_code": "basic", "slug": "claim-resto",
            },
            format="json",
        )
        return PublicSignupView.as_view()(request)

    def test_existing_claim_refuses_signup_409_without_provisioning(self):
        from sales.models import SignupPhoneClaim

        SignupPhoneClaim.objects.create(
            phone_e164="+212612345601", source="self_signup"
        )
        with patch("sales.billing_views.provision_lead") as provision:
            resp = self._post_signup()
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "phone_exists")
        provision.assert_not_called()

    def test_profile_number_is_claimed_by_signal(self):
        from sales.models import SignupPhoneClaim
        from tenancy.models import Profile

        tenant = _tenant("p1na-profile", self.plans["starter"])
        Profile.objects.create(
            tenant=tenant, menu_only_mode=True, whatsapp="0655443322"
        )
        claim = SignupPhoneClaim.objects.get(phone_e164="+212655443322")
        self.assertEqual(claim.tenant_id, tenant.id)
        # A signup with that number now conflicts atomically.
        with patch("sales.billing_views.provision_lead") as provision:
            resp = self._post_signup(phone="+212655443322", email="other@p1na.ma")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "phone_exists")
        provision.assert_not_called()

    def test_stale_inflight_claim_reclaimed_and_released_on_refusal(self):
        from sales.models import SignupPhoneClaim

        stale = SignupPhoneClaim.objects.create(
            phone_e164="+212612345602", source="self_signup"
        )
        SignupPhoneClaim.objects.filter(pk=stale.pk).update(
            created_at=timezone.now() - timedelta(hours=2)
        )
        with patch(
            "sales.billing_views.provision_lead",
            side_effect=ValueError("provisioning refused"),
        ):
            resp = self._post_signup(phone="0612345602", email="stale@p1na.ma")
        self.assertEqual(resp.status_code, 400)
        # Reclaimed stale claim was released on refusal: retry possible.
        self.assertFalse(
            SignupPhoneClaim.objects.filter(phone_e164="+212612345602").exists()
        )

    def test_claim_unique_constraint_is_the_race_authority(self):
        from django.db import IntegrityError, transaction

        from sales.models import SignupPhoneClaim

        SignupPhoneClaim.objects.create(phone_e164="+212600000001")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                SignupPhoneClaim.objects.create(phone_e164="+212600000001")


class AdminNotifyCarDocsTests(P1NextABase):
    def test_car_docs_notify_emails_platform_admins(self):
        from django.contrib.auth import get_user_model

        from accounts.ride_views import _notify_admins_car_docs

        User = get_user_model()
        User.objects.create_user(
            username="p1na-admin", email="admin@p1na.ma",
            password="x-password-9", role=User.Roles.PLATFORM_SUPERADMIN,
        )
        User.objects.create_user(
            username="p1na-owner2", email="owner2@p1na.ma",
            password="x-password-9", role=User.Roles.TENANT_OWNER,
        )
        driver = SimpleNamespace(
            id=4242, name="Driver One", phone="+212600000002", email=""
        )
        with patch("accounts.tasks.enqueue") as enqueue:
            _notify_admins_car_docs(driver)
        enqueue.assert_called_once()
        recipients = enqueue.call_args[0][4]
        self.assertIn("admin@p1na.ma", recipients)
        self.assertNotIn("owner2@p1na.ma", recipients)
