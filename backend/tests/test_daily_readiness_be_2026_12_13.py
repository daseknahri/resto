"""Daily-readiness BE fix wave (13 Dec 2026) targeted tests.

Covers: returned-order closure (refund + redispatch + replay), owner
hand-in contract + idempotency + expiry, frozen/returned sweep
re-alert, scheduled auto-accept commission capture, reconcile delivery
commission, tip-to-driver, earnings-today breakdown, cash-out net of
COD held, push/WS net amounts, card/TPE tender + correction + Z lines,
kitchen-only permission, perm_void default, CELERY_TIMEZONE.
"""
import itertools
import uuid
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.conf import settings
from django.core.cache import cache
from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework.test import APIRequestFactory, force_authenticate

import _dbprobe

_DB_AVAILABLE = _dbprobe.db_available()
SCHEMA = "daily_be_20261213"
_phone_seq = itertools.count(600930010)
_seq = itertools.count(1)


def _uphone():
    return "+212" + str(next(_phone_seq))


class DefaultsUnitTests(SimpleTestCase):
    def test_celery_timezone_explicit(self):
        self.assertEqual(settings.CELERY_TIMEZONE, "Africa/Casablanca")

    def test_perm_defaults(self):
        from accounts.models import PlatformConfig, User
        from menu.models import OrderPayment

        self.assertFalse(User._meta.get_field("perm_void").default)
        self.assertFalse(User._meta.get_field("perm_kitchen").default)
        self.assertTrue(PlatformConfig._meta.get_field("tip_to_driver").default)
        self.assertIn("card", dict(OrderPayment.Method.choices))

    def test_offer_payload_effective_payout_and_net_due(self):
        from accounts.driver_realtime import offer_payload

        job = SimpleNamespace(
            id=7, order_number="ORD-X", driver_payout=Decimal("5.00"),
            delivery_fee=Decimal("20.00"), tip_amount=Decimal("7.00"),
            offer_expires_at=None, is_open_pool=False,
        )
        with patch("accounts.delivery_config.load_config",
                   return_value={"driver_min_payout": "10"}):
            payload = offer_payload(job, cod=(True, "70.00", "7.00"))
        # Min-floored effective payout, not the raw 5.00 snapshot.
        self.assertEqual(payload["payout"], "10.00")
        self.assertEqual(payload["driver_payout_effective"], "10.00")
        self.assertEqual(payload["cod_amount"], "70.00")
        self.assertEqual(payload["amount_due"], "70.00")
        self.assertEqual(payload["tip_amount"], "7.00")
        self.assertTrue(payload["collect_cash"])


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class DailyReadinessPgTests(TransactionTestCase):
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
        # Next9-C pin: unknown plan codes fail closed to P1
        # (menu+WhatsApp, no platform delivery), which now refuses
        # confirm-return redispatch. This fixture exercises delivery,
        # so it needs a real P3 plan code.
        cls._plan, _ = Plan.objects.get_or_create(
            code="full_pos", defaults={"name": "Daily BE plan"})
        tenant = Tenant(
            schema_name=SCHEMA, name="Daily BE Tenant",
            slug="daily-be-20261213", plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant

        from accounts.models import User
        from tenancy.models import Profile

        Profile.objects.create(
            tenant=tenant, auto_accept_orders=True,
            platform_delivery_enabled=True,
            delivery_commission_pct=Decimal("30"),
        )
        suffix = uuid.uuid4().hex[:8]
        cls.owner = User.objects.create_user(
            username=f"daily-owner-{suffix}", password="x",
            role=User.Roles.TENANT_OWNER, tenant=tenant)
        cls.kitchen = User.objects.create_user(
            username=f"daily-kitchen-{suffix}", password="x",
            role=User.Roles.TENANT_STAFF, tenant=tenant,
            perm_manage_orders=False, perm_kitchen=True)
        cls.staff = User.objects.create_user(
            username=f"daily-staff-{suffix}", password="x",
            role=User.Roles.TENANT_STAFF, tenant=tenant,
            perm_manage_orders=True)

    @classmethod
    def tearDownClass(cls):
        try:
            from django.db import connection
            from tenancy.models import Plan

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
            from menu.models import (
                Branch, Category, Dish, Order, OrderItem, OrderPayment,
                Shift, SuperCategory,
            )

            OrderPayment.objects.all().delete()
            OrderItem.objects.all().delete()
            Order.objects.all().delete()
            Dish.objects.all().delete()
            Category.objects.all().delete()
            SuperCategory.objects.all().delete()
            Shift.objects.all().delete()
            Branch.objects.all().delete()
            self._branch = Branch.objects.create(
                name="Daily", slug="main", is_default=True, is_active=True)
        # Public-schema money rows: clear for deterministic assertions.
        from accounts.models import (
            DeliveryJob, DriverCashHandIn, DriverCashoutRequest,
            PlatformBalance, PlatformBalanceTransaction, PlatformConfig,
            WalletTransaction,
        )

        for model in (DriverCashHandIn, DriverCashoutRequest, DeliveryJob,
                      WalletTransaction, PlatformBalanceTransaction,
                      PlatformBalance, PlatformConfig):
            model.objects.all()._raw_delete(using="default")

    # ── helpers ──────────────────────────────────────────────────────────
    def _call(self, view, method, url, body, user, **kwargs):
        req = getattr(self.factory, method)(url, body or {}, format="json")
        force_authenticate(req, user=user)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            return view.as_view()(req, **kwargs)

    def _order(self, total="120.00", **kw):
        from menu.models import Order

        n = next(_seq)
        defaults = dict(
            order_number=f"ORD-DAILY-{n}",
            source=Order.Source.MARKETPLACE,
            status=Order.Status.OUT_FOR_DELIVERY,
            payment_status=Order.PaymentStatus.PAID,
            customer_name="Daily Tester",
            total=Decimal(total),
            wallet_amount_paid=Decimal(total),
            delivery_fee=Decimal("20.00"),
            commission_amount=Decimal("10.00"),
            commission_rate_applied=Decimal("10.00"),
            currency="MAD",
            branch=self._branch,
            fulfillment_type=Order.FulfillmentType.DELIVERY,
        )
        defaults.update(kw)
        with schema_context(SCHEMA):
            return Order.objects.create(**defaults)

    def _customer(self, balance="0.00", **kw):
        from accounts.models import Customer

        defaults = dict(name="Cust", wallet_balance=Decimal(balance),
                        phone=_uphone(), phone_verified=True)
        defaults.update(kw)
        return Customer.objects.create(**defaults)

    def _driver(self, balance="0.00"):
        return self._customer(
            balance, name="Driver", is_driver=True, driver_approved=True,
            is_driver_online=True, driver_lat=33.59, driver_lng=-7.61,
            driver_position_updated_at=timezone.now())

    def _job(self, order, driver=None, **kw):
        from accounts.models import DeliveryJob

        defaults = dict(
            tenant_id=self.tenant_row.id, order_number=order.order_number,
            driver=driver, status=DeliveryJob.Status.RETURNED,
            delivery_fee=Decimal("20.00"), driver_payout=Decimal("14.00"),
            platform_commission=Decimal("6.00"),
            picked_up_at=timezone.now(), returned_at=timezone.now(),
            pickup_address="1 Rue A", delivery_address="2 Rue B",
        )
        defaults.update(kw)
        return DeliveryJob.objects.create(**defaults)

    def _clock_in(self, user):
        from menu.models import Shift

        with schema_context(SCHEMA):
            Shift.objects.create(user_id=user.id, user_name=user.username,
                                 clock_in=timezone.now(), clock_out=None)

    def _journal_net(self, reference):
        from accounts.models import PlatformBalanceTransaction as PBT
        from django.db.models import Sum

        agg = PBT.objects.filter(reference=reference).aggregate(
            cap=Sum("amount", filter=__import__("django.db.models", fromlist=["Q"]).Q(type=PBT.Type.CAPTURE)),
            rev=Sum("amount", filter=__import__("django.db.models", fromlist=["Q"]).Q(type=PBT.Type.REVERSAL)),
        )
        return (agg["cap"] or Decimal("0")) - (agg["rev"] or Decimal("0"))

    # ── 1. returned closure ─────────────────────────────────────────────
    def test_confirm_return_refund_cancel_closes_everything(self):
        from accounts.models import WalletTransaction
        from accounts.wallet_service import (
            capture_delivery_commission,
            capture_marketplace_commission,
        )
        from menu.models import Order
        from menu.views import OwnerDeliveryJobActionView

        customer = self._customer("0.00")
        driver = self._driver()
        order = self._order(customer=customer)
        job = self._job(order, driver)
        with schema_context(SCHEMA):
            capture_marketplace_commission(
                order, tenant_id=self.tenant_row.id)
        capture_delivery_commission(job)
        self.assertEqual(self._journal_net(f"delivery-commission:{job.id}"),
                         Decimal("6.00"))

        resp = self._call(
            OwnerDeliveryJobActionView, "post",
            f"/api/owner/orders/{order.id}/delivery-action/",
            {"action": "confirm_return"}, self.owner, order_id=order.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["resolution"], "returned_refunded")
        self.assertEqual(resp.data["order_status"], "cancelled")
        self.assertFalse(resp.data["idempotent_replay"])
        with schema_context(SCHEMA):
            fresh = Order.objects.get(pk=order.pk)
        self.assertEqual(fresh.status, Order.Status.CANCELLED)
        self.assertEqual(fresh.payment_status, Order.PaymentStatus.UNPAID)
        customer.refresh_from_db()
        self.assertEqual(customer.wallet_balance, Decimal("120.00"))
        driver.refresh_from_db()
        # Return pay = 50% of min-floored payout (14.00) = 7.00.
        self.assertEqual(driver.wallet_balance, Decimal("7.00"))
        self.assertEqual(
            WalletTransaction.objects.filter(
                idempotency_key=f"return:{job.id}").count(), 1)
        job.refresh_from_db()
        self.assertEqual(job.resolution, "returned_refunded")
        self.assertIsNotNone(job.return_confirmed_at)
        self.assertEqual(self._journal_net(f"delivery-commission:{job.id}"),
                         Decimal("0.00"))
        # Marketplace commission reversed too (journal net for order = 0
        # excluding the delivery reference).
        from accounts.models import PlatformBalanceTransaction as PBT
        from django.db.models import Q, Sum

        agg = PBT.objects.filter(order_number=order.order_number).exclude(
            reference__startswith="delivery-commission:").aggregate(
            cap=Sum("amount", filter=Q(type=PBT.Type.CAPTURE)),
            rev=Sum("amount", filter=Q(type=PBT.Type.REVERSAL)))
        self.assertEqual((agg["cap"] or 0) - (agg["rev"] or 0), 0)

        # Replay: same shape, no double money.
        resp2 = self._call(
            OwnerDeliveryJobActionView, "post",
            f"/api/owner/orders/{order.id}/delivery-action/",
            {"action": "confirm_return"}, self.owner, order_id=order.id)
        self.assertEqual(resp2.status_code, 200, resp2.data)
        self.assertTrue(resp2.data["idempotent_replay"])
        customer.refresh_from_db()
        driver.refresh_from_db()
        self.assertEqual(customer.wallet_balance, Decimal("120.00"))
        self.assertEqual(driver.wallet_balance, Decimal("7.00"))

    def test_confirm_return_redispatch_reoffers_and_keeps_commission(self):
        from accounts.models import DeliveryJob
        from accounts.wallet_service import capture_delivery_commission
        from menu.models import Order
        from menu.views import OwnerDeliveryJobActionView

        driver = self._driver()
        order = self._order()
        job = self._job(order, driver)
        capture_delivery_commission(job)

        with patch("accounts.dispatch.offer_to_next_driver"):
            resp = self._call(
                OwnerDeliveryJobActionView, "post",
                f"/api/owner/orders/{order.id}/delivery-action/",
                {"action": "confirm_return", "outcome": "redispatch"},
                self.owner, order_id=order.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["resolution"], "returned_redispatched")
        self.assertEqual(resp.data["order_status"], "ready")
        job.refresh_from_db()
        self.assertEqual(job.status, DeliveryJob.Status.SEARCHING)
        self.assertIsNone(job.driver_id)
        self.assertEqual(job.declined_by, [driver.id])
        self.assertIsNone(job.picked_up_at)
        with schema_context(SCHEMA):
            self.assertEqual(Order.objects.get(pk=order.pk).status,
                             Order.Status.READY)
        driver.refresh_from_db()
        self.assertEqual(driver.wallet_balance, Decimal("7.00"))
        # Commission stays captured for the re-delivery.
        self.assertEqual(self._journal_net(f"delivery-commission:{job.id}"),
                         Decimal("6.00"))
        # Refund after redispatch is refused.
        resp2 = self._call(
            OwnerDeliveryJobActionView, "post",
            f"/api/owner/orders/{order.id}/delivery-action/",
            {"action": "confirm_return", "outcome": "refund_cancel"},
            self.owner, order_id=order.id)
        self.assertEqual(resp2.status_code, 409)
        self.assertEqual(resp2.data["code"], "already_redispatched")

    # ── 2/3/7. hand-in contract, idempotency, expiry ────────────────────
    def test_owner_handin_contract_and_idempotency(self):
        from accounts.cash_service import (
            CashHandInError,
            cash_held_map,
            expire_stale_handins,
            initiate_handin,
        )
        from accounts.models import DeliveryJob, DriverCashHandIn
        from menu.views import OwnerDriverCashHandInView

        driver = self._driver()
        order = self._order()
        self._job(order, driver, status=DeliveryJob.Status.DELIVERED,
                  cash_collected=Decimal("200.00"), returned_at=None)
        handin, _dup = initiate_handin(
            driver.id, Decimal("200.00"), tenant_id=self.tenant_row.id,
            idempotency_key="daily-key-1")
        # Same key + same payload replays; different amount mismatches;
        # another driver collides.
        again, _dup = initiate_handin(
            driver.id, Decimal("200.00"), tenant_id=self.tenant_row.id,
            idempotency_key="daily-key-1")
        self.assertEqual(again.id, handin.id)
        with self.assertRaises(CashHandInError) as ctx:
            initiate_handin(driver.id, Decimal("150.00"),
                            tenant_id=self.tenant_row.id,
                            idempotency_key="daily-key-1")
        self.assertEqual(ctx.exception.code, "idempotency_mismatch")
        other = self._driver()
        with self.assertRaises(CashHandInError) as ctx:
            initiate_handin(other.id, Decimal("200.00"),
                            tenant_id=self.tenant_row.id,
                            idempotency_key="daily-key-1")
        self.assertEqual(ctx.exception.code, "idempotency_collision")

        resp = self._call(OwnerDriverCashHandInView, "get",
                          "/api/owner/driver-cash-handin/", None, self.owner)
        self.assertEqual(resp.status_code, 200, resp.data)
        row = resp.data["results"][0]
        self.assertEqual(row["driver_name"], "Driver")
        self.assertEqual(row["restaurant_name"], "Daily BE Tenant")
        self.assertNotIn("code", row)
        self.assertIn("expires_at", row)

        # ID alone refused; code confirms.
        resp = self._call(
            OwnerDriverCashHandInView, "post",
            "/api/owner/driver-cash-handin/confirm/",
            {"handin_id": handin.id}, self.owner)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "missing_code")
        resp = self._call(
            OwnerDriverCashHandInView, "post",
            "/api/owner/driver-cash-handin/confirm/",
            {"code": handin.code, "handin_id": handin.id}, self.owner)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["handin"]["driver_name"], "Driver")
        self.assertEqual(resp.data["handin"]["restaurant_name"],
                         "Daily BE Tenant")
        self.assertNotIn("code", resp.data["handin"])
        self.assertEqual(cash_held_map([driver.id]).get(driver.id, 0), 0)

        # Terminal replay trap: cancelled hand-in + same key = fresh row.
        o2 = self._order()
        self._job(o2, driver, status=DeliveryJob.Status.DELIVERED,
                  cash_collected=Decimal("300.00"), returned_at=None)
        h2, _dup = initiate_handin(
            driver.id, Decimal("50.00"), tenant_id=self.tenant_row.id,
            idempotency_key="daily-key-2")
        DriverCashHandIn.objects.filter(pk=h2.pk).update(
            status=DriverCashHandIn.Status.CANCELLED)
        h3, _dup = initiate_handin(
            driver.id, Decimal("50.00"), tenant_id=self.tenant_row.id,
            idempotency_key="daily-key-2")
        self.assertNotEqual(h3.id, h2.id)
        self.assertEqual(h3.status, DriverCashHandIn.Status.PENDING)
        # Expiry releases the reservation.
        DriverCashHandIn.objects.filter(pk=h3.pk).update(
            created_at=timezone.now() - timezone.timedelta(hours=3))
        self.assertEqual(expire_stale_handins(), 1)
        h3.refresh_from_db()
        self.assertEqual(h3.status, DriverCashHandIn.Status.EXPIRED)

    def test_sweep_realerts_frozen_and_returned_hourly(self):
        from accounts.management.commands.sweep_delivery_jobs import Command
        from accounts.models import DeliveryJob

        driver = self._driver()
        o1 = self._order()
        frozen = self._job(
            o1, driver, status=DeliveryJob.Status.FROZEN,
            frozen_at=timezone.now() - timezone.timedelta(hours=2),
            returned_at=None)
        o2 = self._order()
        returned = self._job(
            o2, driver,
            returned_at=timezone.now() - timezone.timedelta(hours=2))
        alerts = []
        cmd = Command()
        count = cmd._realert_frozen_and_returned_jobs(
            timezone.now(),
            lambda tid, num, title, body: alerts.append((num, title)))
        self.assertEqual(count, 2)
        self.assertEqual(len(alerts), 2)
        # Throttled: immediate second pass alerts nobody.
        count2 = cmd._realert_frozen_and_returned_jobs(
            timezone.now(), lambda *a: alerts.append(a))
        self.assertEqual(count2, 0)
        frozen.refresh_from_db()
        returned.refresh_from_db()
        self.assertIsNotNone(frozen.owner_alerted_at)
        self.assertIsNotNone(returned.owner_alerted_at)

    # ── 4. scheduled auto-accept capture + reconcile ────────────────────
    def test_scheduled_auto_accept_captures_commission(self):
        from django.core.management import call_command
        from menu.models import Order

        order = self._order(
            status=Order.Status.SCHEDULED,
            scheduled_for=timezone.now() + timezone.timedelta(minutes=10))
        with patch("menu.push.push_new_order"), patch(
                "menu.views._notify_restaurant_new_order"), patch(
                "accounts.dispatch.start_dispatch"):
            call_command("release_scheduled_orders")
        with schema_context(SCHEMA):
            fresh = Order.objects.get(pk=order.pk)
        self.assertEqual(fresh.status, Order.Status.CONFIRMED)
        self.assertGreater(fresh.commission_captured, 0)
        from accounts.models import DeliveryJob

        job = DeliveryJob.objects.get(
            tenant_id=self.tenant_row.id, order_number=order.order_number)
        self.assertGreater(
            self._journal_net(f"delivery-commission:{job.id}"), 0)

    def test_reconcile_delivery_commission_checks_and_repairs(self):
        import io

        from accounts.management.commands.reconcile_platform_balance import (
            Command,
        )
        from accounts.models import DeliveryJob
        from accounts.wallet_service import capture_delivery_commission
        from menu.models import Order

        # Missing capture: confirmed order, snapshot, no journal, old job.
        o1 = self._order(status=Order.Status.CONFIRMED)
        j1 = self._job(o1, self._driver(),
                       status=DeliveryJob.Status.ASSIGNED, returned_at=None)
        DeliveryJob.objects.filter(pk=j1.pk).update(
            created_at=timezone.now() - timezone.timedelta(hours=2))
        # Missing reversal: cancelled order with captured commission.
        o2 = self._order(status=Order.Status.CANCELLED)
        j2 = self._job(o2, self._driver(),
                       status=DeliveryJob.Status.CANCELLED, returned_at=None)
        capture_delivery_commission(j2)
        # Drift: counter lies vs journal.
        o3 = self._order(status=Order.Status.CONFIRMED)
        j3 = self._job(o3, self._driver(),
                       status=DeliveryJob.Status.ASSIGNED, returned_at=None)
        capture_delivery_commission(j3)
        DeliveryJob.objects.filter(pk=j3.pk).update(
            delivery_commission_captured=Decimal("99.00"))

        cmd = Command(stdout=io.StringIO())
        cmd.limit = 0
        cmd.do_fix = False
        cmd.dry_run = False
        cmd.capture_missing = False
        cmd.fix_missing_reversal = False
        counts = cmd._check_delivery_commission()
        self.assertEqual(counts["missing_capture"], 1)
        self.assertEqual(counts["missing_reversal"], 1)
        self.assertEqual(counts["drift"], 1)

        cmd.capture_missing = True
        cmd.fix_missing_reversal = True
        cmd.do_fix = True
        counts = cmd._check_delivery_commission()
        self.assertEqual(counts["captured_missing"], 1)
        self.assertEqual(counts["fixed_missing_reversal"], 1)
        self.assertEqual(counts["fixed"], 1)
        self.assertEqual(self._journal_net(f"delivery-commission:{j1.id}"),
                         Decimal("6.00"))
        self.assertEqual(self._journal_net(f"delivery-commission:{j2.id}"),
                         Decimal("0.00"))

    # ── 5. tip, earnings today, cash-out net ────────────────────────────
    def test_tip_paid_to_driver_and_configurable(self):
        from accounts.models import PlatformConfig, WalletTransaction
        from accounts.views import _credit_driver_earnings

        driver = self._driver()
        o1 = self._order()
        job = self._job(o1, driver, tip_amount=Decimal("7.00"))
        _credit_driver_earnings(job)
        driver.refresh_from_db()
        self.assertEqual(driver.wallet_balance, Decimal("21.00"))  # 14 + 7
        self.assertEqual(WalletTransaction.objects.filter(
            idempotency_key=f"tip:{job.id}").count(), 1)
        # Replay never double-pays tip or earning.
        _credit_driver_earnings(job)
        driver.refresh_from_db()
        self.assertEqual(driver.wallet_balance, Decimal("21.00"))

        cfg = PlatformConfig.get_solo()
        cfg.tip_to_driver = False
        cfg.save(update_fields=["tip_to_driver"])
        o2 = self._order()
        job2 = self._job(o2, driver, tip_amount=Decimal("7.00"))
        _credit_driver_earnings(job2)
        driver.refresh_from_db()
        self.assertEqual(driver.wallet_balance, Decimal("35.00"))  # +14 only
        self.assertEqual(WalletTransaction.objects.filter(
            idempotency_key=f"tip:{job2.id}").count(), 0)

    def test_earnings_today_includes_return_noshow_tip(self):
        from accounts.driver_service import driver_earnings_summary
        from accounts.views import (
            _credit_driver_earnings,
            _credit_driver_noshow,
            _credit_driver_return,
        )

        driver = self._driver()
        o1 = self._order()
        from accounts.models import DeliveryJob

        _credit_driver_earnings(self._job(
            o1, driver, tip_amount=Decimal("7.00"),
            status=DeliveryJob.Status.DELIVERED,
            delivered_at=timezone.now(), returned_at=None))
        o2 = self._order()
        _credit_driver_return(self._job(o2, driver))
        o3 = self._order()
        _credit_driver_noshow(self._job(o3, driver))
        summary = driver_earnings_summary(driver.id)
        self.assertEqual(summary["tips_today"], Decimal("7.00"))
        self.assertGreater(summary["return_no_show_today"], 0)
        self.assertEqual(
            summary["earned_today"],
            Decimal("14.00") + Decimal("7.00")
            + summary["return_no_show_today"])

    def test_cashout_blocked_net_of_cod_held(self):
        from accounts.driver_service import (
            CashoutError,
            confirm_cashout,
            create_cashout_request,
        )
        from accounts.models import DeliveryJob

        driver = self._driver("500.00")
        order = self._order()
        self._job(order, driver, status=DeliveryJob.Status.DELIVERED,
                  cash_collected=Decimal("400.00"), returned_at=None)
        # Balance 500, COD held 400 -> net available 100.
        with self.assertRaises(CashoutError) as ctx:
            create_cashout_request(driver.id, Decimal("200.00"))
        self.assertEqual(ctx.exception.code,
                         "cashout_exceeds_net_of_cod_held")
        req = create_cashout_request(driver.id, Decimal("100.00"))
        # COD held grows before confirm -> confirm re-check blocks, stays
        # pending.
        o2 = self._order()
        self._job(o2, driver, status=DeliveryJob.Status.DELIVERED,
                  cash_collected=Decimal("50.00"), returned_at=None)
        with self.assertRaises(CashoutError):
            confirm_cashout(req.code, tenant_id=self.tenant_row.id,
                            actor_user_id=self.owner.id)
        req.refresh_from_db()
        self.assertEqual(req.status, "pending")

    def test_realtime_cod_is_net_of_wallet_paid(self):
        from accounts.driver_realtime import _cod_for_job
        from menu.models import Order

        order = self._order(
            payment_status=Order.PaymentStatus.UNPAID,
            wallet_amount_paid=Decimal("50.00"),
            tip_amount=Decimal("7.00"))
        job = SimpleNamespace(
            tenant_id=self.tenant_row.id, order_number=order.order_number)
        collect, due, tip = _cod_for_job(job)
        self.assertTrue(collect)
        self.assertEqual(due, "70.00")
        self.assertEqual(tip, "7.00")

    # ── 8. card tender ──────────────────────────────────────────────────
    def test_card_tender_recording_and_correction(self):
        from menu.models import Order, OrderPayment
        from menu.revenue import split_revenue_for_orders
        from menu.views import (
            OwnerOrderMarkPaidView,
            StaffOrderPaymentView,
            StaffPaymentMethodCorrectionView,
        )

        self._clock_in(self.staff)
        # Staff payment by card settles, recorded as card (not cash).
        o1 = self._order(
            total="80.00", status=Order.Status.CONFIRMED,
            payment_status=Order.PaymentStatus.UNPAID,
            wallet_amount_paid=Decimal("0"),
            fulfillment_type=Order.FulfillmentType.TABLE)
        resp = self._call(
            StaffOrderPaymentView, "post",
            f"/api/staff/orders/{o1.id}/payments/",
            {"method": "card", "amount": "80.00"}, self.staff,
            order_id=o1.id)
        self.assertEqual(resp.status_code, 201, resp.data)
        with schema_context(SCHEMA):
            pay = OrderPayment.objects.get(order_id=o1.id)
            self.assertEqual(pay.method, "card")
            split = split_revenue_for_orders(
                Order.objects.filter(pk=o1.pk),
                tenant_id=self.tenant_row.id)
        self.assertEqual(split["card"], Decimal("80.00"))
        self.assertEqual(split["cash"], Decimal("0.00"))

        # Mark-paid card_amount leg + payment_method attestation.
        o2 = self._order(
            total="60.00", status=Order.Status.CONFIRMED,
            payment_status=Order.PaymentStatus.UNPAID,
            wallet_amount_paid=Decimal("0"),
            fulfillment_type=Order.FulfillmentType.TABLE)
        resp = self._call(
            OwnerOrderMarkPaidView, "post",
            f"/api/owner/orders/{o2.id}/mark-paid/",
            {"card_amount": "60.00"}, self.owner, order_id=o2.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["card_recorded"], "60.00")
        o3 = self._order(
            total="45.00", status=Order.Status.CONFIRMED,
            payment_status=Order.PaymentStatus.UNPAID,
            wallet_amount_paid=Decimal("0"),
            fulfillment_type=Order.FulfillmentType.TABLE)
        resp = self._call(
            OwnerOrderMarkPaidView, "post",
            f"/api/owner/orders/{o3.id}/mark-paid/",
            {"payment_method": "card"}, self.owner, order_id=o3.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["card_recorded"], "45.00")
        with schema_context(SCHEMA):
            self.assertEqual(
                OrderPayment.objects.get(order_id=o3.id).method, "card")

        # Correction cash->card relabel; card->wallet rejected.
        with schema_context(SCHEMA):
            cash_pay = OrderPayment.objects.create(
                order_id=o1.id, amount=Decimal("10.00"), method="cash",
                recorded_by_name="Daily")
        resp = self._call(
            StaffPaymentMethodCorrectionView, "post",
            f"/api/staff/orders/{o1.id}/payments/{cash_pay.id}/correct-method/",
            {"method": "card"}, self.staff,
            order_id=o1.id, payment_id=cash_pay.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["method"], "card")
        self.assertEqual(resp.data["original_method"], "cash")
        resp = self._call(
            StaffPaymentMethodCorrectionView, "post",
            f"/api/staff/orders/{o1.id}/payments/{cash_pay.id}/correct-method/",
            {"method": "wallet"}, self.staff,
            order_id=o1.id, payment_id=cash_pay.id)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "card_to_wallet_not_allowed")

    # ── 9. kitchen-only permission ──────────────────────────────────────
    def test_kitchen_only_role(self):
        from menu.models import Category, Dish, Order, SuperCategory
        from menu.views import (
            DishViewSet,
            OwnerOrderListView,
            OwnerOrderMarkPaidView,
            OwnerOrderStatusUpdateView,
        )

        self._clock_in(self.kitchen)
        order = self._order(
            status=Order.Status.PENDING,
            payment_status=Order.PaymentStatus.UNPAID,
            wallet_amount_paid=Decimal("0"),
            fulfillment_type=Order.FulfillmentType.TABLE)
        resp = self._call(OwnerOrderListView, "get", "/api/owner/orders/",
                          None, self.kitchen)
        self.assertEqual(resp.status_code, 200, resp.data)
        resp = self._call(
            OwnerOrderStatusUpdateView, "patch",
            f"/api/owner/orders/{order.id}/status/",
            {"status": "confirmed"}, self.kitchen, order_id=order.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        resp = self._call(
            OwnerOrderStatusUpdateView, "patch",
            f"/api/owner/orders/{order.id}/status/",
            {"status": "cancelled"}, self.kitchen, order_id=order.id)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data["code"], "kitchen_forbidden_transition")
        resp = self._call(
            OwnerOrderMarkPaidView, "post",
            f"/api/owner/orders/{order.id}/mark-paid/", {},
            self.kitchen, order_id=order.id)
        self.assertEqual(resp.status_code, 403)

        with schema_context(SCHEMA):
            sup = SuperCategory.objects.create(name="Food", slug="food")
            cat = Category.objects.create(
                name="Mains", slug="mains", super_category=sup)
            dish = Dish.objects.create(
                name="Tagine", slug="tagine", category=cat,
                price=Decimal("50.00"), is_available=True,
                is_published=True)
        # 86 toggle allowed; menu edit refused.
        req = self.factory.patch(
            f"/api/dishes/{dish.id}/", {"is_available": False},
            format="json")
        force_authenticate(req, user=self.kitchen)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            resp = DishViewSet.as_view({"patch": "partial_update"})(
                req, pk=dish.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        req = self.factory.patch(
            f"/api/dishes/{dish.id}/", {"name": "Hacked"}, format="json")
        force_authenticate(req, user=self.kitchen)
        req.tenant = self.tenant_row
        with schema_context(SCHEMA):
            resp = DishViewSet.as_view({"patch": "partial_update"})(
                req, pk=dish.id)
        self.assertEqual(resp.status_code, 403)

    # ── 10. Z-report lines ──────────────────────────────────────────────
    def test_z_report_driver_cash_commission_card(self):
        from accounts.cash_service import confirm_handin, initiate_handin
        from accounts.models import DeliveryJob
        from accounts.wallet_service import capture_delivery_commission
        from menu.models import Order, OrderPayment
        from menu.views import OwnerZReportView

        driver = self._driver()
        # Completed paid order settled by card today.
        o1 = self._order(
            total="80.00", status=Order.Status.COMPLETED,
            payment_status=Order.PaymentStatus.PAID,
            wallet_amount_paid=Decimal("0"),
            fulfillment_type=Order.FulfillmentType.TABLE,
            status_updated_at=timezone.now())
        with schema_context(SCHEMA):
            OrderPayment.objects.create(
                order_id=o1.id, amount=Decimal("80.00"), method="card",
                recorded_by_name="Daily")
        # Driver holds COD, hand-in confirmed today, commission captured.
        o2 = self._order(status=Order.Status.COMPLETED)
        job = self._job(o2, driver, status=DeliveryJob.Status.DELIVERED,
                        cash_collected=Decimal("200.00"), returned_at=None)
        capture_delivery_commission(job)
        handin, _dup = initiate_handin(
            driver.id, Decimal("50.00"), tenant_id=self.tenant_row.id,
            idempotency_key="daily-z-1")
        confirm_handin(handin.id, actor_user_id=self.owner.id,
                       actor_role="owner")
        # One unresolved returned job.
        o3 = self._order()
        self._job(o3, driver)

        resp = self._call(OwnerZReportView, "get", "/api/owner/z-report/",
                          None, self.owner)
        self.assertEqual(resp.status_code, 200, resp.data)
        data = resp.data
        self.assertEqual(data["collected"]["card"], "80.00")
        self.assertEqual(data["driver_cash"]["held_total"], "150.00")
        self.assertEqual(
            data["driver_cash"]["held_by_driver"][0]["driver_name"],
            "Driver")
        self.assertEqual(data["driver_cash"]["handins_today_total"],
                         "50.00")
        self.assertEqual(data["driver_cash"]["handins_today_count"], 1)
        self.assertEqual(data["commission"]["owed_total"], "6.00")
        self.assertEqual(data["unresolved"]["returned"], 1)

    # -- integration 13 Dec: owner reject + admin confirm_return --
    def test_owner_handin_reject_tenant_scoped(self):
        from accounts.cash_service import initiate_handin
        from accounts.models import DeliveryJob, DriverCashHandIn
        from menu.views import OwnerDriverCashHandInView

        driver = self._driver()
        order = self._order()
        self._job(order, driver, status=DeliveryJob.Status.DELIVERED,
                  cash_collected=Decimal("200.00"), returned_at=None)
        handin, _dup = initiate_handin(
            driver.id, Decimal("120.00"), tenant_id=self.tenant_row.id,
            idempotency_key="daily-reject-1")
        # Missing id -> 400.
        resp = self._call(
            OwnerDriverCashHandInView, "post",
            "/api/owner/driver-cash-handin/reject/", {}, self.owner)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data["code"], "missing_handin_id")
        # Other tenant's hand-in is invisible (404), stays pending.
        other = DriverCashHandIn.objects.create(
            driver=driver, tenant_id=999999, amount=Decimal("50.00"),
            code="999999", idempotency_key="daily-reject-2")
        resp = self._call(
            OwnerDriverCashHandInView, "post",
            "/api/owner/driver-cash-handin/reject/",
            {"handin_id": other.id}, self.owner)
        self.assertEqual(resp.status_code, 404, resp.data)
        other.refresh_from_db()
        self.assertEqual(other.status, DriverCashHandIn.Status.PENDING)
        # Own reject works, code never echoed, replay -> 409 not_pending.
        resp = self._call(
            OwnerDriverCashHandInView, "post",
            "/api/owner/driver-cash-handin/reject/",
            {"handin_id": handin.id}, self.owner)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["handin"]["status"], "rejected")
        self.assertNotIn("code", resp.data["handin"])
        resp = self._call(
            OwnerDriverCashHandInView, "post",
            "/api/owner/driver-cash-handin/reject/",
            {"handin_id": handin.id}, self.owner)
        self.assertEqual(resp.status_code, 409, resp.data)
        self.assertEqual(resp.data["code"], "not_pending")
        # Kitchen-only staff cannot reject (no manage_orders).
        resp = self._call(
            OwnerDriverCashHandInView, "post",
            "/api/owner/driver-cash-handin/reject/",
            {"handin_id": other.id}, self.kitchen)
        self.assertEqual(resp.status_code, 403, resp.data)

    def test_admin_confirm_return_refund_and_errors(self):
        import uuid as _uuid

        from accounts.models import User
        from accounts.views import AdminDeliveryJobActionView
        from menu.models import Order

        admin = User.objects.create_user(
            username=f"daily-admin-{_uuid.uuid4().hex[:8]}",
            password="x", is_superuser=True, is_staff=True)
        customer = self._customer("0.00")
        driver = self._driver()
        order = self._order(customer=customer)
        job = self._job(order, driver)
        # Bad outcome surfaces the owner-view code.
        resp = self._call(
            AdminDeliveryJobActionView, "post",
            f"/api/admin/delivery-jobs/{job.id}/action/",
            {"action": "confirm_return", "outcome": "bogus"}, admin,
            job_id=job.id)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data["code"], "bad_outcome")
        # Refund closure: order cancelled, wallet refunded, return pay.
        resp = self._call(
            AdminDeliveryJobActionView, "post",
            f"/api/admin/delivery-jobs/{job.id}/action/",
            {"action": "confirm_return", "outcome": "refund_cancel"},
            admin, job_id=job.id)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["resolution"], "returned_refunded")
        self.assertIn("job", resp.data)
        with schema_context(SCHEMA):
            self.assertEqual(Order.objects.get(pk=order.pk).status,
                             Order.Status.CANCELLED)
        customer.refresh_from_db()
        driver.refresh_from_db()
        self.assertEqual(customer.wallet_balance, Decimal("120.00"))
        self.assertEqual(driver.wallet_balance, Decimal("7.00"))
        # Unknown job -> 404; non-returned job -> 409 not_returned.
        resp = self._call(
            AdminDeliveryJobActionView, "post",
            "/api/admin/delivery-jobs/999999/action/",
            {"action": "confirm_return"}, admin, job_id=999999)
        self.assertEqual(resp.status_code, 404, resp.data)
        o2 = self._order()
        from accounts.models import DeliveryJob
        j2 = self._job(o2, driver, status=DeliveryJob.Status.SEARCHING,
                       returned_at=None)
        resp = self._call(
            AdminDeliveryJobActionView, "post",
            f"/api/admin/delivery-jobs/{j2.id}/action/",
            {"action": "confirm_return"}, admin, job_id=j2.id)
        self.assertEqual(resp.status_code, 409, resp.data)
        self.assertEqual(resp.data["code"], "not_returned")
