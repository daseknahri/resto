"""21 Dec 2026 P0 harden batch regressions.

Production defaults: WALLET_REAL_MONEY_ENABLED=False,
DRIVER_PAPERS_REQUIRED=True. conftest opts the legacy suite in;
these tests override back to production values.
"""
import datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, TransactionTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate


# ── P0-2 unknown plan code fails closed ──────────────────────────────────────

class UnknownPlanCodeTests(SimpleTestCase):
    def test_unknown_and_missing_codes_are_menu_whatsapp(self):
        from tenancy.tiering import product_code_for_plan
        for bad in ("xyz", "", None, "enterprise", "PRO-PLUS"):
            self.assertEqual(product_code_for_plan(bad), "menu_whatsapp", bad)

    def test_known_codes_unchanged(self):
        from tenancy.tiering import product_code_for_plan
        self.assertEqual(product_code_for_plan("starter"), "menu_whatsapp")
        self.assertEqual(product_code_for_plan("growth"), "online_ordering")
        self.assertEqual(product_code_for_plan("pro"), "full_pos")
        self.assertEqual(product_code_for_plan("full_pos"), "full_pos")

    def test_menu_only_mode_still_wins(self):
        from tenancy.tiering import product_code_for_plan
        self.assertEqual(
            product_code_for_plan("pro", menu_only_mode=True), "menu_whatsapp")

    def test_plan_code_choices_constrained(self):
        from tenancy.models import Plan
        codes = {c for c, _ in Plan.CODE_CHOICES}
        self.assertTrue(
            {"starter", "growth", "pro", "basic", "menu_whatsapp",
             "online_ordering", "full_pos"} <= codes)


# ── P0-3 legacy wallet OFF default-deny ──────────────────────────────────────

class WalletOffDefaultDenyDbTests(TransactionTestCase):
    def setUp(self):
        from accounts.models import Customer
        self.customer = Customer.objects.create(
            name="Client", phone="+212600000098", phone_verified=True,
            wallet_balance=Decimal("100.00"))
        self.other = Customer.objects.create(
            name="Other", phone="+212600000097", phone_verified=True,
            wallet_balance=Decimal("0.00"))

    @override_settings(WALLET_REAL_MONEY_ENABLED=False)
    def test_every_credit_type_blocked_except_refund(self):
        from accounts.models import WalletTransaction
        from accounts.wallet_service import WalletRealMoneyDisabled, credit_wallet
        for tx_type in WalletTransaction.Type.values:
            if tx_type == WalletTransaction.Type.REFUND:
                continue
            with self.assertRaises(WalletRealMoneyDisabled, msg=tx_type):
                credit_wallet(self.customer.id, "5.00", tx_type=tx_type,
                              idempotency_key=f"off-credit-{tx_type}")
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.wallet_balance, Decimal("100.00"))

    @override_settings(WALLET_REAL_MONEY_ENABLED=False)
    def test_refund_and_already_paid_still_credit(self):
        from accounts.models import WalletTransaction
        from accounts.wallet_service import credit_wallet
        credit_wallet(self.customer.id, "5.00",
                      tx_type=WalletTransaction.Type.REFUND,
                      idempotency_key="off-refund")
        credit_wallet(self.customer.id, "7.00", already_paid=True,
                      idempotency_key="off-paid")
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.wallet_balance, Decimal("112.00"))

    @override_settings(WALLET_REAL_MONEY_ENABLED=False)
    def test_payment_and_transfer_out_blocked_cashout_allowed(self):
        from accounts.models import WalletTransaction
        from accounts.wallet_service import WalletRealMoneyDisabled, debit_wallet
        for tx_type in (WalletTransaction.Type.PAYMENT,
                        WalletTransaction.Type.TRANSFER_OUT):
            with self.assertRaises(WalletRealMoneyDisabled, msg=tx_type):
                debit_wallet(self.customer.id, "5.00", tx_type=tx_type,
                             idempotency_key=f"off-debit-{tx_type}")
        debit_wallet(self.customer.id, "5.00",
                     tx_type=WalletTransaction.Type.CASHOUT,
                     idempotency_key="off-cashout")
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.wallet_balance, Decimal("95.00"))

    @override_settings(WALLET_REAL_MONEY_ENABLED=False)
    def test_transfers_payout_and_float_blocked(self):
        from accounts.wallet_service import (
            WalletRealMoneyDisabled, credit_tenant_float, payout_to_customer,
            transfer_between_customers, transfer_to_customer)
        with self.assertRaises(WalletRealMoneyDisabled):
            transfer_between_customers(
                self.customer.id, self.other.id, "5.00",
                idempotency_key="off-p2p")
        with self.assertRaises(WalletRealMoneyDisabled):
            transfer_to_customer(1, self.customer.id, "5.00",
                                 idempotency_key="off-float-spend")
        with self.assertRaises(WalletRealMoneyDisabled):
            payout_to_customer(1, self.customer.id, "5.00",
                               idempotency_key="off-payout",
                               reference="test")
        with self.assertRaises(WalletRealMoneyDisabled):
            credit_tenant_float(1, "5.00", idempotency_key="off-float-fund")
        self.customer.refresh_from_db()
        self.other.refresh_from_db()
        self.assertEqual(self.customer.wallet_balance, Decimal("100.00"))
        self.assertEqual(self.other.wallet_balance, Decimal("0.00"))


class WalletOffEndpointRefusalTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _admin(self):
        u = MagicMock()
        u.is_authenticated = True
        u.is_superuser = True
        u.is_staff = True
        u.is_platform_admin = True
        return u

    @override_settings(WALLET_REAL_MONEY_ENABLED=False)
    def test_admin_bonus_refused_403(self):
        from accounts.views import AdminWalletBonusView
        req = self.factory.post(
            "/api/admin/wallet/bonus/",
            {"amount": "10.00", "customer_ids": [1]}, format="json")
        req.user = self._admin()
        resp = AdminWalletBonusView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "wallet_real_money_disabled")

    @override_settings(WALLET_REAL_MONEY_ENABLED=False)
    def test_admin_voucher_mint_refused_403(self):
        from accounts.views import AdminWalletVoucherView
        req = self.factory.post(
            "/api/admin/wallet/vouchers/", {"amount": "10.00"}, format="json")
        req.user = self._admin()
        resp = AdminWalletVoucherView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "wallet_real_money_disabled")

    @override_settings(WALLET_REAL_MONEY_ENABLED=False)
    def test_voucher_redeem_refused_403_voucher_untouched(self):
        from accounts.models import Customer
        from accounts.views import CustomerWalletRedeemVoucherView
        customer = Customer(id=1, phone_verified=True)
        req = self.factory.post(
            "/api/customer/wallet/redeem-voucher/", {"code": "GIFT1234AB"},
            format="json")
        req.session = {"customer_id": 1}
        force_authenticate(req, user=customer)
        with patch("accounts.models.WalletVoucher.objects") as mock_v:
            resp = CustomerWalletRedeemVoucherView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "wallet_real_money_disabled")
        mock_v.select_for_update.assert_not_called()

    @override_settings(WALLET_REAL_MONEY_ENABLED=False)
    def test_loyalty_redeem_refused_403(self):
        from accounts.models import Customer
        from menu.views import CustomerLoyaltyRedeemView
        customer = Customer(id=1, phone_verified=True, loyalty_points=500)
        req = self.factory.post(
            "/api/customer/loyalty/redeem/", {"points": 100}, format="json")
        req.session = {"customer_id": 1}
        req.tenant = SimpleNamespace(id=1)
        force_authenticate(req, user=customer)
        cfg = MagicMock(enabled=True, redeem_threshold=100, points_value=Decimal('0.01'))
        with patch("menu.views.LoyaltyConfig") as mock_cfg, \
                patch("accounts.models.WalletTransaction") as mock_wt:
            mock_cfg.objects.filter.return_value.first.return_value = cfg
            mock_wt.objects.filter.return_value.first.return_value = None
            resp = CustomerLoyaltyRedeemView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "wallet_real_money_disabled")


