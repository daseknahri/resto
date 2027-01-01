"""P0-5 Magic devis price door + P0-6 trial-from-publish/founding lock
(31 Dec 2026, gap hunt kepoli-gap-hunt-20261231).

P0-5: a quote (devis) order could be confirmed with no price anywhere;
now the owner answers with a price (attempt logged), confirm is blocked
until priced (single + bulk), and the priced total is the order total.
P0-6: signup arms a trial that only starts at first publish (14d,
idempotent, never restarted by republish) and stores the founding
price lock (signup price, 12 months, same plan) that invoice minting
reads even after the plan price is raised. Wallet untouched/OFF.
"""
import itertools
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.test import TransactionTestCase
from django.utils import timezone
from django_tenants.utils import get_public_schema_name, schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()
SCHEMA = "p0_devis_trial_dt"
_seq = itertools.count(1)


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class DevisTrialPgTests(TransactionTestCase):
    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from django.db import connection
        from tenancy.models import Plan, Tenant
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name=SCHEMA).delete()
        cls._plan, _ = Plan.objects.get_or_create(
            code="online_ordering",
            defaults={"name": "Devis trial P2 plan",
                      "price_monthly": Decimal("149.00")})
        tenant = Tenant(schema_name=SCHEMA, name="Devis Trial Tenant",
                        slug="p0-devis-trial-dt", plan=cls._plan)
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant
        from accounts.models import User
        suffix = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(
            username=f"dt-owner-{suffix}", password="x-test-pass-123",
            role=User.Roles.TENANT_OWNER, tenant=tenant)

    @classmethod
    def tearDownClass(cls):
        try:
            from django.db import connection
            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE')
            cls.tenant_row.delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        cache.clear()
        self.factory = APIRequestFactory()
        with schema_context(SCHEMA):
            from menu.models import ConfirmationAttempt, Order, OrderItem
            ConfirmationAttempt.objects.all().delete()
            OrderItem.objects.all().delete()
            Order.objects.all().delete()
        with schema_context(get_public_schema_name()):
            from sales.models import Subscription, SubscriptionInvoice
            SubscriptionInvoice.objects.filter(
                tenant_id=self.tenant_row.id).delete()
            Subscription.objects.filter(tenant_id=self.tenant_row.id).delete()
            from tenancy.models import Profile
            Profile.objects.filter(tenant_id=self.tenant_row.id).update(
                is_menu_published=False, published_at=None)

    # -- helpers ------------------------------------------------------
    def _quote_order(self, total="0.00", priced_total="0.00"):
        from menu.models import Order, OrderItem
        n = next(_seq)
        with schema_context(SCHEMA):
            order = Order.objects.create(
                order_number=f"DT-{n:05d}", status="pending",
                fulfillment_type="delivery", customer_name="Magic",
                customer_phone="0612345678", total=Decimal(total))
            if Decimal(priced_total) > 0:
                OrderItem.objects.create(
                    order=order, dish_slug="cartons", dish_name="Cartons",
                    unit_price=Decimal(priced_total), qty=1,
                    subtotal=Decimal(priced_total), selling_mode="fixed")
            OrderItem.objects.create(
                order=order, dish_slug="nettoyage", dish_name="Nettoyage",
                unit_price=Decimal("0"), qty=1, selling_mode="quote")
            return order

    def _call(self, method, path, view, data=None, **view_kw):
        req = getattr(self.factory, method)(path, data or {}, format="json")
        force_authenticate(req, user=self.owner)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return view(req, **view_kw)

    def _price(self, order_id, data):
        from menu.confirm_centre import QuotePriceView
        return self._call(
            "post", f"/api/owner/orders/{order_id}/quote-price/",
            QuotePriceView.as_view(), data=data, order_id=order_id)

    def _patch_status(self, order_id, data):
        from menu.views import OwnerOrderStatusUpdateView
        return self._call("patch", f"/api/owner/orders/{order_id}/status/",
                          OwnerOrderStatusUpdateView.as_view(), data=data,
                          order_id=order_id)

    # -- P0-5 devis price door ---------------------------------------
    def test_confirm_unpriced_quote_blocked_named_error(self):
        order = self._quote_order()
        resp = self._patch_status(order.id, {
            "status": "confirmed", "confirmation_call": True,
            "channel": "call", "idempotency_key": str(uuid.uuid4())})
        self.assertEqual(resp.status_code, 422, getattr(resp, "data", resp))
        self.assertEqual(resp.data["code"], "quote_price_required")
        with schema_context(SCHEMA):
            order.refresh_from_db()
            self.assertEqual(order.status, "pending")

    def test_price_then_confirm_total_set_attempt_logged(self):
        order = self._quote_order(total="200.00", priced_total="200.00")
        key = str(uuid.uuid4())
        resp = self._price(order.id, {
            "amount": "350.50", "idempotency_key": key})
        self.assertEqual(resp.status_code, 201, getattr(resp, "data", resp))
        self.assertEqual(resp.data["order"]["quote_price"], "350.50")
        self.assertEqual(resp.data["order"]["total"], "550.50")
        with schema_context(SCHEMA):
            order.refresh_from_db()
            self.assertEqual(order.total, Decimal("550.50"))
            self.assertEqual(order.quote_price, Decimal("350.50"))
            self.assertIsNotNone(order.quote_priced_at)
            outcomes = list(order.confirmation_attempts
                            .values_list("outcome", flat=True))
            self.assertEqual(outcomes, ["quote_priced"])
        # Replay same key+amount: no double total, no second attempt.
        resp2 = self._price(order.id, {
            "amount": "350.50", "idempotency_key": key})
        self.assertEqual(resp2.status_code, 200)
        self.assertTrue(resp2.data["replayed"])
        with schema_context(SCHEMA):
            order.refresh_from_db()
            self.assertEqual(order.total, Decimal("550.50"))
            self.assertEqual(order.confirmation_attempts.count(), 1)
        # Correction with a new key adjusts by delta only.
        resp3 = self._price(order.id, {
            "amount": "300.00", "idempotency_key": str(uuid.uuid4())})
        self.assertEqual(resp3.status_code, 201, getattr(resp3, "data", resp3))
        with schema_context(SCHEMA):
            order.refresh_from_db()
            self.assertEqual(order.total, Decimal("500.00"))
        # Queue now shows the real total, still flagged quote.
        from menu.confirm_centre import ConfirmationQueueView
        queue = self._call("get", "/api/owner/orders/confirmation-queue/",
                           ConfirmationQueueView.as_view())
        row = queue.data["results"][0]
        self.assertTrue(row["quote"])
        self.assertEqual(row["quote_price"], "300.00")
        self.assertEqual(row["total"], "500.00")
        # Confirm now works (stock decrement path unchanged).
        resp4 = self._patch_status(order.id, {
            "status": "confirmed", "confirmation_call": True,
            "channel": "whatsapp", "idempotency_key": str(uuid.uuid4())})
        self.assertEqual(resp4.status_code, 200, getattr(resp4, "data", resp4))
        with schema_context(SCHEMA):
            order.refresh_from_db()
            self.assertEqual(order.status, "confirmed")

    def test_price_bad_amounts_and_non_quote_refused(self):
        order = self._quote_order()
        for amount in ("0", "-5", "abc", "1_000", "10.005", "", None, True):
            resp = self._price(order.id, {
                "amount": amount, "idempotency_key": str(uuid.uuid4())})
            self.assertEqual(resp.status_code, 422, (amount, resp.data))
            self.assertEqual(resp.data["code"], "bad_quote_price")
        resp = self._price(order.id, {"amount": "10.00"})
        self.assertEqual(resp.status_code, 422)
        self.assertEqual(resp.data["code"], "bad_idempotency_key")
        from menu.models import Order
        with schema_context(SCHEMA):
            plain = Order.objects.create(
                order_number=f"DT-P{next(_seq)}", status="pending",
                fulfillment_type="delivery", total=Decimal("90.00"))
        resp = self._price(plain.id, {
            "amount": "10.00", "idempotency_key": str(uuid.uuid4())})
        self.assertEqual(resp.status_code, 422)
        self.assertEqual(resp.data["code"], "not_a_quote_order")

    def test_bulk_confirm_skips_unpriced_quote_named(self):
        quote = self._quote_order()
        from menu.models import Order
        with schema_context(SCHEMA):
            plain = Order.objects.create(
                order_number=f"DT-B{next(_seq)}", status="pending",
                fulfillment_type="delivery", total=Decimal("90.00"))
        from menu.views import OwnerOrderBulkStatusView
        resp = self._call("post", "/api/owner/orders/bulk-status/",
                          OwnerOrderBulkStatusView.as_view(),
                          data={"status": "confirmed",
                                "order_ids": [quote.id, plain.id]})
        self.assertEqual(resp.status_code, 200, getattr(resp, "data", resp))
        self.assertEqual(resp.data["updated"], 1)
        self.assertEqual(resp.data["quote_price_required_order_ids"],
                         [quote.id])
        with schema_context(SCHEMA):
            quote.refresh_from_db()
            self.assertEqual(quote.status, "pending")

    # -- P0-6 trial from publish + founding lock ----------------------
    def _sub(self):
        from sales.models import Subscription
        with schema_context(get_public_schema_name()):
            return Subscription.objects.create(
                tenant_id=self.tenant_row.id, plan=self._plan)

    def test_signup_arms_trial_pending_and_founding_lock(self):
        from sales.billing import TRIAL_DAYS, arm_signup_trial, billing_state
        sub = self._sub()
        with schema_context(get_public_schema_name()):
            arm_signup_trial(sub, self._plan, today=date(2026, 12, 31))
            sub.refresh_from_db()
            self.assertEqual(sub.status, "trialing")
            self.assertTrue(sub.trial_pending_publish)
            self.assertIsNone(sub.trial_ends_at)
            self.assertIsNone(sub.end_date)
            self.assertEqual(sub.founding_locked_price, Decimal("149.00"))
            self.assertEqual(sub.founding_locked_until, date(2027, 12, 31))
            self.assertEqual(sub.founding_locked_plan_id, self._plan.id)
            state = billing_state(self.tenant_row)
            self.assertTrue(state["trial_pending_publish"])
            self.assertEqual(state["status"], "trialing")
            self.assertEqual(state["trial_days_total"], TRIAL_DAYS)
            self.assertIsNone(state["trial_ends_at"])

    def test_first_publish_starts_trial_republish_never_restarts(self):
        from sales.billing import arm_signup_trial, start_trial_on_first_publish
        sub = self._sub()
        with schema_context(get_public_schema_name()):
            arm_signup_trial(sub, self._plan, today=date(2026, 12, 31))
            now = timezone.now()
            self.assertTrue(
                start_trial_on_first_publish(self.tenant_row, now=now))
            sub.refresh_from_db()
            self.assertFalse(sub.trial_pending_publish)
            self.assertEqual(sub.trial_ends_at, now + timedelta(days=14))
            first_end = sub.trial_ends_at
            # Unpublish/republish (or any later call) never restarts.
            self.assertFalse(start_trial_on_first_publish(
                self.tenant_row, now=now + timedelta(days=3)))
            sub.refresh_from_db()
            self.assertEqual(sub.trial_ends_at, first_end)

    def test_profile_publish_transition_starts_trial(self):
        from sales.billing import arm_signup_trial
        from menu.models import Category, Dish, SuperCategory
        from tenancy.models import Profile
        from tenancy.serializers import ProfileSerializer
        sub = self._sub()
        with schema_context(get_public_schema_name()):
            arm_signup_trial(sub, self._plan, today=date(2026, 12, 31))
            profile, _ = Profile.objects.get_or_create(
                tenant_id=self.tenant_row.id)
            profile.is_menu_published = False
            profile.published_at = None
            profile.delivery_enabled = False
            profile.save(update_fields=[
                "is_menu_published", "published_at", "delivery_enabled"])
        with schema_context(SCHEMA):
            sup, _ = SuperCategory.objects.get_or_create(
                slug="dt-super", defaults={"name": "DT"})
            cat, _ = Category.objects.get_or_create(
                slug="dt-cat",
                defaults={"name": "DT", "is_published": True,
                          "super_category": sup})
            Dish.objects.get_or_create(
                slug="dt-dish",
                defaults={"name": "DT dish", "category": cat,
                          "price": Decimal("10.00"), "is_published": True})
            ser = ProfileSerializer(
                instance=profile, data={"is_menu_published": True},
                partial=True)
            self.assertTrue(ser.is_valid(), ser.errors)
            ser.save()
        with schema_context(get_public_schema_name()):
            sub.refresh_from_db()
            self.assertFalse(sub.trial_pending_publish)
            self.assertIsNotNone(sub.trial_ends_at)
            first_end = sub.trial_ends_at
            profile.refresh_from_db()
            self.assertTrue(profile.is_menu_published)
            # Unpublish + republish: trial end unchanged.
            profile.is_menu_published = False
            profile.published_at = None
            profile.save(update_fields=["is_menu_published", "published_at"])
        with schema_context(SCHEMA):
            ser = ProfileSerializer(
                instance=profile, data={"is_menu_published": True},
                partial=True)
            self.assertTrue(ser.is_valid(), ser.errors)
            ser.save()
        with schema_context(get_public_schema_name()):
            sub.refresh_from_db()
            self.assertEqual(sub.trial_ends_at, first_end)

    def test_founding_lock_bills_signup_price_at_month6(self):
        from sales.billing import arm_signup_trial, ensure_invoice_for_period
        from tenancy.models import Plan
        sub = self._sub()
        with schema_context(get_public_schema_name()):
            arm_signup_trial(sub, self._plan, today=date(2026, 12, 31))
            # Operator raises the plan price after signup.
            Plan.objects.filter(pk=self._plan.pk).update(
                price_monthly=Decimal("199.00"))
            try:
                self._plan.refresh_from_db()
                inv6 = ensure_invoice_for_period(
                    self.tenant_row, self._plan, date(2027, 6, 30))
                self.assertEqual(inv6.amount, Decimal("149.00"))
                # First period after the 12-month lock bills the new price.
                inv13 = ensure_invoice_for_period(
                    self.tenant_row, self._plan, date(2028, 1, 31))
                self.assertEqual(inv13.amount, Decimal("199.00"))
            finally:
                Plan.objects.filter(pk=self._plan.pk).update(
                    price_monthly=Decimal("149.00"))
                self._plan.refresh_from_db()
