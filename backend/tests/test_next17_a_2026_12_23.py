"""Kepoli next17 Track A: drifted plan limits + claim rows of deleted tenants.

Fresh: plan limit fields were cast with bare int() -- int(NaN)/int("x")
crashed entitlements (and the staff cap), the dish cap's crash was
swallowed by its broad except so dish creation fell through UNLIMITED,
int(True) capped a plan at 1 dish/staff/language, int(1.9) truncated,
and a negative limit read as unlimited (cap checks are ``> 0``). Only
a real int >= 0 is a limit; anything else falls back to the field
default (languages 1, dishes/staff 0 = unlimited). Grace days drift
the same way: only a real int 0..30, else the 7-day default.
Carried (claim rows for deleted tenants): SignupPhoneClaim.tenant is
SET_NULL, so deleting a tenant left a tenant-null claim that blocked
the number until the 1h stale-claim window from claim creation.
Deleting the tenant now releases its claims. Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TransactionTestCase


def _plan(**kw):
    base = dict(code="starter", name="Basic", is_active=True,
                can_checkout=False, can_whatsapp_order=True,
                max_languages=3, max_dishes=50, max_staff_accounts=5)
    base.update(kw)
    return SimpleNamespace(**base)


class DriftedPlanLimitTests(SimpleTestCase):
    def test_invalid_limits_fall_back_to_defaults(self):
        from tenancy.tiering import plan_entitlements

        for bad in (Decimal("NaN"), Decimal("Infinity"), float("nan"),
                    float("inf"), True, 1.9, -3, "50", [50], None):
            with self.subTest(limit=bad):
                ent = plan_entitlements(_plan(
                    max_languages=bad, max_dishes=bad,
                    max_staff_accounts=bad))
                self.assertEqual(ent["max_languages"], 1)
                self.assertEqual(ent["max_dishes"], 0)
                self.assertEqual(ent["max_staff_accounts"], 0)

    def test_valid_limits_preserved(self):
        from tenancy.tiering import plan_entitlements

        ent = plan_entitlements(_plan())
        self.assertEqual(ent["max_languages"], 3)
        self.assertEqual(ent["max_dishes"], 50)
        self.assertEqual(ent["max_staff_accounts"], 5)
        ent = plan_entitlements(_plan(max_dishes=0, max_staff_accounts=0))
        self.assertEqual(ent["max_dishes"], 0)
        self.assertEqual(ent["max_staff_accounts"], 0)

    def test_plan_limit_helper(self):
        from tenancy.tiering import plan_limit

        self.assertEqual(plan_limit(50, 0), 50)
        self.assertEqual(plan_limit(0, 0), 0)
        for bad in (True, 1.9, -1, "50", Decimal("NaN"), None, [1]):
            with self.subTest(limit=bad):
                self.assertEqual(plan_limit(bad, 7), 7)

    def test_grace_days_drift_falls_back(self):
        from sales import billing
        from tenancy.models import Tenant

        for bad in (True, -1, 1.9, "7", Decimal("NaN"), None, 999):
            with self.subTest(grace=bad):
                with patch.object(Tenant, "GRACE_PERIOD_DAYS", bad):
                    self.assertEqual(billing.grace_days(), 7)
        with patch.object(Tenant, "GRACE_PERIOD_DAYS", 10):
            self.assertEqual(billing.grace_days(), 10)
        with patch.object(Tenant, "GRACE_PERIOD_DAYS", 0):
            self.assertEqual(billing.grace_days(), 0)


class DeletedTenantClaimTests(TransactionTestCase):
    def test_tenant_delete_releases_phone_claims(self):
        from sales.models import SignupPhoneClaim
        from tenancy.models import Plan, Tenant

        plan, _ = Plan.objects.get_or_create(
            code="starter", defaults={"name": "Basic"})
        tenant = Tenant(schema_name="n17a_claim", name="N17A",
                        slug="n17a-claim", plan=plan)
        tenant.auto_create_schema = False
        tenant.save()
        SignupPhoneClaim.objects.create(
            phone_e164="+212600000017", tenant=tenant,
            source="self_signup")
        SignupPhoneClaim.objects.create(
            phone_e164="+212600000018", tenant=None, source="self_signup")

        tenant.delete()

        self.assertFalse(SignupPhoneClaim.objects.filter(
            phone_e164="+212600000017").exists())
        # An unrelated in-flight claim is untouched.
        self.assertTrue(SignupPhoneClaim.objects.filter(
            phone_e164="+212600000018").exists())
