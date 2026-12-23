"""Heavy24 track F (23 Dec 2026): Darija/AR/FR copy audit proof.

Gaps proven here (pre-fix failures):
1. Billing reminder mail was English-only and said "your menu" to
   every business type (shop owners included).
2. Activation mail/WhatsApp said "Your restaurant workspace" /
   "publish your menu" / checklist "dishes" for shops too.
3. Password-reset + OTP mail English-only, no locale seam.
4. Marketing-mail footer fallback said "this restaurant".
5. No tenant->mail-locale seam (profile.language never reached mail).
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from accounts.messaging import (
    send_marketing_email,
    send_otp_email,
    send_password_reset_email,
    send_renewal_reminder_email,
)
from sales.messaging import (
    build_activation_message,
    build_owner_checklist,
    send_activation_email,
    tenant_mail_locale,
)

ARABIC = range(0x0600, 0x06FF)


def has_arabic(text):
    return any(ord(ch) in ARABIC for ch in text)


class ReminderMailLocaleTests(SimpleTestCase):
    @patch("accounts.messaging.send_mail", return_value=1)
    def test_reminder_french_trial_ending(self, mock_send):
        send_renewal_reminder_email(
            email="owner@example.com", tenant_name="Boutique Test",
            grace_days=7, stage="trial_ending", due_date="2026-12-26",
            amount_due="99", billing_url="https://x.example/owner/profile?tab=billing",
            locale="fr",
        )
        subject, body = mock_send.call_args.args[0], mock_send.call_args.args[1]
        self.assertIn("essai", subject.lower())
        self.assertIn("facturation", body.lower())
        self.assertNotIn("your menu", body.lower())
        self.assertIn("https://x.example/owner/profile?tab=billing", body)

    @patch("accounts.messaging.send_mail", return_value=1)
    def test_reminder_arabic_suspended(self, mock_send):
        send_renewal_reminder_email(
            email="owner@example.com", tenant_name="Boutique Test",
            grace_days=0, stage="suspended", amount_due="99", locale="ar",
        )
        subject, body = mock_send.call_args.args[0], mock_send.call_args.args[1]
        self.assertTrue(has_arabic(subject), subject)
        self.assertTrue(has_arabic(body), body)
        self.assertNotIn("public menu", body.lower())

    @patch("accounts.messaging.send_mail", return_value=1)
    def test_reminder_english_default_is_business_neutral(self, mock_send):
        send_renewal_reminder_email(
            email="owner@example.com", tenant_name="Boutique Test",
            grace_days=7, stage="due_soon", amount_due="99",
        )
        body = mock_send.call_args.args[1]
        self.assertNotIn("your menu", body.lower())
        self.assertIn("billing page", body.lower())

    @patch("accounts.messaging.send_mail", return_value=1)
    def test_reminder_unknown_locale_falls_back_english(self, mock_send):
        send_renewal_reminder_email(
            email="owner@example.com", tenant_name="Boutique Test",
            grace_days=7, stage="grace", locale="ary",
        )
        body = mock_send.call_args.args[1]
        # Darija mail copy is native-check gated: ary must not invent
        # Darija, it falls back to a shipped locale (fr or en), never raw.
        self.assertTrue("billing" in body.lower() or "facturation" in body.lower())


class ActivationCopyTests(SimpleTestCase):
    @patch("sales.messaging.send_mail", return_value=1)
    def test_activation_email_neutral_and_french(self, mock_send):
        send_activation_email(
            "owner@example.com", "https://x/owner", "https://x/signin",
            "https://x/activate?token=t", "https://x/owner/onboarding",
            "https://x/browse", "tok", locale="fr",
        )
        subject, body = mock_send.call_args.args[0], mock_send.call_args.args[1]
        self.assertNotIn("restaurant", (subject + body).lower())
        self.assertIn("Kepoli", subject)
        self.assertTrue(
            "espace" in (subject + body).lower() or has_arabic(subject + body)
        )

    def test_activation_message_and_checklist_neutral(self):
        msg = build_activation_message(
            "https://x/owner", "https://x/signin", "https://x/activate",
            "https://x/owner/onboarding", "https://x/browse", "tok",
        )
        checklist = " ".join(build_owner_checklist(
            "https://x/owner", "https://x/signin", "https://x/activate",
            "https://x/owner/onboarding", "https://x/browse",
        ))
        self.assertNotIn("restaurant", msg.lower())
        self.assertNotIn("dishes", checklist.lower())


class AccountMailLocaleTests(SimpleTestCase):
    @patch("accounts.messaging.send_mail", return_value=1)
    def test_password_reset_french(self, mock_send):
        send_password_reset_email("o@example.com", "https://x/reset", "tok", locale="fr")
        subject = mock_send.call_args.args[0]
        self.assertIn("mot de passe", subject.lower())

    @patch("accounts.messaging.send_mail", return_value=1)
    def test_otp_arabic(self, mock_send):
        send_otp_email("o@example.com", "123456", locale="ar")
        subject, body = mock_send.call_args.args[0], mock_send.call_args.args[1]
        self.assertTrue(has_arabic(subject + body))
        self.assertIn("123456", body)

    @patch("accounts.messaging.EmailMessage")
    def test_marketing_footer_business_neutral(self, mock_msg):
        mock_msg.return_value.send.return_value = 1
        send_marketing_email("c@example.com", "Hi", "Body")
        body = mock_msg.call_args.kwargs["body"]
        self.assertNotIn("this restaurant", body.lower())
        self.assertIn("this business", body.lower())


class TenantMailLocaleTests(SimpleTestCase):
    def test_profile_language_wins(self):
        tenant = SimpleNamespace(profile=SimpleNamespace(language="ar"))
        self.assertEqual(tenant_mail_locale(tenant), "ar")

    def test_missing_profile_defaults_english(self):
        self.assertEqual(tenant_mail_locale(SimpleNamespace()), "en")
        tenant = SimpleNamespace(profile=SimpleNamespace(language=""))
        self.assertEqual(tenant_mail_locale(tenant), "en")

    def test_unsupported_language_defaults_english(self):
        tenant = SimpleNamespace(profile=SimpleNamespace(language="de"))
        self.assertEqual(tenant_mail_locale(tenant), "en")
