"""Wave M M-07 tests: reconcile_topups command + kepoli.E003 check.

All Stripe calls are mocked (patch.dict sys.modules) — no live calls.
"""
import sys
from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, override_settings


def _stripe_session(*, paid=True, customer_id="7", amount_total=5000):
    return {
        "id": "cs_test_123",
        "payment_status": "paid" if paid else "unpaid",
        "amount_total": amount_total,
        "metadata": {"customer_id": customer_id},
    }


def _stripe_module(session):
    mock = MagicMock()
    mock.checkout.Session.retrieve.return_value = session
    return mock


class ReconcileTopupsTests(SimpleTestCase):
    def _run(self, session, *, topup_exists=False, session_id="cs_test_123"):
        stdout = StringIO()
        with patch.dict(sys.modules, {"stripe": _stripe_module(session)}), \
                patch("accounts.models.WalletTransaction") as WT, \
                patch("accounts.models.CustomerTopUpAttempt") as Attempt, \
                patch("accounts.wallet_service.credit_wallet") as credit:
            WT.Type.TOPUP = "topup"
            WT.objects.filter.return_value.exists.return_value = topup_exists
            Attempt.Status.CREDITED = "credited"
            Attempt.Status.FAILED = "failed"
            with override_settings(PSP_STRIPE_SECRET_KEY="sk_test_x"):
                call_command("reconcile_topups", session_id, stdout=stdout)
        return stdout.getvalue(), credit, WT, Attempt

    def test_paid_without_topup_credits_once(self):
        out, credit, WT, Attempt = self._run(_stripe_session())
        credit.assert_called_once()
        _, kwargs = credit.call_args
        self.assertEqual(kwargs["customer_id"], "7")
        self.assertEqual(str(kwargs["amount"]), "50.00")
        self.assertEqual(kwargs["idempotency_key"], "topup:cs_test_123")
        self.assertEqual(kwargs["reference"], "stripe:cs_test_123")
        self.assertIn("reconciled", out)
        Attempt.objects.filter.assert_called()

    def test_second_run_is_noop_when_topup_row_exists(self):
        out, credit, WT, Attempt = self._run(_stripe_session(), topup_exists=True)
        credit.assert_not_called()
        self.assertIn("already credited", out)

    def test_unpaid_session_never_credits(self):
        out, credit, WT, Attempt = self._run(_stripe_session(paid=False))
        credit.assert_not_called()
        self.assertIn("not paid", out)

    def test_missing_sdk_is_a_clean_error(self):
        # sys.modules["stripe"] = None makes `import stripe` raise ImportError
        # even when the real SDK is installed on disk.
        with patch.dict(sys.modules, {"stripe": None}), \
                patch("accounts.models.WalletTransaction"), \
                patch("accounts.wallet_service.credit_wallet") as credit:
            with self.assertRaises(CommandError):
                call_command("reconcile_topups", "cs_test_123", stdout=StringIO())
        credit.assert_not_called()

    def test_missing_secret_is_a_clean_error(self):
        with patch.dict(sys.modules, {"stripe": _stripe_module(_stripe_session())}), \
                patch("accounts.wallet_service.credit_wallet") as credit:
            with override_settings(PSP_STRIPE_SECRET_KEY=""):
                with self.assertRaises(CommandError):
                    call_command("reconcile_topups", "cs_test_123", stdout=StringIO())
        credit.assert_not_called()

    def test_list_uncredited_lists_only_missing_rows(self):
        from types import SimpleNamespace
        attempts = [
            SimpleNamespace(session_id="cs_a", customer_id=1, amount="10.00", status="created"),
            SimpleNamespace(session_id="cs_b", customer_id=2, amount="20.00", status="created"),
        ]
        stdout = StringIO()
        with patch("accounts.models.WalletTransaction") as WT, \
                patch("accounts.models.CustomerTopUpAttempt") as Attempt:
            WT.Type.TOPUP = "topup"
            Attempt.Status.CREATED = "created"
            Attempt.objects.filter.return_value.order_by.return_value.__getitem__.return_value = attempts
            # cs_a already has a TOPUP row; cs_b does not.
            WT.objects.filter.return_value.exists.side_effect = [True, False]
            call_command("reconcile_topups", "--list-uncredited", stdout=stdout)
        out = stdout.getvalue()
        self.assertIn("cs_b", out)
        self.assertNotIn("cs_a", out)
        self.assertIn("1 uncredited", out)

    def test_expired_session_marks_attempt_failed(self):
        """R7-24: a session Stripe reports as expired is marked FAILED locally
        (not left CREATED to be re-scanned every hour) and nothing is credited."""
        session = dict(_stripe_session(paid=False), status="expired")
        out, credit, WT, Attempt = self._run(session)
        credit.assert_not_called()
        self.assertIn("expired", out)
        Attempt.objects.filter.return_value.update.assert_called_once_with(
            status="failed"
        )


