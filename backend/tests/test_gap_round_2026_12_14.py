"""Gap round 14 Dec 2026 regressions.

1. Manual driver assign refuses pending/scheduled orders
   (dispatch-after-confirm binds manual assign too).
2. OptionGroup public GET filters unpublished dishes (draft leak).
3. Hand-in TTL enforced at confirm + stale pending stops reserving.
4. Wallet charge validator refuses awaiting-call guest COD orders.
"""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone

from tests._dbprobe import db_available

TENANT = 4344
_seq = [0]


def _phone():
    _seq[0] += 1
    return f"+21262{_seq[0]:07d}"


def _mk_customer(**kw):
    from accounts.models import Customer

    defaults = dict(phone=_phone(), name="C", phone_verified=True,
                    wallet_balance=Decimal("0.00"))
    defaults.update(kw)
    return Customer.objects.create(**defaults)


def _mk_driver(**kw):
    defaults = dict(is_driver=True, driver_approved=True, is_driver_online=True,
                    driver_lat=33.59, driver_lng=-7.61,
                    driver_position_updated_at=timezone.now())
    defaults.update(kw)
    return _mk_customer(**defaults)


class _DBBase(TransactionTestCase):
    serialized_rollback = False

    def setUp(self):
        if not db_available():
            self.skipTest("Postgres unavailable")
        from accounts.models import (
            Customer, DeliveryJob, DriverCashHandIn, PlatformBalance,
            PlatformBalanceTransaction, PlatformConfig,
            TenantCustomerLink, WalletTransaction,
        )
        from django.db import connection

        with connection.cursor() as cur:
            cur.execute("SET search_path TO public")
        for model in (DriverCashHandIn, DeliveryJob, WalletTransaction,
                      PlatformBalanceTransaction, TenantCustomerLink,
                      PlatformBalance, PlatformConfig, Customer):
            model.objects.all()._raw_delete(using="default")


class ManualAssignUnconfirmedTests(_DBBase):
    def _job(self):
        from accounts.models import DeliveryJob

        _seq[0] += 1
        return DeliveryJob.objects.create(
            tenant_id=TENANT, order_number=f"ORD-GAP-{_seq[0]}",
            status=DeliveryJob.Status.SEARCHING,
            delivery_fee=Decimal("20.00"), driver_payout=Decimal("14.00"),
            pickup_lat=33.59, pickup_lng=-7.61,
            delivery_lat=33.60, delivery_lng=-7.60,
        )

    def test_pending_and_scheduled_refused_confirmed_allowed(self):
        from accounts.delivery_service import (
            DeliveryActionError, manual_assign_delivery_job,
        )

        driver = _mk_driver()
        for order_status in ("pending", "scheduled"):
            job = self._job()
            with patch("accounts.dispatch._order_status",
                       return_value=order_status):
                with self.assertRaises(DeliveryActionError) as ctx:
                    manual_assign_delivery_job(job.id, driver.id,
                                               actor_role="owner")
            self.assertEqual(ctx.exception.code, "order_not_confirmed")
            job.refresh_from_db()
            self.assertIsNone(job.driver_id)
            self.assertEqual(job.status, "searching")

        job = self._job()
        with patch("accounts.dispatch._order_status",
                   return_value="confirmed"):
            assigned, _prev = manual_assign_delivery_job(
                job.id, driver.id, actor_role="owner")
        self.assertEqual(assigned.status, "assigned")
        self.assertEqual(assigned.driver_id, driver.id)


class HandInTtlTests(_DBBase):
    def test_expired_code_refused_and_reservation_released(self):
        from accounts.cash_service import (
            CashHandInError, confirm_handin, driver_cash_summary,
            initiate_handin,
        )
        from accounts.models import DeliveryJob, DriverCashHandIn

        driver = _mk_driver()
        DeliveryJob.objects.create(
            tenant_id=TENANT, order_number="ORD-GAP-HANDIN", driver=driver,
            status=DeliveryJob.Status.DELIVERED,
            delivery_fee=Decimal("20.00"), driver_payout=Decimal("14.00"),
            cash_collected=Decimal("300.00"), delivered_at=timezone.now(),
        )
        handin, _dup = initiate_handin(driver.id, "300",
                                       idempotency_key="gap-ttl-1")
        # Age it past the 2h TTL without the sweep running.
        DriverCashHandIn.objects.filter(pk=handin.id).update(
            created_at=timezone.now() - timedelta(hours=3))

        # Stale pending no longer reserves.
        summary = driver_cash_summary(driver.id)
        self.assertEqual(summary["pending_handin_total"], Decimal("0.00"))
        self.assertEqual(summary["cash_held"], Decimal("300.00"))

        with self.assertRaises(CashHandInError) as ctx:
            confirm_handin(handin.id, actor_user_id=7, actor_role="admin")
        self.assertEqual(ctx.exception.code, "handin_expired")
        handin.refresh_from_db()
        self.assertEqual(handin.status, "expired")
        self.assertEqual(driver_cash_summary(driver.id)["cash_held"],
                         Decimal("300.00"))

        # Driver can re-initiate immediately.
        fresh, dup = initiate_handin(driver.id, "300",
                                     idempotency_key="gap-ttl-2")
        self.assertFalse(dup)
        confirmed = confirm_handin(fresh.id, actor_user_id=7,
                                   actor_role="admin")
        self.assertEqual(confirmed.status, "confirmed")


class OptionGroupPublishFilterTests(SimpleTestCase):
    def _queryset_kwargs(self, *, authenticated):
        from menu.views import OptionGroupViewSet

        view = OptionGroupViewSet()
        view.request = SimpleNamespace(
            method="GET", query_params={},
            user=SimpleNamespace(is_authenticated=authenticated),
            tenant=None,
        )
        qs = MagicMock()
        qs.filter.return_value = qs
        qs.order_by.return_value = qs
        with patch("menu.views.OptionGroup") as mock_group:
            mock_group.objects.select_related.return_value \
                .prefetch_related.return_value.all.return_value = qs
            view.get_queryset()
        return [c.kwargs for c in qs.filter.call_args_list]

    def test_guest_get_filters_unpublished_dishes(self):
        calls = self._queryset_kwargs(authenticated=False)
        self.assertTrue(
            any(c.get("dish__is_published") is True for c in calls),
            f"guest option-groups must filter drafts, got {calls}",
        )


class WalletChargeAwaitingTests(SimpleTestCase):
    def test_awaiting_call_order_refused(self):
        from menu.models import Order
        from menu.views import _validate_wallet_charge_order

        order = SimpleNamespace(
            id=1, total=Decimal("100.00"),
            wallet_amount_paid=Decimal("0.00"),
            payment_status=Order.PaymentStatus.UNPAID,
            status=Order.Status.PENDING,
            confirmation_state=Order.ConfirmationState.AWAITING_CALL,
        )
        resp = _validate_wallet_charge_order(
            "ORD-GAP-1", Decimal("50.00"), order=order)
        self.assertIsNotNone(resp)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "awaiting_confirmation_call")
