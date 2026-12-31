"""Kepoli next131 Track B: money/checkout/fingerprint.

Residual leads verified on base (Google tokeninfo lane):
sub/email shape at the _verify layer was unjudged -- only
sub truthiness was checked, so a non-text/padded/control/
overlong sub and a garbage or absent email (with
email_verified true) verified verbatim and were refused
only downstream. Plain sub/email identity now refuses at
_verify. Name-vs-given/family composition is a pinned
split (display name need not compose from given/family;
the garbage-name absent-lane next105/107/114 is kept) and
the hd-vs-email split (next109) stays pinned, re-pinned
here, not belted. Wallet OFF.
"""
import json
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

BASE = {"sub": "1234567890", "email": "user@example.com",
        "aud": "cid", "email_verified": "true"}


def _urlopen_returning(payload):
    raw = json.dumps(payload).encode()
    response = MagicMock()
    response.read.return_value = raw
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=response)
    ctx.__exit__ = MagicMock(return_value=False)
    return MagicMock(return_value=ctx)


class Next131BSubEmailShapeTests(SimpleTestCase):
    def _verify(self, extra=None, drop=(), client_id="cid"):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **(extra or {}))
        for key in drop:
            payload.pop(key, None)
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id=client_id)

    def test_garbage_sub_refused(self):
        for value in (
                "", None, 1234567890, True, ["123"], {"s": 1},
                " 1234567890", "1234567890 ", "1234 567890",
                "1234\x00567890", "1234\u202e567890",
                "1234\u200b567890", "sub/123", "sub@123",
                "sub+123", "sub=123", "s" * 201,
        ):
            with self.subTest(sub=repr(value)[:32]):
                self.assertIsNone(
                    self._verify({"sub": value}))
        self.assertIsNone(self._verify(drop=("sub",)))

    def test_garbage_or_absent_email_refused(self):
        for value in (
                "", None, 123, True, ["user@example.com"],
                " user@example.com", "user@example.com ",
                "notanemail", "a@@example.com",
                "@example.com", "user@", "user@example",
                "user@.example.com", "user@example.com.",
                "user@example..com", "us er@example.com",
                ".user@example.com", "user.@example.com",
                "us..er@example.com", "user@-example.com",
                "user@example-.com", "user@example.c",
                "user@example.123", "user@[127.0.0.1]",
                "user\x00@example.com",
                "user\u202e@example.com",
                "u" * 65 + "@example.com",
                "user@" + "a" * 250 + ".com",
        ):
            with self.subTest(email=repr(value)[:40]):
                self.assertIsNone(
                    self._verify({"email": value}))
        # email_verified true with no email is incoherent.
        self.assertIsNone(self._verify(drop=("email",)))

    def test_sound_sub_email_kept(self):
        for extra in (
                {},
                {"sub": "123"},
                {"sub": "google-sub_1.2"},
                {"email": "User.Name+tag@Example.co.ma"},
                {"email": "new@google.com"},
        ):
            with self.subTest(extra=extra):
                self.assertIsNotNone(self._verify(extra))

    def test_name_composition_and_hd_pins_kept(self):
        # Display name need not compose from given/family
        # (pinned split); garbage name reads absent
        # downstream (next105/107/114), still verifies.
        for extra in (
                {"name": "Karim B.", "given_name": "Karim",
                 "family_name": "Ben Ammar"},
                {"name": "Ben Ammar Karim",
                 "given_name": "Karim",
                 "family_name": "Ben Ammar"},
                {"name": "Karim Middle Ben Ammar",
                 "given_name": "Karim",
                 "middle_name": "Middle",
                 "family_name": "Ben Ammar"},
                {"name": "Karim", "given_name": "Karim",
                 "family_name": "Ben Ammar"},
                {"name": "x" * 200},
                {"name": 123},
                {"given_name": "Karim",
                 "family_name": "Ben Ammar"},
                # hd-vs-email pinned split (next109).
                {"hd": "sub.example.co.ma"},
        ):
            with self.subTest(extra=str(extra)[:48]):
                self.assertIsNotNone(self._verify(extra))
        # Empty client_id any-audience lane kept.
        self.assertIsNotNone(self._verify(
            {"aud": "any-client"}, client_id=""))