# ── P0-8 P2 table_slug gate ──────────────────────────────────────────────────

class TableSlugTierGateTests(SimpleTestCase):
    def _post(self, product_code, payload):
        from menu.views import PlaceOrderView
        factory = APIRequestFactory()
        req = factory.post("/api/place-order/", payload, format="json")
        req.session = {}
        req.tenant = SimpleNamespace(
            id=1, plan=SimpleNamespace(can_whatsapp_order=True,
                                       can_checkout=True))
        profile = MagicMock()
        profile.is_menu_temporarily_disabled = False
        profile.is_menu_published = True
        with patch("menu.views.Profile") as mock_profile, \
                patch("menu.views._is_restaurant_currently_open",
                      return_value=True), \
                patch("menu.views._orders_paused_now", return_value=False), \
                patch("tenancy.menu_only.tenant_product_code",
                      return_value=product_code):
            mock_profile.objects.filter.return_value.first.return_value = profile
            return PlaceOrderView.as_view()(req)

    def test_p2_table_slug_refused_403(self):
        resp = self._post("online_ordering", {
            "items": [{"slug": "burger", "qty": 1}],
            "fulfillment_type": "pickup", "table_slug": "t1",
        })
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "product_tier_blocked")
        self.assertEqual(resp.data["product_code"], "online_ordering")

    def test_p3_table_slug_not_tier_blocked(self):
        # full_pos passes the tier gate (fails later on mocked dish
        # resolution / DB-forbidden in SimpleTestCase, never tier_blocked).
        try:
            resp = self._post("full_pos", {
                "items": [{"slug": "burger", "qty": 1}],
                "fulfillment_type": "pickup", "table_slug": "t1",
            })
        except Exception as exc:  # DB access past the gate proves it passed
            self.assertIn("Database", type(exc).__name__)
            return
        self.assertNotEqual(
            resp.data.get("code") if isinstance(resp.data, dict) else None,
            "product_tier_blocked")

    def test_p1_table_slug_refused_403(self):
        resp = self._post("menu_whatsapp", {
            "items": [{"slug": "burger", "qty": 1}],
            "fulfillment_type": "pickup", "table_slug": "t1",
        })
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "product_tier_blocked")


# ── P0-6/P0-7 driver work gate ───────────────────────────────────────────────

def _driver(**kw):
    base = dict(
        id=1, name="Rider", phone="+212600000009", phone_verified=True,
        is_driver=True, driver_approved=True,
        driver_verification_status="approved", is_driver_online=True,
        is_suspended=False, driver_vehicle_type="motorbike",
        driver_vehicle="Moto", driver_plate="123-A-45",
        driver_id_doc_url="x", driver_licence_url="x",
        driver_insurance_url="x", driver_registration_url="x",
        driver_licence_expiry=datetime.date(2099, 1, 1),
        driver_insurance_expiry=datetime.date(2099, 1, 1),
    )
    base.update(kw)
    from accounts.models import Customer
    c = Customer(**base)
    c.save = MagicMock()
    return c