class PspSiteUrlCheckTests(SimpleTestCase):
    def test_enabled_without_https_url_is_error(self):
        from config.checks import psp_site_url_configured
        with override_settings(DEBUG=False, PSP_TOPUP_ENABLED=True, PSP_SITE_URL="menu.example.com"):
            issues = psp_site_url_configured(None)
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].id, "kepoli.E003")

    def test_enabled_with_https_url_is_clean(self):
        from config.checks import psp_site_url_configured
        with override_settings(DEBUG=False, PSP_TOPUP_ENABLED=True, PSP_SITE_URL="https://menu.example.com"):
            self.assertEqual(psp_site_url_configured(None), [])

    def test_disabled_is_clean(self):
        from config.checks import psp_site_url_configured
        with override_settings(DEBUG=False, PSP_TOPUP_ENABLED=False, PSP_SITE_URL="not-a-url"):
            self.assertEqual(psp_site_url_configured(None), [])

    def test_debug_is_clean(self):
        from config.checks import psp_site_url_configured
        with override_settings(DEBUG=True, PSP_TOPUP_ENABLED=True, PSP_SITE_URL="not-a-url"):
            self.assertEqual(psp_site_url_configured(None), [])

# ── R6-19: --reconcile-all (hourly Beat mode) ─────────────────────────────
# Same double-credit guards as the single-session path; one bad session is
# logged and skipped, never stops the batch; each auto-credit is logged on the
# payments channel (money moved without a webhook).

from types import SimpleNamespace as _SimpleNamespace


class ReconcileAllTests(SimpleTestCase):
    def _run_all(self, attempts, sessions, *, exists=None, respect_slice=False):
        """attempts: list of SimpleNamespace(session_id=...).
        sessions: {session_id: stripe session dict OR Exception to raise}.
        exists: True/False (pre-check return) or list side_effect for the
        TOPUP-row exists() calls (pre-check + inner check per attempt)."""
        from unittest.mock import MagicMock as _MagicMock

        stdout = StringIO()
        stripe_mock = _MagicMock()

        def _retrieve(sid):
            result = sessions[sid]
            if isinstance(result, Exception):
                raise result
            return result

        stripe_mock.checkout.Session.retrieve.side_effect = _retrieve
        with patch.dict(sys.modules, {"stripe": stripe_mock}), \
                patch("accounts.models.WalletTransaction") as WT, \
                patch("accounts.models.CustomerTopUpAttempt") as Attempt, \
                patch("accounts.wallet_service.credit_wallet") as credit:
            WT.Type.TOPUP = "topup"
            Attempt.Status.CREATED = "created"
            Attempt.Status.CREDITED = "credited"
            Attempt.Status.FAILED = "failed"
            if respect_slice:
                # R7-24: honour the [:100] slice so a 150-attempt test exercises
                # the cap (the default mock returns the whole list regardless).
                Attempt.objects.filter.return_value.order_by.return_value.__getitem__.side_effect = lambda s: attempts[s]
            else:
                Attempt.objects.filter.return_value.order_by.return_value.__getitem__.return_value = attempts
            if isinstance(exists, list):
                WT.objects.filter.return_value.exists.side_effect = exists
            else:
                WT.objects.filter.return_value.exists.return_value = exists
            with override_settings(PSP_STRIPE_SECRET_KEY="sk_test_x"):
                call_command("reconcile_topups", "--reconcile-all", stdout=stdout)
        return stdout.getvalue(), credit, WT, Attempt

    def _attempt(self, session_id="cs_test_123"):
        return _SimpleNamespace(
            session_id=session_id, customer_id=7, amount="50.00", status="created"
        )

    def test_reconcile_all_credits_paid_attempt_once(self):
        # Pack sketch: attempt CREATED 2h ago, Stripe session paid, no TOPUP
        # row -> scheduled run credits once.
        out, credit, WT, Attempt = self._run_all(
            [self._attempt()], {"cs_test_123": _stripe_session()}, exists=[False, False]
        )
        credit.assert_called_once()
        _, kwargs = credit.call_args
        self.assertEqual(kwargs["idempotency_key"], "topup:cs_test_123")
        self.assertEqual(kwargs["reference"], "stripe:cs_test_123")
        self.assertIn("1 credited", out)

    def test_reconcile_all_second_run_is_noop(self):
        # Pack sketch: run again -> no-op (TOPUP row now exists).
        out, credit, WT, Attempt = self._run_all(
            [self._attempt()], {"cs_test_123": _stripe_session()}, exists=True
        )
        credit.assert_not_called()
        self.assertIn("0 credited, 1 already credited", out)

    def test_reconcile_all_skips_unpaid_attempt(self):
        out, credit, WT, Attempt = self._run_all(
            [self._attempt()],
            {"cs_test_123": _stripe_session(paid=False)},
            exists=[False, False],
        )
        credit.assert_not_called()
        self.assertIn("1 not paid", out)

    def test_reconcile_all_continues_past_a_failing_attempt(self):
        # One bad session (Stripe lookup raises) must not strand the rest.
        out, credit, WT, Attempt = self._run_all(
            [self._attempt("cs_test_123"), self._attempt("cs_bad")],
            {
                "cs_test_123": _stripe_session(),
                "cs_bad": Exception("boom"),
            },
            exists=[False, False, False],
        )
        credit.assert_called_once()
        self.assertIn("1 credited", out)
        self.assertIn("1 failed", out)


