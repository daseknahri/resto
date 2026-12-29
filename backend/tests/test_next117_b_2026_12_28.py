"""Kepoli next117 Track B: money/checkout/fingerprint.

Fresh sibling verified on base: Google tokeninfo hd and
picture hosts judged for dotted-host shape (next109/113)
and picture path shape (next116), but a fake punycode
label in either host (xn--a, xn--abc, xn---a -- not real
IDNA punycode, the settings-import domain rule next112/
113) verified. Present hd/picture hosts now refuse an
xn-- label that does not IDNA-decode to non-ASCII text
and round-trip; sound punycode, sound picture and absent
claims keep their pinned shapes. Wallet OFF.
"""
import json
import time
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from accounts.views import _verify_google_token

CID = "test-client-id.apps.googleusercontent.com"
PIC = ("https://lh3.googleusercontent.com/a/"
       "ACg8ocJ1234567890abcdef=s96-c")


def _urlopen_returning(raw):
    response = MagicMock()
    response.read.return_value = (
        raw if isinstance(raw, bytes) else json.dumps(raw).encode())
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=response)
    ctx.__exit__ = MagicMock(return_value=False)
    return MagicMock(return_value=ctx)


class Next117BGoogleFakePunycodeHostTests(SimpleTestCase):
    def _verify(self, payload):
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token("valid-token", CID)

    def _valid(self, **over):
        now = int(time.time())
        payload = {
            "sub": "1234567890", "aud": CID,
            "email": "new@google.com", "email_verified": "true",
            "iss": "https://accounts.google.com",
            "exp": str(now + 3600), "iat": str(now - 60),
        }
        payload.update(over)
        return payload

    def test_fake_punycode_hd_and_picture_host_refused(self):
        for over in (
                {"hd": "xn--a.example.com"},
                {"hd": "xn--abc.example.com"},
                {"hd": "xn---a.example.com"},
                {"hd": "example.xn--a1"},
                {"picture": "https://xn--a.googleusercontent.com/a/x"},
                {"picture": "https://lh3.xn--abc.com/a/x"},
                {"picture": "https://xn---a.example.com/a/x"},
                {"picture": "https://example.xn--a1/a/x"},
        ):
            with self.subTest(over=over):
                self.assertIsNone(self._verify(self._valid(**over)))

    def test_sound_punycode_and_absent_lanes_pass(self):
        for over in (
                {},
                {"hd": "example.com"},
                {"hd": "xn--bcher-kva.example.com"},
                {"picture": PIC},
                {"picture": "https://xn--bcher-kva.example.com/a/"
                            "x=s96-c"},
                {"hd": "xn--bcher-kva.example.com", "picture": PIC},
        ):
            with self.subTest(over=over):
                payload = self._valid(**over)
                self.assertEqual(self._verify(payload), payload)
