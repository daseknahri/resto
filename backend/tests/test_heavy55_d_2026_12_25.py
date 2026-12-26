"""Kepoli heavy55 Track D security proof (25 Dec 2026).

Fresh gaps, not repeating heavy54-D: (1) sigma/final-sigma, pi,
Cyrillic-pe, Armenian-seh, long-s, thorn, wynn, eng, insular-s
and emoji-letter (negative-squared/circled, regional-indicator)
secret-key respellings dodged every key judge (heavy54-D named
sigma/pi/pe/seh as ambiguous residuals -- pi/pe/wynn now join
the variant readings, the rest fold singly); (2) heavy54-D
refused layered staff+customer sessions at the customer auth
class + sockets, but hand-rolled session readers (ride driver
doors, driver own-doc mint, customer session-me) still
authenticated the layered session, and session-me returned a
SUSPENDED customer's PII; (3) _staff_session_conflict judged
only request.user, so a stale _auth_user_id with no hydrated
staff user layered a customer login onto it; (4) private-media
storage_path_from_url recognised only the literal prefix, so
resolved spellings (uploads//private, ./, UPLOADS/PRIVATE,
unicode slash, fullwidth, zero-width segment) were not our
file for delete-on-replace / mint / revocation equality, and
the segment judge itself missed fullwidth/zero-width segments.
Pre-hijack session-epoch: design carried, not faked. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase, TestCase

RESPELLED_KEYS = (
    "pa\u03c3\u03c3word", "\u03c3ecret", "se\u03c3sion",
    "pa\u03c2\u03c2word",
    "\u03c0in", "\u03c0assword", "pho\u03c0e", "user\u03c0ame",
    "\u043fassword", "pho\u043fe", "\u043fin", "user\u043fame",
    "\u041fassword",
    "pa\u057d\u057dword", "\u057decret", "\u057de\u057d\u057dion",
    "pa\u017f\u017fword", "\u017fecret",
    "\u00feassword", "\u00fehone",
    "pass\u01bford", "\u01bfhone",
    "pho\u014be", "pi\u014b", "user\u014bame",
    "\ua785ecret", "pa\ua785\ua785word",
    "\U0001f17fassword", "\U0001f15fassword",
    "\U0001f1f5assword", "\U0001f1f9oken",
    "\U0001f170pi_key",
)
BENIGN_KEYS = ("status", "lang", "duration_ms", "campaign",
               "\u03c3tatus", "\u03c0lan", "\u057dtatus")


class RespelledKeyTests(SimpleTestCase):
    def test_respelled_keys_judged_everywhere(self):
        from config.logging_utils import _is_sensitive_query_key
        from config.sentry import _is_sensitive_key
        from sales.redaction import redact_tokens_in

        for key in RESPELLED_KEYS:
            with self.subTest(key=key):
                self.assertTrue(_is_sensitive_query_key(key))
                self.assertTrue(_is_sensitive_key(key))
                out = redact_tokens_in({key: "hunter2secret"})
                self.assertNotIn("hunter2secret",
                                 str(out.values()))
        for key in BENIGN_KEYS:
            with self.subTest(key=key):
                self.assertFalse(_is_sensitive_query_key(key))
                self.assertFalse(_is_sensitive_key(key))

    def test_respelled_assignments_scrubbed(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        cases = (
            "\u03c3ecret=hunter2secret",
            "\u057decret=hunter2secret",
            "\U0001f17fassword=hunter2secret",
            "\U0001f1f5assword=hunter2secret",
            "pa\u017f\u017fword: hunter2secret",
            "pho\u043fe=+212612345678",
            "<\u03c3ecret>hunter2secret</\u03c3ecret>",
            "\u03c0in is 123456",
        )
        for text in cases:
            with self.subTest(text=text):
                self.assertNotIn("hunter2secret", _scrub_text(text))
                self.assertNotIn("hunter2secret",
                                 redact_tokens(text))
                self.assertNotIn("612345678", _scrub_text(text))
                self.assertNotIn("123456", _scrub_text(text))
        self.assertIn("status is green",
                      _scrub_text("status is green"))

    def test_respelled_og_params_dropped(self):
        from accounts.og_views import OGView

        req = RequestFactory().get(
            "/api/og/",
            {"path": "/order/chez-hassan?pa\u03c3\u03c3word"
                     "=ZZZ111secret&\U0001f17fassword"
                     "=ZZZ222secret&lang=fr"},
            HTTP_HOST="example.com")
        with patch("accounts.og_views.cache") as mock_cache:
            mock_cache.get.return_value = None
            mock_cache.set = MagicMock()
            body = OGView.as_view()(req).content.decode()
        self.assertNotIn("ZZZ111", body)
        self.assertNotIn("ZZZ222", body)
        self.assertIn("lang=fr", body)


class LayeredHandReaderTests(TestCase):
    def _customer(self, **kw):
        from accounts.models import Customer

        kw.setdefault("phone", "+212600955001")
        kw.setdefault("phone_verified", True)
        return Customer.objects.create(**kw)

    def test_session_customer_id_helper_fail_closed(self):
        from accounts.authentication import session_customer_id

        self.assertEqual(session_customer_id({"customer_id": 7}), 7)
        self.assertIsNone(session_customer_id(
            {"customer_id": 7, "_auth_user_id": "3"}))
        self.assertIsNone(session_customer_id(
            {"customer_id": 7, "_auth_user_id": 3}))
        self.assertIsNone(session_customer_id(
            {"customer_id": True}))
        self.assertIsNone(session_customer_id(None))
        self.assertIsNone(session_customer_id({}))

        class Boom(dict):
            def get(self, *a):
                raise RuntimeError("boom")

        self.assertIsNone(session_customer_id(Boom()))

    def test_ride_driver_door_refuses_layered(self):
        from accounts.ride_views import _get_driver

        cust = self._customer(is_driver=True, driver_approved=True)
        for session, ok in (
                ({"customer_id": cust.id}, True),
                ({"customer_id": cust.id, "_auth_user_id": "3"},
                 False)):
            with self.subTest(session=session):
                req = SimpleNamespace(session=session, method="GET",
                                      COOKIES={})
                driver, err = _get_driver(req)
                if ok:
                    # Plain session passes the identity door; the
                    # work gate (online/papers) may still 403.
                    self.assertTrue(
                        driver is not None
                        or err.status_code != 401)
                else:
                    self.assertIsNone(driver)
                    self.assertEqual(err.status_code, 401)

    def test_session_me_layered_and_suspended_return_none(self):
        from accounts.views import CustomerSessionView

        cust = self._customer(email="alice@example.com")
        view = CustomerSessionView()
        for session in ({"customer_id": cust.id,
                         "_auth_user_id": "3"},):
            req = SimpleNamespace(session=dict(session), COOKIES={}, method="GET", META={})
            resp = view.get(req)
            self.assertIsNone(resp.data["customer"])
        # Plain session still returns the customer.
        req = SimpleNamespace(session={"customer_id": cust.id},
                              COOKIES={}, method="GET", META={})
        resp = view.get(req)
        self.assertIsNotNone(resp.data["customer"])
        # Suspended: no PII through session-me.
        cust.is_suspended = True
        cust.save(update_fields=["is_suspended"])
        req = SimpleNamespace(session={"customer_id": cust.id},
                              COOKIES={}, method="GET", META={})
        resp = view.get(req)
        self.assertIsNone(resp.data["customer"])


class StaffConflictRawSessionTests(SimpleTestCase):
    def test_stale_auth_user_id_conflicts_without_hydrated_user(self):
        from accounts.views import _staff_session_conflict

        anon = SimpleNamespace(is_authenticated=False)
        for session, conflict in (
                ({"_auth_user_id": "3"}, True),
                ({"_auth_user_id": 3}, True),
                ({"_auth_user_id": ""}, False),
                ({"_auth_user_id": None}, False),
                ({}, False)):
            with self.subTest(session=session):
                req = SimpleNamespace(user=anon, session=session)
                result = _staff_session_conflict(req)
                self.assertEqual(result is not None, conflict)
                if conflict:
                    self.assertEqual(result.status_code, 403)
        # Hydrated staff still conflicts (pinned behaviour).
        staff = SimpleNamespace(is_authenticated=True)
        req = SimpleNamespace(user=staff, session={})
        self.assertIsNotNone(_staff_session_conflict(req))


class PrivateMediaStoragePathTests(SimpleTestCase):
    def test_resolved_spellings_recognised_canonically(self):
        from accounts.private_media import (
            is_private_media_path, storage_path_from_url)

        cases = (
            "/media/uploads/private/x.jpg",
            "/media/uploads//private//x.jpg",
            "/media/uploads/./private/x.jpg",
            "/media/public/../uploads/private/x.jpg",
            "/media/UPLOADS/PRIVATE/x.jpg",
            "/media/uploads\\private\\x.jpg",
            "/media/uploads\uff0fprivate\uff0fx.jpg",
            "/media/\uff55\uff50\uff4c\uff4f\uff41\uff44\uff53"
            "/private/x.jpg",
            "/media/uploads/pri\u200bvate/x.jpg",
            "/media/uploads/private./x.jpg",
            "https://cdn.example.com/media/uploads/driver-docs"
            "/y.png",
            "/media/uploads%2fprivate%2fx.jpg",
            "/media/uploads%252fprivate%252fx.jpg",
        )
        for url in cases:
            with self.subTest(url=url):
                rel = storage_path_from_url(url)
                self.assertIsNotNone(rel)
                self.assertTrue(
                    rel.startswith(("uploads/private/",
                                    "uploads/driver-docs/")))
                self.assertTrue(is_private_media_path(rel))
        # Segment judge itself: fullwidth / zero-width segments.
        self.assertTrue(is_private_media_path(
            "\uff55\uff50\uff4c\uff4f\uff41\uff44\uff53"
            "/private/x.jpg"))
        self.assertTrue(is_private_media_path(
            "uploads/pri\u200bvate/x.jpg"))

    def test_public_and_traversal_stay_none(self):
        from accounts.private_media import storage_path_from_url

        for url in ("/media/uploads/public/x.jpg",
                    "/media/uploads/private/../public/x.jpg",
                    "/media/uploads/privatex/x.jpg",
                    "https://cdn.example.com/x.jpg",
                    "", None):
            with self.subTest(url=url):
                self.assertIsNone(storage_path_from_url(url))