# ── R7-24: oldest-first + local expiry ────────────────────────────────────────

class ReconcileAllOldestFirstTests(SimpleTestCase):
    # NOTE: deliberately NOT a subclass of ReconcileAllTests — inheriting it
    # would re-run the parent's 4 tests under this class name (+4 duplicates).
    # _run_all is called unbound; _attempt is the same 3-line helper.
    def _attempt(self, session_id="cs_test_123"):
        from types import SimpleNamespace as _NS
        return _NS(
            session_id=session_id, customer_id=7, amount="50.00", status="created"
        )

    def _expired_session(self, sid):
        return {
            "id": sid,
            "status": "expired",
            "payment_status": "unpaid",
            "amount_total": 5000,
            "metadata": {"customer_id": "7"},
        }

    def test_oldest_paid_credited_and_abandoned_expired(self):
        """150 CREATED attempts: the oldest 10 paid, the newest 140 abandoned.
        Run 1 (oldest 100) credits the 10 paid and marks the 90 abandoned
        FAILED; run 2 clears the remaining 50. Under the old newest-first
        order the 10 paid would never have been reached."""
        attempts = [self._attempt(f"cs_old_{i:03d}") for i in range(10)] + [
            self._attempt(f"cs_new_{i:03d}") for i in range(140)
        ]
        sessions = {f"cs_old_{i:03d}": dict(_stripe_session(), id=f"cs_old_{i:03d}")
                    for i in range(10)}
        sessions.update({f"cs_new_{i:03d}": self._expired_session(f"cs_new_{i:03d}")
                         for i in range(140)})
        # Run 1: 100 pre-checks + 10 inner TOPUP checks (paid only).
        out, credit, WT, Attempt = ReconcileAllTests._run_all(
            self, attempts, sessions, exists=[False] * 110, respect_slice=True
        )
        self.assertEqual(credit.call_count, 10)
        self.assertIn(
            "10 credited, 0 already credited, 0 not paid, 90 expired, 0 failed.", out
        )
        Attempt.objects.filter.return_value.order_by.assert_called_once_with(
            "created_at"
        )
        updates = Attempt.objects.filter.return_value.update.call_args_list
        failed_updates = [c for c in updates if c.kwargs.get("status") == "failed"]
        credited_updates = [c for c in updates if c.kwargs.get("status") == "credited"]
        self.assertEqual(len(failed_updates), 90)
        self.assertEqual(len(credited_updates), 10)
        # Run 2: the remaining 50 abandoned attempts expire, nothing left.
        out2, credit2, WT2, Attempt2 = ReconcileAllTests._run_all(
            self, attempts[100:], sessions, exists=[False] * 50, respect_slice=True
        )
        credit2.assert_not_called()
        self.assertIn(
            "0 credited, 0 already credited, 0 not paid, 50 expired, 0 failed.", out2
        )

    def test_list_uncredited_is_oldest_first(self):
        """--list-uncredited shows the attempts the batch will process first."""
        from types import SimpleNamespace as _NS
        attempts = [
            _NS(session_id="cs_a", customer_id=1, amount="10.00", status="created"),
        ]
        stdout = StringIO()
        with patch("accounts.models.WalletTransaction") as WT, \
                patch("accounts.models.CustomerTopUpAttempt") as Attempt:
            WT.Type.TOPUP = "topup"
            Attempt.Status.CREATED = "created"
            Attempt.objects.filter.return_value.order_by.return_value.__getitem__.return_value = attempts
            WT.objects.filter.return_value.exists.return_value = False
            call_command("reconcile_topups", "--list-uncredited", stdout=stdout)
        Attempt.objects.filter.return_value.order_by.assert_called_once_with(
            "created_at"
        )
        self.assertIn("cs_a", stdout.getvalue())


