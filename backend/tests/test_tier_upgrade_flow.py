from decimal import Decimal
from unittest.mock import Mock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from sales.models import TierUpgradeRequest
from sales.services import create_tier_upgrade_request, decide_tier_upgrade_request
from sales.views import TierUpgradeTargetsView


def _passthrough_cm():
    cm = Mock()
    cm.__enter__ = Mock(return_value=None)
    cm.__exit__ = Mock(return_value=False)
    return cm


class TierUpgradeServiceTests(SimpleTestCase):
    @patch("sales.billing.sync_tenant_billing")
    @patch("sales.services.transaction.atomic")
    @patch("sales.services.schema_context")
    @patch("sales.services.TierUpgradeRequest.objects")
    @patch("sales.services.Plan.objects")
    @patch("sales.services.Tenant.objects")
    def test_create_upgrade_request_success(
        self,
        tenant_objects,
        plan_objects,
        upgrade_objects,
        schema_context_mock,
        atomic_mock,
        sync_mock,
    ):
        schema_context_mock.return_value = _passthrough_cm()
        atomic_mock.return_value = _passthrough_cm()

        current_plan = Mock(code="starter")
        target_plan = Mock(code="growth", is_active=True, price_monthly=Decimal("149"))
        tenant_obj = Mock(id=12, plan=current_plan)
        requester = Mock(is_authenticated=True)

        tenant_objects.select_related.return_value.get.return_value = tenant_obj
        plan_objects.get.return_value = target_plan
        upgrade_objects.filter.return_value.exists.return_value = False

        created = Mock()
        upgrade_objects.create.return_value = created

        result = create_tier_upgrade_request(
            tenant=tenant_obj,
            requester=requester,
            target_plan_code="growth",
            payment_method="cash",
            payment_reference="ref-1",
            customer_note="Please upgrade",
        )

        self.assertIs(result, created)
        upgrade_objects.create.assert_called_once()
        create_kwargs = upgrade_objects.create.call_args.kwargs
        self.assertEqual(create_kwargs["tenant"], tenant_obj)
        self.assertEqual(create_kwargs["current_plan"], current_plan)
        self.assertEqual(create_kwargs["target_plan"], target_plan)
        self.assertEqual(create_kwargs["payment_method"], "cash")
        self.assertEqual(create_kwargs["payment_reference"], "ref-1")

    @patch("sales.billing.sync_tenant_billing")
    @patch("sales.services.transaction.atomic")
    @patch("sales.services.schema_context")
    @patch("sales.services.TierUpgradeRequest.objects")
    @patch("sales.services.Plan.objects")
    @patch("sales.services.Tenant.objects")
    def test_create_upgrade_request_rejects_if_pending_exists(
        self,
        tenant_objects,
        plan_objects,
        upgrade_objects,
        schema_context_mock,
        atomic_mock,
        sync_mock,
    ):
        schema_context_mock.return_value = _passthrough_cm()
        atomic_mock.return_value = _passthrough_cm()

        current_plan = Mock(code="starter")
        target_plan = Mock(code="growth", is_active=True, price_monthly=Decimal("149"))
        tenant_obj = Mock(id=44, plan=current_plan)

        tenant_objects.select_related.return_value.get.return_value = tenant_obj
        plan_objects.get.return_value = target_plan
        upgrade_objects.filter.return_value.exists.return_value = True

        with self.assertRaisesMessage(ValueError, "pending upgrade request already exists"):
            create_tier_upgrade_request(
                tenant=tenant_obj,
                requester=Mock(is_authenticated=True),
                target_plan_code="growth",
            )

    @patch("sales.services.transaction.atomic")
    @patch("sales.services.schema_context")
    @patch("sales.services.Subscription.objects")
    @patch("sales.services.TierUpgradeRequest.objects")
    def test_decide_upgrade_approve_requires_exact_prorated_payment(
        self,
        upgrade_objects,
        subscription_objects,
        schema_context_mock,
        atomic_mock,
    ):
        schema_context_mock.return_value = _passthrough_cm()
        atomic_mock.return_value = _passthrough_cm()

        current_plan = Mock(code="starter", name="Basic")
        target_plan = Mock(code="growth", name="Growth", is_active=True, price_monthly=Decimal("149"))
        tenant_obj = Mock(id=8, slug="demo", plan=current_plan)
        request_obj = Mock(
            id=3,
            status=TierUpgradeRequest.Status.PENDING,
            tenant=tenant_obj,
            current_plan=current_plan,
            target_plan=target_plan,
            payment_reference="",
        )
        upgrade_objects.select_for_update.return_value.select_related.return_value.get.return_value = request_obj

        actor = Mock(is_authenticated=True)
        # Proration ruling (20 Dec 2026): approval is the payment
        # record, so approving without the exact prorated amount must
        # refuse BEFORE any mutation: request stays pending,
        # tenant/subscription untouched.
        from datetime import date

        quote = {
            "amount": Decimal("25.00"), "currency": "MAD",
            "remaining_days": 15, "period_days": 30,
            "period_start": date(2026, 12, 1), "period_end": date(2026, 12, 31),
            "basis": "invoice_period", "subscription": None,
        }
        with patch("tenancy.menu_only.tenant_menu_only_mode", return_value=False), \
                patch("sales.billing.sync_tenant_billing"), \
                patch("sales.billing.upgrade_proration_quote", return_value=quote):
            with self.assertRaisesMessage(ValueError, "25.00 MAD"):
                decide_tier_upgrade_request(
                    request_id=3,
                    decision="approve",
                    actor=actor,
                    admin_note="cash confirmed",
                    payment_reference="cash-2026-03-06",
                )

        self.assertEqual(request_obj.status, TierUpgradeRequest.Status.PENDING)
        tenant_obj.save.assert_not_called()
        subscription_objects.filter.assert_not_called()
        subscription_objects.update_or_create.assert_not_called()

    @patch("sales.services.transaction.atomic")
    @patch("sales.services.schema_context")
    @patch("sales.services.Subscription.objects")
    @patch("sales.services.TierUpgradeRequest.objects")
    def test_decide_upgrade_reject_does_not_change_subscription(
        self,
        upgrade_objects,
        subscription_objects,
        schema_context_mock,
        atomic_mock,
    ):
        schema_context_mock.return_value = _passthrough_cm()
        atomic_mock.return_value = _passthrough_cm()

        current_plan = Mock(code="starter", name="Basic")
        target_plan = Mock(code="growth", name="Growth", is_active=True, price_monthly=Decimal("149"))
        tenant_obj = Mock(id=8, slug="demo", plan=current_plan)
        request_obj = Mock(
            id=9,
            status=TierUpgradeRequest.Status.PENDING,
            tenant=tenant_obj,
            current_plan=current_plan,
            target_plan=target_plan,
            payment_reference="",
        )
        upgrade_objects.select_for_update.return_value.select_related.return_value.get.return_value = request_obj

        actor = Mock(is_authenticated=True)
        result = decide_tier_upgrade_request(
            request_id=9,
            decision="reject",
            actor=actor,
            admin_note="payment not received",
        )

        self.assertEqual(request_obj.status, TierUpgradeRequest.Status.REJECTED)
        tenant_obj.save.assert_not_called()
        subscription_objects.filter.assert_not_called()
        subscription_objects.update_or_create.assert_not_called()
        self.assertEqual(result.previous_plan, current_plan)
        self.assertEqual(result.new_plan, current_plan)


class TierUpgradeTargetsViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = TierUpgradeTargetsView.as_view()

    @patch("sales.billing.sync_tenant_billing")
    @patch("sales.billing.upgrade_proration_quote")
    @patch("sales.billing.latest_subscription", return_value=None)
    @patch("sales.views.schema_context")
    @patch("sales.views.TierUpgradeRequest.objects")
    @patch("sales.views.Plan.objects")
    @patch("sales.views.Tenant.objects")
    def test_returns_upgrade_targets_for_tenant_owner(
        self,
        tenant_objects,
        plan_objects,
        upgrade_objects,
        schema_context_mock,
        _latest_sub,
        quote_mock,
        _sync_billing,
    ):
        from datetime import date
        from decimal import Decimal

        quote_mock.return_value = {
            "amount": Decimal("25.00"), "currency": "MAD",
            "current_amount": Decimal("99.00"), "target_amount": Decimal("149.00"),
            "basis": "invoice_period", "remaining_days": 15, "period_days": 30,
            "period_start": date(2026, 12, 6), "period_end": date(2027, 1, 5),
        }
        schema_context_mock.return_value = _passthrough_cm()

        current_plan = type(
            "CurrentPlan",
            (),
            {
                "code": "starter",
                "price_monthly": Decimal("99"),
                "name": "Basic",
                "can_checkout": False,
                "can_whatsapp_order": True,
                "max_languages": 1,
                "is_active": True,
            },
        )()
        growth = type(
            "GrowthPlan",
            (),
            {
                "code": "growth",
                "price_monthly": Decimal("149"),
                "name": "Growth",
                "can_checkout": False,
                "can_whatsapp_order": True,
                "max_languages": 2,
                "is_active": True,
            },
        )()
        pro = type(
            "ProPlan",
            (),
            {
                "code": "pro",
                "price_monthly": Decimal("249"),
                "name": "Pro",
                "can_checkout": True,
                "can_whatsapp_order": True,
                "max_languages": 3,
                "is_active": False,
            },
        )()
        tenant_obj = Mock(id=77, plan=current_plan)
        tenant_objects.select_related.return_value.get.return_value = tenant_obj
        plan_objects.all.return_value = [current_plan, growth, pro]
        upgrade_objects.filter.return_value.exists.return_value = False

        request = self.factory.get("/api/tier-upgrade-targets/")
        request.tenant = Mock(id=77)
        owner = Mock(is_authenticated=True, is_superuser=False, is_staff=False, is_platform_admin=False)
        owner.role = "tenant_owner"
        owner.tenant_id = 77
        owner.pk = 1
        force_authenticate(request, user=owner)

        response = self.view(request)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["current_tier_code"], "basic")
        self.assertFalse(response.data["approvals_held_proration"])
        self.assertEqual([row["code"] for row in response.data["targets"]], ["growth", "pro"])
        self.assertTrue(response.data["targets"][0]["can_request"])
        self.assertFalse(response.data["targets"][1]["is_active"])
        # P1 fix A: exact prorated quote rides each target; no lower
        # plan exists below starter, and no downgrade is pending.
        self.assertEqual(response.data["targets"][0]["proration_quote"]["amount"], "25.00")
        self.assertEqual(response.data["downgrade_targets"], [])
        self.assertIsNone(response.data["pending_plan_code"])