class DriverCanWorkTests(SimpleTestCase):
    def _can(self, customer, **kw):
        from accounts.driver_gates import driver_can_work
        return driver_can_work(customer, **kw)

    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_complete_approved_driver_can_work(self):
        self.assertTrue(self._can(_driver(), require_online=True)[0])

    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_pending_blocks_even_with_approved_flag(self):
        ok, code, _ = self._can(
            _driver(driver_verification_status="pending"), require_online=True)
        self.assertFalse(ok)
        self.assertEqual(code, "pending_approval")

    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_rejected_and_suspended_block(self):
        self.assertFalse(self._can(
            _driver(driver_verification_status="rejected"))[0])
        ok, code, _ = self._can(_driver(is_suspended=True))
        self.assertFalse(ok)
        self.assertEqual(code, "driver_suspended")

    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_missing_papers_block(self):
        ok, code, extra = self._can(_driver(driver_registration_url=""))
        self.assertFalse(ok)
        self.assertEqual(code, "papers_incomplete")
        self.assertEqual(extra["missing"], ["registration"])

    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_expired_papers_block(self):
        ok, code, extra = self._can(_driver(
            driver_insurance_expiry=datetime.date(2020, 1, 1)))
        self.assertFalse(ok)
        self.assertEqual(code, "papers_expired")
        self.assertEqual(extra["expired"], ["insurance"])

    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_offline_blocks_when_required(self):
        ok, code, _ = self._can(_driver(is_driver_online=False),
                                require_online=True)
        self.assertFalse(ok)
        self.assertEqual(code, "driver_offline")
        self.assertTrue(self._can(_driver(is_driver_online=False))[0])


class DriverStatusPatchGateTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        from accounts.views import DriverStatusView
        self.view = DriverStatusView.as_view()

    def _patch(self, data, customer):
        req = self.factory.patch("/api/driver/status/", data, format="json")
        req.session = {}
        force_authenticate(req, user=customer)
        return self.view(req)

    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_pending_driver_cannot_go_online(self):
        customer = _driver(driver_verification_status="pending",
                           is_driver_online=False)
        resp = self._patch({"online": True}, customer)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "pending_approval")
        self.assertFalse(customer.is_driver_online)

    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_omitted_online_keeps_current_state(self):
        customer = _driver(is_driver_online=True)
        resp = self._patch({"driver_zone_name": "Centre"}, customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["is_driver_online"])

    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_vehicle_type_change_re_vets(self):
        customer = _driver(driver_car_approved=True)
        resp = self._patch({"driver_vehicle_type": "car"}, customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(customer.driver_verification_status, "pending")
        self.assertFalse(customer.is_driver_online)
        self.assertFalse(customer.driver_car_approved)
        self.assertEqual(resp.data["driver_status"], "pending")

    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_same_vehicle_type_no_re_vet(self):
        customer = _driver()
        resp = self._patch({"driver_vehicle_type": "motorbike"}, customer)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(customer.driver_verification_status, "approved")
        self.assertTrue(customer.is_driver_online)


class DriverAcceptGateTests(SimpleTestCase):
    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_pending_driver_cannot_accept_pool_job(self):
        from accounts.views import DriverJobAcceptView
        customer = _driver(driver_verification_status="pending")
        req = APIRequestFactory().post(
            "/api/driver/jobs/5/accept/", {}, format="json")
        req.session = {}
        force_authenticate(req, user=customer)
        resp = DriverJobAcceptView.as_view()(req, job_id=5)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "pending_approval")

    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_expired_papers_cannot_accept(self):
        from accounts.views import DriverJobAcceptView
        customer = _driver(driver_licence_expiry=datetime.date(2020, 1, 1))
        req = APIRequestFactory().post(
            "/api/driver/jobs/5/accept/", {}, format="json")
        req.session = {}
        force_authenticate(req, user=customer)
        resp = DriverJobAcceptView.as_view()(req, job_id=5)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "papers_expired")


