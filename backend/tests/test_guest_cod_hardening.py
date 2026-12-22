"""Guest COD + P1-6 hardening tests (12 Dec 2026).

Guest COD: phone normalisation, guard decisions (cap / blocklist /
rate / duplicate) with mocked querysets, and the prepay gate.
P1-6: owner-confirmed hand-in does NOT top up the partner wallet by
default; admin-confirmed does; the setting flips the owner path.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone

from tests._dbprobe import db_available
from tests._isolation import reset_public_schema_state


def _profile(**kw):
    defaults = dict(
        guest_cod_enabled=True,
        guest_cod_max_total=Decimal("300.00"),
        guest_cod_max_orders_per_phone_per_day=3,
        guest_cod_max_orders_per_ip_per_hour=5,
        guest_cod_duplicate_window_minutes=10,
        guest_cod_no_show_block_threshold=3,
    )
    defaults.update(kw)
    return SimpleNamespace(**defaults)


class GuestPhoneTests(SimpleTestCase):
    def test_phone_digits_last_nine(self):
        from menu.guest_cod import phone_digits, valid_guest_phone

        self.assertEqual(phone_digits("+212 612-345-678"), "612345678")
        self.assertEqual(phone_digits("0612345678"), "612345678")
        self.assertTrue(valid_guest_phone("+212612345678"))
        self.assertFalse(valid_guest_phone("12345"))


class GuestGuardTests(SimpleTestCase):
    def _check(self, profile=None, total="100.00", flag=None,
               phone_count=0, ip_count=0, recent=None):
        from menu.guest_cod import check_guest_cod

        order_qs = MagicMock()
        # filter() chains: phone count, ip count, duplicate recent list.
        counts = [phone_count, ip_count]

        def _filter(*args, **kw):
            # next2-B: quota counts pass a negated-Q positional arg
            # (restaurant-cancelled exclusion) in the same filter().
            qs = MagicMock()
            qs.count.return_value = counts.pop(0) if counts else 0
            qs.exclude.return_value.prefetch_related.return_value \
                .order_by.return_value.__getitem__.return_value = recent or []
            return qs

        order_qs.filter.side_effect = _filter
        flag_qs = MagicMock()
        # next5-B: blocklist reads every matching flag (contact +
        # account phone) as a list, not .first().
        flag_qs.filter.return_value = [flag] if flag is not None else []
        with patch("menu.models.Order") as order_model, \
                patch("menu.models.GuestCodPhoneFlag") as flag_model:
            order_model.objects = order_qs
            order_model.Status.CANCELLED = "cancelled"
            flag_model.objects = flag_qs
            return check_guest_cod(
                profile or _profile(),
                phone="+212612345678", ip="203.0.113.7",
                total=Decimal(total),
                items=[{"slug": "tagine", "qty": 1, "option_ids": []}],
            )

    def test_allowed(self):
        self.assertIsNone(self._check())

    def test_cap_exceeded(self):
        err = self._check(total="350.00")
        self.assertEqual(err["code"], "guest_cod_cap_exceeded")

    def test_cap_zero_disables(self):
        self.assertIsNone(self._check(
            profile=_profile(guest_cod_max_total=Decimal("0")), total="9999"))

    def test_blocked_phone(self):
        flag = SimpleNamespace(blocked=True, no_show_count=3)
        err = self._check(flag=flag)
        self.assertEqual(err["code"], "guest_cod_blocked")

    def test_no_show_threshold_blocks(self):
        flag = SimpleNamespace(blocked=False, no_show_count=3)
        err = self._check(flag=flag)
        self.assertEqual(err["code"], "guest_cod_blocked")

    def test_phone_rate_limited(self):
        err = self._check(phone_count=3)
        self.assertEqual(err["code"], "guest_cod_phone_rate_limited")

    def test_ip_rate_limited(self):
        err = self._check(ip_count=5)
        self.assertEqual(err["code"], "guest_cod_ip_rate_limited")

    def test_duplicate_detected(self):
        prev = SimpleNamespace(
            order_number="ORD-TEST1", total=Decimal("100.00"),
            items=MagicMock(all=MagicMock(return_value=[
                SimpleNamespace(dish_slug="tagine", qty=1, options=[]),
            ])),
        )
        err = self._check(recent=[prev])
        self.assertEqual(err["code"], "guest_cod_duplicate")
        self.assertEqual(err["order_number"], "ORD-TEST1")


class GuestCodLockTests(SimpleTestCase):
    """Race fix: advisory locks keyed by schema+phone/IP, sorted order."""

    def _lock(self, vendor="postgresql", phone="+212612345678", ip="203.0.113.7"):
        from menu.guest_cod import lock_guest_cod

        conn = MagicMock()
        conn.vendor = vendor
        conn.in_atomic_block = True
        conn.schema_name = "test_tenant"
        cur = conn.cursor.return_value.__enter__.return_value
        with patch("django.db.connection", conn):
            lock_guest_cod(phone=phone, ip=ip)
        return cur

    def test_locks_phone_and_ip_sorted(self):
        cur = self._lock()
        keys = [c.args[1][0] for c in cur.execute.call_args_list]
        self.assertEqual(keys, sorted(keys))
        self.assertIn("guest_cod:phone:test_tenant:612345678", keys)
        self.assertIn("guest_cod:ip:test_tenant:203.0.113.7", keys)
        for c in cur.execute.call_args_list:
            self.assertIn("pg_advisory_xact_lock", c.args[0])

    def test_noop_off_postgres(self):
        cur = self._lock(vendor="sqlite")
        cur.execute.assert_not_called()

    def test_noop_outside_atomic(self):
        from menu.guest_cod import lock_guest_cod

        conn = MagicMock()
        conn.vendor = "postgresql"
        conn.in_atomic_block = False
        conn.schema_name = "test_tenant"
        with patch("django.db.connection", conn):
            lock_guest_cod(phone="+212612345678", ip="203.0.113.7")
        conn.cursor.assert_not_called()

    def test_no_keys_no_lock(self):
        cur = self._lock(phone="", ip=None)
        cur.execute.assert_not_called()


class GuestPrepayGateTests(SimpleTestCase):
    def test_guest_cod_passes_without_wallet(self):
        from menu.order_service import resolve_prepay_and_wallet

        requires, cod, use_wallet, deduction, err = resolve_prepay_and_wallet(
            user=None, linked_customer=None, profile=_profile(),
            fulfillment_type="delivery", total=Decimal("100"),
            is_scheduled=False, payment_method="cash",
            use_wallet_flag=False, guest_cod=True,
        )
        self.assertTrue(requires)
        self.assertTrue(cod)
        self.assertFalse(use_wallet)
        self.assertIsNone(err)

    def test_guest_without_cod_still_blocked(self):
        from menu.order_service import resolve_prepay_and_wallet

        *_, err = resolve_prepay_and_wallet(
            user=None, linked_customer=None, profile=_profile(),
            fulfillment_type="delivery", total=Decimal("100"),
            is_scheduled=False, payment_method="wallet",
            use_wallet_flag=False, guest_cod=False,
        )
        self.assertEqual(err[0]["code"], "auth_required")


class AwaitingCallGuardTests(SimpleTestCase):
    """Round 3: kitchen-ready / payment / mark-paid share the confirm guard."""

    def test_awaiting_call_blocks_with_409(self):
        from menu.views import _awaiting_call_response

        resp = _awaiting_call_response(
            SimpleNamespace(confirmation_state="awaiting_call"))
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data["code"], "awaiting_confirmation_call")

    def test_decided_or_plain_orders_pass(self):
        from menu.views import _awaiting_call_response

        for state in ("none", "confirmed", "rejected"):
            self.assertIsNone(_awaiting_call_response(
                SimpleNamespace(confirmation_state=state)))
        self.assertIsNone(_awaiting_call_response(SimpleNamespace()))


class OwnerConfirmTopupTests(TransactionTestCase):
    """P1-6: owner keeps cash -> no top-up; admin -> top-up; flag flips."""

    serialized_rollback = False
    TENANT = 5151

    def setUp(self):
        if not db_available():
            self.skipTest("Postgres unavailable")
        # Chunk-pollution guard: clear ALL leftover public-schema
        # state (FK-safe raw deletes + search_path pin), not a
        # hand-listed subset — see tests/_isolation.py.
        reset_public_schema_state()

    def _setup_handin(self, suffix, amount="200.00"):
        from accounts.cash_service import initiate_handin
        from accounts.models import Customer, DeliveryJob, TenantCustomerLink

        driver = Customer.objects.create(
            phone=f"+212600001{suffix}1", name="Driver",
            phone_verified=True, is_driver=True, driver_approved=True,
            is_driver_online=True,
        )
        partner = Customer.objects.create(
            phone=f"+212600001{suffix}2", name="Partner",
            phone_verified=True, wallet_balance=Decimal("50.00"),
        )
        TenantCustomerLink.objects.create(
            tenant_id=self.TENANT, customer=partner, linked_by_user_id=1)
        DeliveryJob.objects.create(
            tenant_id=self.TENANT, order_number=f"ORD-P16-{suffix}",
            driver=driver, status=DeliveryJob.Status.DELIVERED,
            delivery_fee=Decimal("20.00"), driver_payout=Decimal("14.00"),
            platform_commission=Decimal("6.00"),
            cash_collected=Decimal(amount), delivered_at=timezone.now(),
        )
        handin, _ = initiate_handin(
            driver.id, amount, tenant_id=self.TENANT,
            idempotency_key=f"p16-{suffix}")
        return driver, partner, handin

    def test_owner_confirm_does_not_top_up_by_default(self):
        from accounts.cash_service import admin_cash_board, confirm_handin
        from accounts.models import WalletTransaction

        _driver, partner, handin = self._setup_handin("1")
        confirmed = confirm_handin(handin.id, actor_user_id=9, actor_role="owner")
        self.assertEqual(confirmed.status, "confirmed")
        self.assertEqual(confirmed.wallet_topup_status, "skipped_owner_kept_cash")
        self.assertEqual(confirmed.partner_customer_id, partner.id)
        partner.refresh_from_db()
        self.assertEqual(partner.wallet_balance, Decimal("50.00"))
        self.assertEqual(WalletTransaction.objects.filter(customer=partner).count(), 0)
        # Resolved by design: not on the admin attention list.
        board = admin_cash_board()
        self.assertNotIn(handin.id, [h["id"] for h in board["topup_attention"]])

    def test_admin_confirm_tops_up(self):
        from accounts.cash_service import confirm_handin

        _driver, partner, handin = self._setup_handin("2")
        confirmed = confirm_handin(handin.id, actor_user_id=9, actor_role="admin")
        self.assertEqual(confirmed.wallet_topup_status, "credited")
        partner.refresh_from_db()
        self.assertEqual(partner.wallet_balance, Decimal("250.00"))

    def test_setting_flips_owner_path(self):
        from accounts.cash_service import confirm_handin
        from accounts.models import PlatformConfig

        PlatformConfig.objects.create(owner_confirm_handin_tops_up_wallet=True)
        _driver, partner, handin = self._setup_handin("3")
        confirmed = confirm_handin(handin.id, actor_user_id=9, actor_role="owner")
        self.assertEqual(confirmed.wallet_topup_status, "credited")
        partner.refresh_from_db()
        self.assertEqual(partner.wallet_balance, Decimal("250.00"))
