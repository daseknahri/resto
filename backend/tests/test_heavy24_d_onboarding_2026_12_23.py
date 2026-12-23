"""Heavy24 D onboarding/commercial proof (23 Dec 2026).

Fresh-eyes gaps on base 3b7d3bfb:
1. Reminder grace truth: maybe_send_billing_reminder used
   ``grace_days_left or grace_days()`` -- on the LAST grace day
   (grace_days_left == 0) the email claimed the full 7 days remained.
2. Grace mail wording at 0 days must say last day, not "0 day(s)".
3. enforce_subscriptions dry-run reported legacy counts only while
   invoice tenants (the normal signup shape) transition only via
   sync on --apply, and --grace-days silently did not move invoice
   grace -- operator read a clean dry-run / override that lied.
"""
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command
from django.test import SimpleTestCase, TransactionTestCase, override_settings

from accounts.messaging import send_renewal_reminder_email


class ReminderGraceTruthTests(SimpleTestCase):
    def test_last_grace_day_reminder_does_not_claim_full_window(self):
        from sales.billing import maybe_send_billing_reminder

        tenant = SimpleNamespace(
            id=7, slug="chez-test", name="Chez Test",
            lifecycle_status="active", is_active=True,
            owner=SimpleNamespace(email="owner@example.com"),
        )
        state = {
            "in_trial": False,
            "arrears": {
                "stage": "grace", "reminder_due": True,
                "reminder_key": "grace:inv1:0d",
                "grace_days_left": 0, "grace_ends_at": "2026-12-23",
                "oldest_due_date": "2026-12-16",
                "arrears_count": 1, "arrears_total": "99.00",
                "currency": "MAD", "anchor_invoice_id": 1,
            },
        }
        with patch("sales.billing.AdminAuditLog") as audit, patch(
            "accounts.messaging.send_renewal_reminder_email",
            return_value=1,
        ) as send, patch(
            "sales.messaging.build_billing_url",
            return_value="https://chez-test.example/owner/profile?tab=billing",
        ):
            audit.objects.filter.return_value.exists.return_value = False
            self.assertTrue(maybe_send_billing_reminder(tenant, state))
        self.assertEqual(send.call_args.kwargs["grace_days"], 0)

    @override_settings(EMAIL_FAIL_SILENTLY=True, KEPOLI_CASH_WHATSAPP="")
    @patch("accounts.messaging.send_mail", return_value=1)
    def test_grace_mail_at_zero_days_says_last_day(self, mock_send):
        send_renewal_reminder_email(
            email="owner@example.com", tenant_name="Chez Test",
            grace_days=0, stage="grace", amount_due="99.00",
            due_date="2026-12-16", grace_ends_at="2026-12-23",
        )
        body = mock_send.call_args.args[1]
        self.assertIn("last day", body.lower())
        self.assertNotIn("0 day(s) remaining", body)


class EnforceDryRunTruthTests(TransactionTestCase):
    def test_dry_run_names_invoice_tenants_not_evaluated(self):
        out = StringIO()
        call_command("enforce_subscriptions", stdout=out)
        text = out.getvalue()
        self.assertIn("[dry-run]", text)
        self.assertIn("invoice", text.lower())
        self.assertIn("--apply", text)

    def test_grace_override_warns_invoice_grace_unchanged(self):
        out = StringIO()
        call_command(
            "enforce_subscriptions", "--grace-days", "0", stdout=out)
        text = out.getvalue().lower()
        self.assertIn("legacy", text)
        self.assertIn("invoice", text)
