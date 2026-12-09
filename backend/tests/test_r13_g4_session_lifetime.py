"""R13-G4 (L-8): AbsoluteSessionLifetimeMiddleware — absolute cap on the sliding session.

SimpleTestCase + a fake dict session (no DB): the middleware stamps a fresh
authenticated session, flushes one older than the absolute timeout, and leaves
young and anonymous sessions alone.
"""
from datetime import timedelta
from unittest.mock import MagicMock

from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.utils import timezone

from config.middleware import AbsoluteSessionLifetimeMiddleware


class _FakeSession(dict):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.flushed = False

    def flush(self):
        self.flushed = True
        self.clear()


def _user(authenticated=True):
    user = MagicMock()
    user.is_authenticated = authenticated
    return user


class AbsoluteSessionLifetimeMiddlewareTests(SimpleTestCase):
    def _run(self, user, session):
        middleware = AbsoluteSessionLifetimeMiddleware(
            get_response=lambda req: "OK"
        )
        req = RequestFactory().get("/")
        req.user = user
        req.session = session
        return req, middleware(req)

    def test_fresh_authenticated_session_gets_stamp(self):
        session = _FakeSession()
        req, resp = self._run(_user(), session)
        self.assertEqual(resp, "OK")
        self.assertIn("_session_started_at", session)
        self.assertFalse(session.flushed)
        self.assertTrue(req.user.is_authenticated)

    def test_old_session_is_flushed_and_anonymised(self):
        old = (timezone.now() - timedelta(days=31)).isoformat()
        session = _FakeSession({"_session_started_at": old})
        req, resp = self._run(_user(), session)
        self.assertTrue(session.flushed)
        self.assertIsInstance(req.user, AnonymousUser)

    def test_young_session_is_untouched(self):
        young = (timezone.now() - timedelta(days=1)).isoformat()
        session = _FakeSession({"_session_started_at": young})
        req, resp = self._run(_user(), session)
        self.assertFalse(session.flushed)
        self.assertTrue(req.user.is_authenticated)
        self.assertEqual(session["_session_started_at"], young)

    def test_anonymous_request_is_untouched(self):
        session = _FakeSession()
        req, resp = self._run(AnonymousUser(), session)
        self.assertNotIn("_session_started_at", session)
        self.assertFalse(session.flushed)

    @override_settings(SESSION_ABSOLUTE_TIMEOUT_SECONDS=3600)
    def test_timeout_is_configurable(self):
        old = (timezone.now() - timedelta(hours=2)).isoformat()
        session = _FakeSession({"_session_started_at": old})
        req, resp = self._run(_user(), session)
        self.assertTrue(session.flushed)
