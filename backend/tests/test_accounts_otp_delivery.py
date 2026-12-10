"""
Unit tests for accounts/views.py OTP delivery helpers:
  - _send_otp_sms  (Twilio SMS, returns bool)
  - _send_otp      (dispatcher: DEBUG mode / production path)

All tests are unit-level (SimpleTestCase + mocks — no real network calls).
"""
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings

from accounts.views import _send_otp, _send_otp_sms


# ══════════════════════════════════════════════════════════════════════════════
# _send_otp_sms
# ══════════════════════════════════════════════════════════════════════════════

class SendOtpSmsTests(SimpleTestCase):
    """_send_otp_sms: sends via Twilio stdlib http or returns False on error."""

    _CREDS = {
        "TWILIO_ACCOUNT_SID": "ACtest",
        "TWILIO_AUTH_TOKEN": "tok",
        "TWILIO_FROM_NUMBER": "+1555000",
    }

    # ── credentials missing → False ──────────────────────────────────────────
    @override_settings(TWILIO_ACCOUNT_SID="", TWILIO_AUTH_TOKEN="tok", TWILIO_FROM_NUMBER="+1")
    def test_missing_sid_returns_false(self):
        self.assertFalse(_send_otp_sms("+212600", "123456"))

    @override_settings(TWILIO_ACCOUNT_SID="ACtest", TWILIO_AUTH_TOKEN="", TWILIO_FROM_NUMBER="+1")
    def test_missing_token_returns_false(self):
        self.assertFalse(_send_otp_sms("+212600", "123456"))

    @override_settings(TWILIO_ACCOUNT_SID="ACtest", TWILIO_AUTH_TOKEN="tok", TWILIO_FROM_NUMBER="")
    def test_missing_from_number_returns_false(self):
        self.assertFalse(_send_otp_sms("+212600", "123456"))

    @override_settings(TWILIO_ACCOUNT_SID="", TWILIO_AUTH_TOKEN="", TWILIO_FROM_NUMBER="")
    def test_all_missing_returns_false(self):
        self.assertFalse(_send_otp_sms("+212600", "123456"))

    # ── successful send → True ────────────────────────────────────────────────
    @override_settings(**_CREDS)
    def test_successful_send_returns_true(self):
        mock_ctx = MagicMock()
        mock_ctx.__enter__ = MagicMock(return_value=None)
        mock_ctx.__exit__ = MagicMock(return_value=False)
        with patch("urllib.request.urlopen", return_value=mock_ctx) as mock_urlopen:
            result = _send_otp_sms("+212600000000", "654321")
        self.assertTrue(result)
        self.assertTrue(mock_urlopen.called)

    # ── exception swallowed → False ───────────────────────────────────────────
    @override_settings(**_CREDS)
    def test_network_error_returns_false(self):
        with patch("urllib.request.urlopen", side_effect=OSError("network error")):
            result = _send_otp_sms("+212600000000", "654321")
        self.assertFalse(result)

    @override_settings(**_CREDS)
    def test_unexpected_exception_returns_false(self):
        with patch("urllib.request.urlopen", side_effect=RuntimeError("unexpected")):
            result = _send_otp_sms("+212600000000", "654321")
        self.assertFalse(result)

    # ── request construction ─────────────────────────────────────────────────
    @override_settings(**_CREDS)
    def test_url_contains_account_sid(self):
        """The Twilio URL is built with the SID."""
        captured = []

        def _fake_urlopen(req, timeout=None):
            captured.append(req.full_url)
            ctx = MagicMock()
            ctx.__enter__ = MagicMock(return_value=None)
            ctx.__exit__ = MagicMock(return_value=False)
            return ctx

        with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            _send_otp_sms("+212600000000", "111222")

        self.assertTrue(len(captured) == 1)
        self.assertIn("ACtest", captured[0])

    # ── diagnosability: the REAL reason is logged (never the code / full phone) ──
    @override_settings(TWILIO_ACCOUNT_SID="", TWILIO_AUTH_TOKEN="tok", TWILIO_FROM_NUMBER="")
    def test_missing_settings_are_named_in_the_log(self):
        with patch("accounts.views.logger") as mock_logger:
            _send_otp_sms("+212600001234", "123456")
        logged = str(mock_logger.warning.call_args)
        self.assertIn("TWILIO_ACCOUNT_SID", logged)
        self.assertIn("TWILIO_FROM_NUMBER", logged)
        self.assertNotIn("TWILIO_AUTH_TOKEN", logged)  # it is set — only empty ones are listed
        self.assertNotIn("123456", logged)

    @override_settings(**_CREDS)
    def test_twilio_rejection_logs_status_code_and_masked_message(self):
        import io
        import json
        import urllib.error

        body = json.dumps({
            "code": 21408,
            "message": "Permission to send an SMS has not been enabled for the region indicated by "
                       "the 'To' number: +212600001234.",
        }).encode()
        err = urllib.error.HTTPError("https://api.twilio.com", 400, "Bad Request", {}, io.BytesIO(body))
        with patch("urllib.request.urlopen", side_effect=err):
            with patch("accounts.views.logger") as mock_logger:
                self.assertFalse(_send_otp_sms("+212600001234", "654321"))
        logged = str(mock_logger.warning.call_args)
        self.assertIn("21408", logged)
        self.assertIn("400", logged)
        self.assertIn("region", logged)
        self.assertNotIn("+212600001234", logged)  # the echoed 'To' number is masked
        self.assertNotIn("654321", logged)         # never the code

    @override_settings(**_CREDS)
    def test_network_error_reason_is_logged(self):
        with patch("urllib.request.urlopen", side_effect=OSError("timed out")):
            with patch("accounts.views.logger") as mock_logger:
                _send_otp_sms("+212600001234", "654321")
        logged = str(mock_logger.warning.call_args)
        self.assertIn("OSError", logged)
        self.assertIn("timed out", logged)


