"""Kepoli next118 Track B: money/checkout/fingerprint.

Fresh sibling verified on base: Google tokeninfo picture
path shape judged (next116) and given/family name shape
judged (next114), but a literal or encoded C1 control
character (\\x80-\\x9f, %c2%80/%c2%85/%c2%9f -- the
settings-import image_url rule next117) in picture or
given_name/family_name verified. Present picture/name
claims now refuse DEL/C1 controls literal or decoded;
sound picture, non-ASCII names and absent claims keep
their pinned shapes. Wallet OFF.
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


class Next118BGoogleC1ControlTests(SimpleTestCase):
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

    def test_c1_control_picture_and_names_refused(self):
        for over in (
                {"picture": "https://lh3.googleusercontent.com/a/x\x80y"},
                {"picture": "https://lh3.googleusercontent.com/a/x\x9fy"},
                {"picture": "https://lh3.googleusercontent.com/a/x%c2%80y"},
                {"picture": "https://lh3.googleusercontent.com/a/x%c2%85y"},
                {"picture": "https://lh3.googleusercontent.com/a/x%c2%9fy"},
                {"given_name": "A\x80mine"},
                {"given_name": "A\x85mine"},
                {"family_name": "Ben\x9fali"},
                {"family_name": "Ben\x80ali"},
        ):
            with self.subTest(over=repr(over)):
                self.assertIsNone(self._verify(self._valid(**over)))

    def test_sound_picture_names_and_absent_lanes_pass(self):
        for over in (
                {},
                {"picture": PIC},
                {"picture": "https://lh3.googleusercontent.com/a/"
                            "caf%C3%A9=s96-c"},
                {"given_name": "Amine", "family_name": "Benali"},
                {"given_name": "Léa", "family_name": "Müller"},
                {"picture": PIC, "given_name": "Léa"},
        ):
            with self.subTest(over=repr(over)):
                payload = self._valid(**over)
                self.assertEqual(self._verify(payload), payload)
