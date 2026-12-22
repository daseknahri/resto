"""Kepoli next11 Track A: AdminBilling cursor + strict note/reason.

Carried: offset load-more dup/skips rows when the ledger changes
between pages (a payment/new invoice shifts every later offset).
Keyset cursor on the ledger ordering (unpaid rank, due_date,
-period_start, -id); garbage cursor 400s before the estate sync,
cursor+offset together 400. Offset path kept for compat.
Fresh: record-cash note / void reason str()-coerced non-strings --
reason=["x"] passed the required-reason audit gate as "['x']",
note={"a":1} was stored in the ledger/audit. Non-string note/method/
reason is a clean 400 before any money call. Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone


class CursorStrictTests(SimpleTestCase):
    def _get(self, params):
        from sales.billing_views import AdminBillingInvoicesView

        req = SimpleNamespace(query_params=params)
        with patch("sales.billing_views.sync_tenant_billing") as sync, \
                patch("sales.billing_views.schema_context") as ctx:
            ctx.return_value.__enter__ = MagicMock(return_value=None)
            ctx.return_value.__exit__ = MagicMock(return_value=False)
            return AdminBillingInvoicesView().get(req), sync

    def test_garbage_cursor_400_before_sync(self):
        for params in ({"cursor": "not-a-cursor"}, {"cursor": "aGVsbG8="},
                       {"cursor": "WzFd"}, {"cursor": ""},
                       {"cursor": "WzAsIjIwMjYtMTItMjIiLCIyMDI2LTEyLTIyIiwxXQ==",
                        "offset": "5"}):
            with self.subTest(params=params):
                resp, sync = self._get(params)
                self.assertEqual(resp.status_code, 400)
                sync.assert_not_called()


class RecordVoidStrictTextTests(SimpleTestCase):
    def test_non_string_note_method_reason_400_no_call(self):
        from sales.billing_views import AdminRecordCashView, AdminVoidInvoiceView

        for data in ({"amount": "99.00", "note": ["x"]},
                     {"amount": "99.00", "note": {"a": 1}},
                     {"amount": "99.00", "method": ["cash"]},
                     {"amount": "99.00", "method": True}):
            with self.subTest(data=data):
                req = SimpleNamespace(data=data, user=SimpleNamespace(pk=1))
                with patch("sales.billing_views.record_payment") as rec:
                    resp = AdminRecordCashView().post(req, 7)
                self.assertEqual(resp.status_code, 400)
                rec.assert_not_called()
        for data in ({"reason": ["operator error"]}, {"reason": True},
                     {"reason": {"r": "x"}}):
            with self.subTest(data=data):
                req = SimpleNamespace(data=data, user=SimpleNamespace(pk=1))
                with patch("sales.billing_views.void_invoice") as void:
                    resp = AdminVoidInvoiceView().post(req, 7)
                self.assertEqual(resp.status_code, 400)
                void.assert_not_called()


class CursorPaginationTests(TransactionTestCase):
    def test_cursor_no_dup_when_ledger_changes_between_pages(self):
        from django.contrib.auth import get_user_model
        from rest_framework.test import APIRequestFactory, force_authenticate

        from sales.billing_views import AdminBillingInvoicesView
        from sales.models import SubscriptionInvoice
        from tenancy.models import Plan, Tenant

        plan, _ = Plan.objects.get_or_create(
            code="starter", defaults={"name": "Basic"})
        plan.price_monthly = Decimal("99.00")
        plan.currency = "MAD"
        plan.is_active = True
        plan.save()
        tenant = Tenant(schema_name="n11a-ledger", name="N11a",
                        slug="n11a-ledger", plan=plan)
        tenant.auto_create_schema = False
        tenant.save()
        User = get_user_model()
        admin = User.objects.create_user(
            username="n11a-admin", email="n11a@next11.ma",
            password="x" * 12, role=User.Roles.PLATFORM_SUPERADMIN)
        admin.is_superuser = True
        admin.save(update_fields=["is_superuser"])
        today = timezone.localdate()

        def inv(days_ago, status):
            d = today - timedelta(days=days_ago)
            return SubscriptionInvoice.objects.create(
                tenant=tenant, plan=plan, amount=Decimal("99.00"),
                currency="MAD", period_start=d,
                period_end=d + timedelta(days=30), due_date=d, status=status)

        unpaid_old = inv(60, SubscriptionInvoice.Status.SUSPENDED)
        unpaid_new = inv(10, SubscriptionInvoice.Status.DUE)
        paid = inv(90, SubscriptionInvoice.Status.PAID)

        def get(params):
            req = APIRequestFactory().get("/api/admin/billing/invoices/", params)
            force_authenticate(req, user=admin)
            return AdminBillingInvoicesView.as_view()(req)

        page1 = get({"limit": "2"})
        self.assertEqual(page1.status_code, 200)
        self.assertEqual([r["id"] for r in page1.data["invoices"]],
                         [unpaid_old.id, unpaid_new.id])
        self.assertTrue(page1.data["has_more"])
        cursor = page1.data.get("next_cursor")
        self.assertTrue(cursor)

        # Concurrent change: a new older unpaid invoice lands before
        # the cursor; offset paging would now dup unpaid_new on page 2.
        inv(70, SubscriptionInvoice.Status.SUSPENDED)
        page2 = get({"limit": "2", "cursor": cursor})
        self.assertEqual(page2.status_code, 200)
        self.assertEqual([r["id"] for r in page2.data["invoices"]], [paid.id])
        self.assertFalse(page2.data["has_more"])
        self.assertIsNone(page2.data.get("next_cursor"))
        self.assertEqual(page2.data["total"], 4)