class ReconcileTopupsBeatTests(SimpleTestCase):
    def test_command_scheduled_hourly(self):
        # R6-19: the reconciler runs on Beat, hourly.
        from django.conf import settings

        entries = {e["task"]: e for e in settings.CELERY_BEAT_SCHEDULE.values()}
        self.assertIn("cron.reconcile_topups", entries)
        self.assertEqual(entries["cron.reconcile_topups"]["schedule"], 3600.0)

    def test_cron_task_exists(self):
        from accounts.tasks import reconcile_topups

        self.assertEqual(reconcile_topups.name, "cron.reconcile_topups")


# ── R7-23: webhook + reconciler share one session-scoped key ─────────────────

class TopupSharedKeyTests(SimpleTestCase):
    """The webhook and the reconciler credit with the SAME idempotency key
    (topup:<session_id>), so the wallet service's re-check under the customer
    row lock serialises them: one session credits once even when both paths
    run. The fake credit_wallet below mimics the real idempotency store — the
    first call with a key credits, a repeat with the same key replays."""

    _PSP = dict(
        PSP_TOPUP_ENABLED=True,
        PSP_STRIPE_SECRET_KEY="sk_test_dummy",
        PSP_SITE_URL="https://example.com",
        DEBUG=True,
    )

    def _stripe_mock(self, session):
        mock = MagicMock()
        mock.api_key = ""
        mock.error.SignatureVerificationError = Exception
        mock.checkout.Session.retrieve.return_value = session
        return mock

    def _fake_credit(self):
        calls, credited = [], {}

        def _credit(customer_id, amount, **kwargs):
            calls.append(kwargs["idempotency_key"])
            key = kwargs["idempotency_key"]
            if key in credited:
                return credited[key]
            row = MagicMock()
            credited[key] = row
            return row

        return _credit, calls, credited

    def _webhook_event(self):
        return {
            "id": "evt_shared",
            "type": "checkout.session.completed",
            "data": {"object": {
                "id": "cs_shared",
                "payment_status": "paid",
                "amount_total": 15000, "currency": "mad",
                "metadata": {"customer_id": "42", "amount": "150.00"},
            }},
        }

    def _session(self):
        return {
            "id": "cs_shared",
            "payment_status": "paid",
            "amount_total": 15000,
            "metadata": {"customer_id": "42"},
        }

    def _drive_webhook(self, fake_credit):
        import json
        from rest_framework.test import APIRequestFactory
        from accounts.views import CustomerTopUpWebhookView
        payload = json.dumps(self._webhook_event()).encode()
        req = APIRequestFactory().post(
            "/api/customer/topup/webhook/", data=payload, content_type="application/json"
        )
        with patch("accounts.wallet_service.credit_wallet", side_effect=fake_credit), \
                patch("accounts.models.CustomerTopUpAttempt"), \
                patch.dict("sys.modules", {"stripe": self._stripe_mock(self._session())}):
            with override_settings(**self._PSP):
                resp = CustomerTopUpWebhookView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.data.get("ok"))

    def _drive_reconciler(self, fake_credit):
        with patch("accounts.wallet_service.credit_wallet", side_effect=fake_credit), \
                patch("accounts.models.WalletTransaction") as WT, \
                patch("accounts.models.CustomerTopUpAttempt") as Attempt, \
                patch.dict("sys.modules", {"stripe": self._stripe_mock(self._session())}):
            WT.Type.TOPUP = "topup"
            WT.objects.filter.return_value.exists.return_value = False
            Attempt.Status.CREDITED = "credited"
            Attempt.Status.FAILED = "failed"
            with override_settings(PSP_STRIPE_SECRET_KEY="sk_test_x"):
                call_command("reconcile_topups", "cs_shared", stdout=StringIO())

    def test_webhook_then_reconciler_credits_once(self):
        fake_credit, calls, credited = self._fake_credit()
        self._drive_webhook(fake_credit)
        self._drive_reconciler(fake_credit)
        self.assertEqual(len(calls), 2)
        self.assertEqual(set(calls), {"topup:cs_shared"})
        self.assertEqual(len(credited), 1)

    def test_reconciler_then_webhook_credits_once(self):
        fake_credit, calls, credited = self._fake_credit()
        self._drive_reconciler(fake_credit)
        self._drive_webhook(fake_credit)
        self.assertEqual(len(calls), 2)
        self.assertEqual(set(calls), {"topup:cs_shared"})
        self.assertEqual(len(credited), 1)
