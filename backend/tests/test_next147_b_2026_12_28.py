"""Kepoli next147 Track B: money/checkout/fingerprint.

Fresh-eyes lead verified on base (Google tokeninfo lane):
picture vs profile/website distinctness folds empty
path/query/params, query order/duplicates/bare values and
percent-escapes before the sort (next143-146), but never
the query plus-space spelling -- ?q=a+b and ?q=a%20b are
the identical decoded query value, so the same URL
respelled that way served as both picture (image) and
profile/website (page), a collapsed fingerprint. A
literal query plus folds to %20 before the sort/dedupe
now; a literal plus in the PATH stays a plus (distinct
from %20 there), an encoded plus (%2B) stays distinct
from a space, a real differing query stays distinct and
profile == website stays pinned sound even respelled.
Pinned splits re-pinned. Wallet OFF.
"""
import json
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

BASE = {"sub": "1234567890", "email": "user@example.com",
        "aud": "cid", "email_verified": "true"}
_PIC = "https://cdn.example.com/avatar.png"
_PAGE = "https://example.com/karim"


def _urlopen_returning(payload):
    raw = json.dumps(payload).encode()
    response = MagicMock()
    response.read.return_value = raw
    ctx = MagicMock()
    ctx.__enter__ = MagicMock(return_value=response)
    ctx.__exit__ = MagicMock(return_value=False)
    return MagicMock(return_value=ctx)


class Next147BPictureUrlPlusSpaceTests(SimpleTestCase):
    def _verify(self, extra=None, client_id="cid"):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **(extra or {}))
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id=client_id)

    def test_plus_space_respelled_picture_page_refuses(self):
        for extra in (
                {"picture": _PAGE + "?q=a+b",
                 "profile": _PAGE + "?q=a%20b"},
                {"picture": _PAGE + "?q=a%20b",
                 "website": _PAGE + "?q=a+b"},
                # Duplicate only after the plus fold.
                {"picture": _PAGE + "?q=a+b&q=a%20b",
                 "profile": _PAGE + "?q=a+b"},
                # Plus in the parameter name.
                {"picture": _PAGE + "?a+b=1",
                 "profile": _PAGE + "?a%20b=1"},
                # Bare parameter, plus-spelled.
                {"picture": _PAGE + "?a+b",
                 "website": _PAGE + "?a%20b="}):
            with self.subTest(extra=extra):
                self.assertIsNone(self._verify(extra))

    def test_sound_urls_and_pins_kept(self):
        for extra in (
                {},
                {"picture": _PIC, "profile": _PAGE},
                # Encoded plus is a literal plus, not a
                # space: stays distinct from ?q=a+b.
                {"picture": _PAGE + "?q=a%2Bb",
                 "profile": _PAGE + "?q=a+b"},
                # A real differing query stays distinct.
                {"picture": _PAGE + "?q=a+b",
                 "profile": _PAGE + "?q=a+c"},
                # Path plus is a literal plus, distinct
                # from a path %20.
                {"picture": "https://example.com/a+b",
                 "profile": "https://example.com/a%20b"},
                # profile == website pinned sound, even
                # plus-respelled.
                {"picture": _PIC,
                 "profile": _PAGE + "?q=a+b",
                 "website": _PAGE + "?q=a%20b"},
                # aud == azp pinned sound.
                {"azp": "cid"},
                # Username may be the email (pin).
                {"preferred_username":
                 "user@example.com"}):
            with self.subTest(extra=extra):
                self.assertIsNotNone(self._verify(extra))
