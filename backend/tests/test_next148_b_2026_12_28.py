"""Kepoli next148 Track B: money/checkout/fingerprint.

Fresh-eyes lead verified on base (Google tokeninfo lane):
picture vs profile/website distinctness folds empty
path/query/params, query order/duplicates/bare values,
percent-escapes before the sort and the query plus-space
spelling (next143-147), but the escape fold covers
unreserved characters only -- a percent-encoded reserved
character in the query value (?a=b%3Dc, ?a=x%3By,
?a=x%2Fy) decodes to the identical value as the literal
spelling (?a=b=c, ?a=x;y, ?a=x/y), so the same URL
respelled that way served as both picture (image) and
profile/website (page), a collapsed fingerprint. Query
escapes for reserved characters that carry no query
structure fold to the literal now; the structural
escapes (%26 &, %3D in a name, %2B +) stay encoded, a
real differing query stays distinct and profile ==
website stays pinned sound even respelled. Pinned splits
re-pinned. Wallet OFF.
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


class Next148BPictureUrlReservedEscapeTests(
        SimpleTestCase):
    def _verify(self, extra=None, client_id="cid"):
        from accounts.views import _verify_google_token

        payload = dict(BASE, **(extra or {}))
        with patch("urllib.request.urlopen",
                   _urlopen_returning(payload)):
            return _verify_google_token(
                "cred", client_id=client_id)

    def test_reserved_escape_respelled_refuses(self):
        for extra in (
                {"picture": _PAGE + "?a=b=c",
                 "profile": _PAGE + "?a=b%3Dc"},
                {"picture": _PAGE + "?a=x;y",
                 "website": _PAGE + "?a=x%3By"},
                {"picture": _PAGE + "?a=x/y",
                 "profile": _PAGE + "?a=x%2Fy"},
                {"picture": _PAGE + "?a=x:y@z",
                 "profile": _PAGE + "?a=x%3Ay%40z"},
                # Duplicate only after the fold.
                {"picture": _PAGE + "?a=b=c&a=b%3Dc",
                 "profile": _PAGE + "?a=b=c"}):
            with self.subTest(extra=extra):
                self.assertIsNone(self._verify(extra))

    def test_sound_urls_and_pins_kept(self):
        for extra in (
                {},
                {"picture": _PIC, "profile": _PAGE},
                # Structural escape: %26 is a literal &
                # inside the value, never a separator.
                {"picture": _PAGE + "?a=x%26y",
                 "profile": _PAGE + "?a=x&y="},
                # %3D in a parameter NAME is a different
                # parameter than a value-side =.
                {"picture": _PAGE + "?a%3Db=c",
                 "profile": _PAGE + "?a=b=c"},
                # Encoded plus stays a literal plus.
                {"picture": _PAGE + "?q=a%2Bb",
                 "profile": _PAGE + "?q=a+b"},
                # A real differing query stays distinct.
                {"picture": _PAGE + "?a=b=c",
                 "profile": _PAGE + "?a=b=d"},
                # Path reserved escape stays distinct
                # from the literal path character.
                {"picture": "https://example.com/a%2Fb",
                 "profile": "https://example.com/a/b"},
                # profile == website pinned sound, even
                # reserved-escape respelled.
                {"picture": _PIC,
                 "profile": _PAGE + "?a=b=c",
                 "website": _PAGE + "?a=b%3Dc"},
                # aud == azp pinned sound.
                {"azp": "cid"},
                # Username may be the email (pin).
                {"preferred_username":
                 "user@example.com"}):
            with self.subTest(extra=extra):
                self.assertIsNotNone(self._verify(extra))