# ══════════════════════════════════════════════════════════════════════════════
# _send_otp
# ══════════════════════════════════════════════════════════════════════════════

class SendOtpTests(SimpleTestCase):
    """_send_otp: in DEBUG mode just logs; in production calls _send_otp_sms."""

    # ── DEBUG mode ────────────────────────────────────────────────────────────
    @override_settings(DEBUG=True)
    def test_debug_mode_does_not_call_sms(self):
        with patch("accounts.views._send_otp_sms") as mock_sms:
            _send_otp("+212600000000", "123456")
        mock_sms.assert_not_called()

    @override_settings(DEBUG=True)
    def test_debug_mode_never_logs_code(self):
        # M-19 (r13): the DEBUG OTP log line was removed by design — the code
        # must never appear in logs, not even in DEBUG. The DEBUG fast-path
        # now returns without logging anything, so pin the absence.
        with patch("accounts.views.logger") as mock_logger:
            _send_otp("+212600000000", "999888")
        mock_logger.info.assert_not_called()
        self.assertNotIn("999888", str(mock_logger.mock_calls))

    # ── production mode (now async) ────────────────────────────────────────────
    # PERF: in production _send_otp no longer calls Twilio inline — it enqueues the
    # accounts.tasks.customer_otp_sms task (the blocking HTTP POST runs on the worker).
    # The "not configured / failed" warning moved into the task (see the task tests below).
    @override_settings(DEBUG=False)
    def test_production_enqueues_otp_sms_task(self):
        from accounts.tasks import customer_otp_sms
        with patch("accounts.tasks.enqueue") as mock_enqueue:
            _send_otp("+212600000000", "123456")
        mock_enqueue.assert_called_once_with(customer_otp_sms, "+212600000000", "123456")

    @override_settings(DEBUG=False)
    def test_production_does_not_send_twilio_inline(self):
        """The Twilio send must NOT happen on the request thread anymore."""
        with patch("accounts.tasks.enqueue"):
            with patch("accounts.views._send_otp_sms") as mock_sms:
                _send_otp("+212600000000", "123456")
        mock_sms.assert_not_called()


# ══════════════════════════════════════════════════════════════════════════════
# customer_otp_sms task — the real Twilio send + its warning now live here
# ══════════════════════════════════════════════════════════════════════════════

class CustomerOtpSmsTaskTests(SimpleTestCase):
    """The OTP SMS task wraps _send_otp_sms and preserves its not-configured/failed
    warning. Runs the task body directly via .run() (no broker needed)."""

    def _run(self, phone="+212600000000", code="123456"):
        from accounts.tasks import customer_otp_sms
        customer_otp_sms.run(phone, code)

    def test_task_calls_send_otp_sms(self):
        with patch("accounts.views._send_otp_sms", return_value=True) as mock_sms:
            self._run("+212600000000", "123456")
        mock_sms.assert_called_once_with("+212600000000", "123456")

    def test_task_logs_warning_when_sms_fails(self):
        with patch("accounts.views._send_otp_sms", return_value=False):
            with patch("accounts.tasks.logger") as mock_logger:
                self._run("+212600000000", "123456")
        mock_logger.warning.assert_called_once()

    def test_task_no_warning_when_sms_succeeds(self):
        with patch("accounts.views._send_otp_sms", return_value=True):
            with patch("accounts.tasks.logger") as mock_logger:
                self._run("+212600000000", "123456")
        mock_logger.warning.assert_not_called()

    def test_short_phone_uses_asterisks_in_warning(self):
        """Phone shorter than 4 chars → '****' in warning, no IndexError."""
        with patch("accounts.views._send_otp_sms", return_value=False):
            with patch("accounts.tasks.logger") as mock_logger:
                self._run("+1", "123456")   # len < 4
        warning_args = str(mock_logger.warning.call_args)
        self.assertIn("****", warning_args)

    def test_long_phone_shows_last_four_digits_in_warning(self):
        """Phone >= 4 chars → last 4 chars shown in warning."""
        with patch("accounts.views._send_otp_sms", return_value=False):
            with patch("accounts.tasks.logger") as mock_logger:
                self._run("+212600001234", "999")
        warning_args = str(mock_logger.warning.call_args)
        self.assertIn("1234", warning_args)
