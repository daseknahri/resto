"""Kepoli heavy33 Track D security/privacy proof (red-first).

Fresh gaps in the carried residual areas:
1. Analytics PII redaction bypasses: dotted/parenthesised and
   percent-encoded phone numbers, percent-encoded emails and
   hyphenated long token segments survived validate_path into
   owner-visible analytics rows; dotted phones survived the
   metadata value check; phone-shaped category/dish slugs were
   stored verbatim.
2. MFA TOTP replay: the enrollment-confirm code was never recorded
   as used (replayable at verify within the window) and confirm
   success did not clear the failure lockout; the disable code had
   no replay check at all. Verify already had both guards.
3. Direct-call (non-HTTP) non-object bodies crashed .data.get on
   the MFA doors and on every accounts door reading through
   _strict_text_value (customer phone/email OTP, Google auth) --
   the ObjectJSONParser is only the HTTP guarantee.
4. Owner wallet resolve-token str()-coerced a list token and
   crashed on a non-object body; its charge sibling and the
   shared-wallet resolve door (next42-C) already refuse cleanly.
Wallet OFF throughout; no money moves in these tests.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase
from django.utils import timezone

BAD = ["x"]


class _Session(dict):
    modified = False


def req(data, **kw):
    kw.setdefault("user", SimpleNamespace(id=1, pk=1, is_authenticated=True))
    kw.setdefault("query_params", {})
    kw.setdefault("tenant", None)
    kw.setdefault("headers", {})
    kw.setdefault("session", _Session())
    return SimpleNamespace(data=data, **kw)


class AnalyticsPiiBypassTests(TransactionTestCase):
    def _clean(self, **kw):
        from menu.views import AnalyticsEventInputSerializer

        data = {"event_type": "menu_view"}
        data.update(kw)
        s = AnalyticsEventInputSerializer(data=data)
        self.assertTrue(s.is_valid(), s.errors)
        return s.validated_data

    def test_path_phone_and_email_variants_redacted(self):
        for seg in (
            "06.12.34.56.78",          # dotted phone
            "(06)12345678",            # parenthesised phone
            "%2B212612345678",         # percent-encoded +phone
            "06%2012%2034%2056%2078",  # percent-encoded spaced phone
            "owner%40example.com",     # percent-encoded email
        ):
            with self.subTest(seg=seg):
                out = self._clean(path=f"/track/{seg}/done")
                self.assertNotIn(seg, out["path"])
                self.assertIn("/_/", out["path"])

    def test_path_hyphenated_token_redacted_slug_kept(self):
        out = self._clean(path="/reset/x9k2-abcdef1234567890-q7z9/done")
        self.assertIn("/_/", out["path"])
        # Ordinary long dish slug (short chunks) stays readable.
        out = self._clean(path="/menu/pizza-4-fromages-extra-large")
        self.assertEqual(out["path"], "/menu/pizza-4-fromages-extra-large")

    def test_metadata_dotted_phone_dropped(self):
        out = self._clean(metadata={"ref": "06.12.34.56.78",
                                    "action": "menu_view"})
        self.assertNotIn("ref", out.get("metadata") or {})
        self.assertEqual(out["metadata"].get("action"), "menu_view")

    def test_phone_shaped_slugs_dropped(self):
        out = self._clean(event_type="category_view",
                          category_slug="0612345678")
        self.assertEqual(out.get("category_slug") or "", "")
        out = self._clean(event_type="dish_view", dish_slug="0612345678")
        self.assertEqual(out.get("dish_slug") or "", "")
        out = self._clean(event_type="dish_view", dish_slug="pizza-4-fromages")
        self.assertEqual(out.get("dish_slug"), "pizza-4-fromages")


class MfaDirectCallAndReplayTests(TransactionTestCase):
    def assertBad(self, resp, code, status_code=400):
        self.assertEqual(resp.status_code, status_code, resp.data)
        self.assertEqual(resp.data.get("code"), code, resp.data)

    def _owner(self):
        return SimpleNamespace(
            id=5, pk=5, is_authenticated=True, role="tenant_owner",
            email="o@example.com", username="o",
            check_password=lambda pw: pw == "pw")

    def test_mfa_doors_direct_nonobject_body(self):
        from accounts import mfa_views

        user = self._owner()
        device = SimpleNamespace(confirmed=True, secret="JBSWY3DPEHPK3PXP")
        user.totp_device = device
        with patch.object(mfa_views, "_resolve_mfa_actor",
                          return_value=(user, False)), \
                patch.object(mfa_views, "_check_mfa_lockout",
                             return_value=False):
            resp = mfa_views.MFASetupView().post(req(BAD, user=user))
            self.assertBad(resp, "invalid_body")
            resp = mfa_views.MFAConfirmView().post(req(BAD, user=user))
            # confirmed device short-circuits 409 before body read is
            # also acceptable ordering; unconfirmed must refuse body.
            self.assertIn(resp.status_code, (400, 409), resp.data)
            device.confirmed = False
            resp = mfa_views.MFAConfirmView().post(req(BAD, user=user))
            self.assertBad(resp, "invalid_body")
            device.confirmed = True
            resp = mfa_views.MFADisableView().post(req(BAD, user=user))
            self.assertBad(resp, "invalid_body")

    def test_mfa_verify_direct_nonobject_body(self):
        from accounts import mfa_views

        user = self._owner()
        # Heavy47-D: a far-future pending ts now fails closed as
        # expired (never-expiring challenge); use a fresh stamp so
        # this pin still exercises the non-object body refusal.
        session = {"_mfa_pending_user_id": 5,
                   "_mfa_pending_ts": timezone.now().timestamp()}
        with patch.object(mfa_views.User.objects, "get",
                          return_value=user), \
                patch.object(mfa_views.UserTOTPDevice.objects, "filter") as f, \
                patch.object(mfa_views, "_check_mfa_lockout",
                             return_value=False):
            f.return_value.exists.return_value = True
            resp = mfa_views.MFAVerifyView().post(
                req(BAD, user=user, session=session))
        self.assertBad(resp, "invalid_body")

    def test_confirm_records_replay_and_clears_lockout(self):
        import pyotp

        from accounts import mfa_views

        user = self._owner()
        secret = pyotp.random_base32()
        device = MagicMock(confirmed=False, secret=secret)
        device.confirmed = False
        user.totp_device = device
        code = pyotp.TOTP(secret).now()
        with patch.object(mfa_views, "_resolve_mfa_actor",
                          return_value=(user, False)), \
                patch.object(mfa_views, "_check_mfa_lockout",
                             return_value=False), \
                patch.object(mfa_views, "_is_totp_replay",
                             return_value=False) as replay, \
                patch.object(mfa_views, "_record_totp_used") as record, \
                patch.object(mfa_views, "_clear_mfa_lockout") as clear:
            resp = mfa_views.MFAConfirmView().post(
                req({"code": code}, user=user))
        self.assertEqual(resp.status_code, 200, resp.data)
        replay.assert_called_once_with(user.pk, code)
        record.assert_called_once_with(user.pk, code)
        clear.assert_called_once_with(user.pk)

    def test_confirm_replay_refused_like_wrong_code(self):
        import pyotp

        from accounts import mfa_views

        user = self._owner()
        secret = pyotp.random_base32()
        device = MagicMock(secret=secret)
        device.confirmed = False
        user.totp_device = device
        code = pyotp.TOTP(secret).now()
        with patch.object(mfa_views, "_resolve_mfa_actor",
                          return_value=(user, False)), \
                patch.object(mfa_views, "_check_mfa_lockout",
                             return_value=False), \
                patch.object(mfa_views, "_is_totp_replay",
                             return_value=True), \
                patch.object(mfa_views, "_increment_mfa_failure",
                             return_value=1):
            resp = mfa_views.MFAConfirmView().post(
                req({"code": code}, user=user))
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertFalse(device.confirmed)

    def test_disable_replay_refused(self):
        import pyotp

        from accounts import mfa_views

        user = self._owner()
        secret = pyotp.random_base32()
        device = MagicMock(secret=secret)
        device.confirmed = True
        user.totp_device = device
        code = pyotp.TOTP(secret).now()
        with patch.object(mfa_views, "_check_mfa_lockout",
                          return_value=False), \
                patch.object(mfa_views, "_is_totp_replay",
                             return_value=True), \
                patch.object(mfa_views, "_increment_mfa_failure",
                             return_value=1):
            resp = mfa_views.MFADisableView().post(
                req({"code": code}, user=user))
        self.assertEqual(resp.status_code, 403, resp.data)
        device.delete.assert_not_called()


class OtpDirectCallTests(TransactionTestCase):
    def assertBad(self, resp, code):
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), code, resp.data)

    def test_otp_and_google_doors_direct_nonobject_body(self):
        from accounts.views import (
            CustomerEmailRequestView, CustomerEmailVerifyView,
            CustomerGoogleAuthView, CustomerPhoneRequestView,
            CustomerPhoneVerifyView)

        for view in (CustomerPhoneRequestView, CustomerPhoneVerifyView,
                     CustomerEmailRequestView, CustomerEmailVerifyView,
                     CustomerGoogleAuthView):
            with self.subTest(view=view.__name__):
                resp = view().post(req(BAD))
                self.assertBad(resp, "invalid_body")


class ResolveTokenLaneTests(TransactionTestCase):
    def assertBad(self, resp, code):
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), code, resp.data)

    def _post(self, data):
        from menu.views import OwnerWalletResolveTokenView

        tenant = SimpleNamespace(id=3, slug="resto")
        with patch("menu.views._can_edit_tenant_order", return_value=True), \
                patch("menu.views._staff_clocked_in", return_value=True):
            return OwnerWalletResolveTokenView().post(
                req(data, tenant=tenant))

    def test_resolve_token_nonobject_and_garbage_token(self):
        self.assertBad(self._post(BAD), "invalid_body")
        for token in (BAD, {"x": 1}, 42, True):
            with self.subTest(token=token):
                self.assertBad(self._post({"token": token}), "bad_token")

    def test_resolve_token_missing_still_missing(self):
        self.assertBad(self._post({}), "missing_token")
        self.assertBad(self._post({"token": "  "}), "missing_token")
