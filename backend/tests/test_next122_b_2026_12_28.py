"""Kepoli next122 Track B: money/checkout/fingerprint.

Fresh family verified on base (next121 residual lead): the
accounts/views identity belts refuse C0/DEL/C1 + invisible
bidi/format controls, but the accounts serializer / MFA /
ride / push text lanes never had that belt -- a control or
invisible character in a login/reset identifier or an
activation/reset token ran the lookup verbatim, in an MFA
code/backup_code counted toward the lockout, in ride
recipient/address/override/force-resolve text stored or
audit-logged verbatim (force-resolve reason also truncated
at 300), and in a push endpoint/key stored a distinct
subscription no sender recognises. They now refuse/read
absent like the sibling belts, before lookup, lockout
count, row creation or audit. Password lanes untouched;
ZWNJ/ZWJ + LRM/RLM/ALM marks and exact non-ASCII stay
allowed. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TransactionTestCase

BAD = ("\x00", "\x1f", "\x7f", "\x85", "\u202e", "\u2066",
       "\u200b", "\u2028", "\ufeff")


class Next122BSerializerBeltTests(SimpleTestCase):
    def test_bad_login_identifier_refused_before_lookup(self):
        from accounts.serializers import LoginSerializer

        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                with patch("accounts.serializers.User") as user_cls:
                    ser = LoginSerializer(data={
                        "identifier": "karim" + bad + "x",
                        "password": "whatever-pass"})
                    self.assertFalse(ser.is_valid())
                    user_cls.objects.filter.assert_not_called()

    def test_sound_login_identifier_still_looked_up(self):
        from accounts.serializers import LoginSerializer

        user = SimpleNamespace(
            pk=7, is_active=True, tenant_id=None,
            check_password=lambda pw: True)
        for ident in ("karim", "مطعم\u200f", "ka\u200drim"):
            with self.subTest(ident=repr(ident)):
                with patch("accounts.serializers.User") as user_cls, \
                        patch("django.core.cache.cache"):
                    chain = user_cls.objects.filter.return_value
                    chain.order_by.return_value.first.return_value = user
                    ser = LoginSerializer(data={
                        "identifier": ident,
                        "password": "whatever-pass"})
                    self.assertTrue(ser.is_valid(), ser.errors)

    def test_bad_reset_identifier_reads_no_user(self):
        from accounts.serializers import (
            PasswordResetRequestSerializer)

        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                with patch("accounts.serializers.User") as user_cls:
                    ser = PasswordResetRequestSerializer(data={
                        "identifier": "karim" + bad + "x"})
                    # NUL already refuses at the DRF field lane;
                    # every other bad char reads no user.
                    if ser.is_valid():
                        self.assertIsNone(
                            ser.validated_data["user"])
                    user_cls.objects.filter.assert_not_called()

    def test_bad_tokens_refused_before_lookup(self):
        from accounts.serializers import (
            ActivationSerializer, PasswordResetConfirmSerializer)

        for cls, target in (
                (ActivationSerializer,
                 "accounts.serializers.ActivationToken"),
                (PasswordResetConfirmSerializer,
                 "accounts.serializers.PasswordResetToken")):
            for bad in BAD:
                with self.subTest(cls=cls.__name__, bad=repr(bad)):
                    with patch(target) as token_cls:
                        ser = cls(data={
                            "token": "abc" + bad + "def",
                            "password": "long-enough-pass"})
                        self.assertFalse(ser.is_valid())
                        token_cls.objects.select_related \
                            .assert_not_called()


class Next122BMfaCodeBeltTests(SimpleTestCase):
    def _confirm(self, code):
        from accounts import mfa_views

        user = SimpleNamespace(pk=7, role="tenant_owner")
        user.totp_device = SimpleNamespace(
            confirmed=False, secret="JBSWY3DPEHPK3PXP")
        request = SimpleNamespace(
            data={"code": code}, session={}, user=user)
        with patch.object(mfa_views, "_resolve_mfa_actor",
                          return_value=(user, False)), \
                patch.object(mfa_views, "_is_enrollment_role",
                             return_value=True), \
                patch.object(mfa_views, "_check_mfa_lockout",
                             return_value=False), \
                patch.object(mfa_views,
                             "_increment_mfa_failure") as incr:
            resp = mfa_views.MFAConfirmView().post(request)
        return resp, incr

    def test_bad_mfa_code_not_counted_toward_lockout(self):
        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                resp, incr = self._confirm("123" + bad + "456")
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(resp.data["detail"],
                                 "code is required.")
                incr.assert_not_called()

    def test_plain_wrong_mfa_code_still_counted(self):
        resp, incr = self._confirm("000000")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Invalid", resp.data["detail"])
        incr.assert_called_once()


class Next122BRideTextBeltTests(TransactionTestCase):
    def _create(self, **over):
        from accounts import ride_views

        data = {
            "kind": "package",
            "pickup_lat": 35.78, "pickup_lng": -5.81,
            "dropoff_lat": 35.79, "dropoff_lng": -5.80,
            "payment_method": "cash",
            "recipient_name": "Karim",
            "recipient_phone": "0612345678",
            "package_note": "Fragile",
            "pickup_address": "Rue 1",
            "dropoff_address": "Rue 2",
        }
        data.update(over)
        rider = SimpleNamespace(id=7, wallet_balance="0")
        request = SimpleNamespace(data=data, user=rider)
        ride = SimpleNamespace(id=9)
        with patch.object(ride_views, "_vertical_gate",
                          return_value=None), \
                patch.object(ride_views, "Customer") as cust, \
                patch.object(ride_views, "RideRequest") as rr, \
                patch.object(ride_views, "_serialize_ride",
                             return_value={"id": 9}), \
                patch("accounts.ride_service.estimate_ride",
                      return_value={"fare": "20.00",
                                    "distance_km": "1.0"}), \
                patch.object(ride_views,
                             "push_new_ride_to_drivers"), \
                patch("accounts.push.push_recipient_track_sms"):
            cust.objects.select_for_update.return_value \
                .filter.return_value.first.return_value = None
            rr.objects.filter.return_value.exclude.return_value \
                .exists.return_value = False
            rr.objects.filter.return_value.count.return_value = 0
            rr.objects.create.return_value = ride
            rr.TERMINAL_STATUSES = frozenset()
            rr.Status.SCHEDULED = "scheduled"
            rr.Kind.RIDE = "ride"
            rr.Kind.PACKAGE = "package"
            resp = ride_views.RideCreateView().post(request)
        return resp, rr

    def test_bad_ride_text_refused_before_create(self):
        for field in ("recipient_name", "package_note",
                      "pickup_address", "dropoff_address"):
            for bad in BAD:
                with self.subTest(field=field, bad=repr(bad)):
                    resp, rr = self._create(
                        **{field: "Rue" + bad + "Karim"})
                    self.assertEqual(resp.status_code, 400)
                    self.assertEqual(resp.data["code"],
                                     f"bad_{field}")
                    rr.objects.create.assert_not_called()

    def test_sound_ride_text_still_creates(self):
        resp, rr = self._create(
            recipient_name="مطعم\u200f",
            package_note="Fragile\u200d svp")
        self.assertEqual(resp.status_code, 201)
        rr.objects.create.assert_called_once()

    def test_bad_driver_override_reason_refused(self):
        from accounts import ride_views

        for key in ("gps_override_reason", "override_reason"):
            for bad in BAD:
                with self.subTest(key=key, bad=repr(bad)):
                    request = SimpleNamespace(
                        data={key: "gps" + bad + "off"},
                        session={})
                    with patch.object(ride_views, "_vertical_gate",
                                      return_value=None):
                        resp = ride_views.DriverRideStatusView() \
                            .post(request, 9)
                    self.assertEqual(resp.status_code, 400)
                    self.assertEqual(resp.data["code"],
                                     f"bad_{key}")

    def test_bad_or_overlong_force_resolve_reason_refused(self):
        from accounts import ride_views

        reasons = ["stuck" + bad + "trip" for bad in BAD]
        reasons.append("x" * 301)
        for reason in reasons:
            with self.subTest(reason=repr(reason[:20])):
                request = SimpleNamespace(data={
                    "action": "cancel", "reason": reason})
                with patch.object(ride_views,
                                  "RideRequest") as rr:
                    resp = ride_views.AdminRideForceResolveView() \
                        .post(request, 9)
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(resp.data["code"], "bad_reason")
                rr.objects.select_for_update.assert_not_called()


class Next122BPushSubscriptionBeltTests(SimpleTestCase):
    def test_bad_push_subscription_refused(self):
        from menu.push import validate_push_subscription

        good = ("https://fcm.googleapis.com/fcm/send/abc",
                "BNcRdreALRFXTkOOUHK1EtK2wtaz5Ry4YfYCA_0QTp",
                "tBHItJI5svbpez7KI4CCXg")
        self.assertEqual(validate_push_subscription(*good), good)
        for idx in range(3):
            for bad in BAD:
                with self.subTest(idx=idx, bad=repr(bad)):
                    parts = list(good)
                    parts[idx] = parts[idx][:8] + bad + parts[idx][8:]
                    self.assertIsNone(
                        validate_push_subscription(*parts))
