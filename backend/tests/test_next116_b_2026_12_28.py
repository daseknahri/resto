"""Kepoli next116 Track B: money/checkout/fingerprint.

Fresh sibling verified on base: Google tokeninfo picture
scheme/host judged (next113), but the picture path/query
shape was never judged -- a garbage percent escape ("%zz"),
an encoded or literal traversal ("../", "%2e%2e"), or a
literal/encoded control character verified. Present picture
claims now judge exact path shape: every "%" is a hex
escape, no decoded control characters, no "." / ".." path
segment. Absent claims and the name absent-lane keep their
pinned shapes. Wallet OFF.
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


class Next116BGooglePicturePathShapeTests(SimpleTestCase):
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

    def test_garbage_picture_path_refused(self):
        host = "https://lh3.googleusercontent.com"
        for picture in (
                host + "/a/%zz",
                host + "/a/x%2",
                host + "/a/x?sz=%zz",
                host + "/../secret",
                host + "/a/./x",
                host + "/a/%2e%2e/secret",
                host + "/a/%2E%2E%2Fsecret",
                host + "/a/x%0a",
                host + "/a/x%00",
                host + "/a/x\x00y",
                host + "/a/x\x7fy",
        ):
            with self.subTest(picture=repr(picture)[:50]):
                self.assertIsNone(
                    self._verify(self._valid(picture=picture)))

    def test_exact_picture_and_absent_lanes_pass(self):
        for over in (
                {},
                {"picture": PIC},
                {"picture": "https://lh6.googleusercontent.com/a/"
                            "default-user=s96-c"},
                {"picture": "https://lh3.googleusercontent.com/a/"
                            "x%20y=s96-c?sz=96"},
                {"picture": "https://lh3.googleusercontent.com/a/"
                            "caf%C3%A9=s96-c"},
                {"picture": PIC, "name": "New User"},
        ):
            with self.subTest(over=over):
                payload = self._valid(**over)
                self.assertEqual(self._verify(payload), payload)