class RideGateTests(SimpleTestCase):
    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_pending_driver_blocked_from_ride_lane(self):
        from accounts.ride_views import _get_driver
        customer = _driver(driver_verification_status="pending")
        with patch("accounts.ride_views.Customer") as mock_c:
            mock_c.objects.get.return_value = customer
            drv, err = _get_driver(SimpleNamespace(session={"customer_id": customer.id}))
        self.assertIsNone(drv)
        self.assertEqual(err.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(err.data["code"], "pending_approval")


class AdminApproveGateTests(SimpleTestCase):
    databases = {"default"}  # next2-C row-lock atomic
    def setUp(self):
        self.factory = APIRequestFactory()
        from accounts.views import AdminDriverApprovalView
        self.view = AdminDriverApprovalView.as_view()

    def _approve(self, driver, data=None):
        from accounts.models import User
        admin = MagicMock(spec=User)
        admin.is_platform_admin = True
        admin.is_authenticated = True
        req = self.factory.post(
            f"/api/admin/drivers/{driver.id}/approve/", data or {},
            format="json")
        force_authenticate(req, user=admin)
        with patch("accounts.models.Customer.objects") as mock_objs:
            mock_objs.get.return_value = driver
            return self.view(req, driver_id=driver.id)

    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_approve_requires_plate_vehicle_verified_phone(self):
        driver = _driver(driver_approved=False,
                         driver_verification_status="pending",
                         driver_plate="", phone_verified=False)
        resp = self._approve(driver)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "driver_identity_incomplete")
        self.assertIn("plate", resp.data["missing"])
        self.assertIn("phone_verified", resp.data["missing"])

    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_approve_requires_future_expiries(self):
        driver = _driver(driver_approved=False,
                         driver_verification_status="pending",
                         driver_licence_expiry=None,
                         driver_insurance_expiry=None)
        resp = self._approve(driver)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "papers_expired")

    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_approve_with_supplied_expiries_succeeds(self):
        driver = _driver(driver_approved=False,
                         driver_verification_status="pending",
                         driver_licence_expiry=None,
                         driver_insurance_expiry=None)
        resp = self._approve(driver, {
            # Next7-C far-future cap (15y): supplied expiries must be
            # plausible paper dates, not year-2099 placeholders.
            "licence_expiry": "2035-01-01",
            "insurance_expiry": "2035-01-01",
        })
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(driver.driver_approved)
        self.assertEqual(driver.driver_licence_expiry,
                         datetime.date(2035, 1, 1))


# ── P0-1 heal open-ended subscriptions ───────────────────────────────────────

class HealOpenEndedSubscriptionsDbTests(TransactionTestCase):
    def _tenant_with_sub(self, slug, *, with_lead, **sub_kw):
        from sales.models import Lead, Subscription
        from tenancy.models import Plan, Tenant
        plan, _ = Plan.objects.get_or_create(
            code="starter", defaults={"name": "Starter"})
        tenant = Tenant(name=slug, slug=slug, schema_name=slug, plan=plan)
        tenant.auto_create_schema = False
        tenant.save()
        sub = Subscription.objects.create(tenant=tenant, plan=plan, **sub_kw)
        if with_lead:
            Lead.objects.create(name=slug, tenant=tenant, plan=plan)
        return tenant, sub

    def test_report_and_heal_signature(self):
        from sales.management.commands.heal_open_ended_subscriptions import (
            open_ended_provisioned_tenants)
        bad, bad_sub = self._tenant_with_sub("heal-bad", with_lead=True)
        legacy, legacy_sub = self._tenant_with_sub("heal-legacy",
                                                   with_lead=False)
        found = {t.slug for t, _sub, _lead in open_ended_provisioned_tenants()}
        self.assertIn("heal-bad", found)
        self.assertNotIn("heal-legacy", found)

        from django.core.management import call_command
        from io import StringIO
        out = StringIO()
        call_command("heal_open_ended_subscriptions", stdout=out)
        self.assertIn("heal-bad", out.getvalue())
        bad_sub.refresh_from_db()
        self.assertIsNone(bad_sub.trial_ends_at)  # dry-run changes nothing

        call_command("heal_open_ended_subscriptions", "--apply",
                     stdout=StringIO())
        bad_sub.refresh_from_db()
        self.assertEqual(bad_sub.status, "trialing")
        self.assertIsNotNone(bad_sub.trial_ends_at)
        self.assertIsNotNone(bad_sub.end_date)
        legacy_sub.refresh_from_db()
        self.assertIsNone(legacy_sub.trial_ends_at)  # legacy untouched
