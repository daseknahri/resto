"""Kepoli heavy56 Track D security proof (26 Dec 2026).

Fresh gaps, not repeating heavy49-55-D: (1) gamma/lambda/theta/
phi/delta, Cyrillic el/de/ze/sha/shcha/ef/ts/che, Armenian
pe/te/re/me/ne/ayb/ech, Cherokee and Latin/IPA (Ƥ/ƥ/ƨ/Ʃ/ɯ/ɭ/ɥ)
secret-key respellings dodged every key judge (heavy55-D named
gamma/lambda/theta/phi + Cyrillic el/de/ze/sha + Cherokee as
residuals); (2) PII assignments in free text (phone=/email=/
username=/name=/address=/iban=/passport=..., XML and token-shaped
space forms) rode verbatim in Sentry + sales -- only secret names
anchored the assignment regexes, so a non-shaped PII value leaked
even though the same key is sensitive in dict/query lanes;
(3) layered staff+customer sessions were refused at customer
readers (heavy54/55-D) but the STAFF side still authenticated:
AuthenticationMiddleware/DRF SessionAuthentication resolve
_auth_user_id regardless of customer_id, staff login() over a
customer session preserves customer_id (cycle_key), the MFA
pending challenge layers onto a customer session, and
_strict_pending_pk ignored the customer identity;
(4) private-media segment judge missed semicolon path params
(private;/), unicode-space-padded and ideographic-stop segments,
the U+29F7 slash and NUL/control truncation;
(5) OTP recipient guard canonicalised gmail dots/plus only, so
proton.me/protonmail.com/pm.me and icloud.com/me.com/mac.com
alias spellings of one inbox minted fresh cooldown/cap buckets.
Pre-hijack session-epoch + MFA stamp max-age: design carried,
not faked. Wallet OFF.
"""
import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

RESPELLED_KEYS = (
    "passwo\u03b3d", "pass\u03b3ord", "PASSWO\u0393D",
    "emai\u03bb", "p\u039bssword", "emai\u039b",
    "t\u03b8ken", "passw\u03b8rd", "T\u0398KEN",
    "t\u03c6ken", "\u03c6assword", "PASSW\u03a6RD",
    "\u03b4igest", "cre\u03b4ential", "\u0394pi_key",
    "emai\u043b", "passwor\u0434", "\u0434igest",
    "pa\u0437\u0437word", "pass\u0448ord", "pa\u0448\u0448word",
    "\u0444assword", "se\u0446ret", "\u0447redential",
    "pa\u0449\u0449word",
    "EMAI\u041b", "PASSWOR\u0414", "PA\u0417\u0417WORD",
    "PA\u0428\u0428WORD",
    "\u057aassword", "\u057foken", "passwo\u0580d",
    "e\u0574ail", "user\u0576ame", "\u0561pi_key", "s\u0565cret",
    "\u13e2assword", "\u13a0pi_key", "tok\u13acn",
    "ph\u13c1ne", "\u13c1tp",
    "\u01a4assword", "\u01a5assword", "pa\u01a8\u01a8word", "\u01a8ecret",
    "e\u026fai\u026d", "na\u026fe", "p\u028eone",
)
BENIGN_KEYS = ("status", "lang", "campaign", "duration_ms",
               "\u03b3tatus", "\u03bbang", "\u03b8tatus",
               "\u03b4tatus", "\u057ftatus", "\u13e2lan")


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
            "t\u03b8ken=hunter2secret",
            "pa\u0437\u0437word=hunter2secret",
            "\u057aassword=hunter2secret",
            "\u13e2assword=hunter2secret",
            "passwo\u03b3d: hunter2secret",
            "<t\u03c6ken>hunter2secret</t\u03c6ken>",
            "emai\u03bb=hunter2secret",
        )
        for text in cases:
            with self.subTest(text=text):
                self.assertNotIn("hunter2secret", _scrub_text(text))
                self.assertNotIn("hunter2secret",
                                 redact_tokens(text))
        self.assertIn("status is green",
                      _scrub_text("status is green"))

    def test_respelled_og_params_dropped(self):
        from accounts.og_views import OGView

        req = RequestFactory().get(
            "/api/og/",
            {"path": "/order/chez-hassan?t\u03b8ken"
                     "=ZZZ111secret&\u13e2assword"
                     "=ZZZ222secret&lang=fr"},
            HTTP_HOST="example.com")
        with patch("accounts.og_views.cache") as mock_cache:
            mock_cache.get.return_value = None
            mock_cache.set = MagicMock()
            body = OGView.as_view()(req).content.decode()
        self.assertNotIn("ZZZ111", body)
        self.assertNotIn("ZZZ222", body)
        self.assertIn("lang=fr", body)


class PiiAssignmentTests(SimpleTestCase):
    def test_pii_assignments_scrubbed(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        cases = (
            "username=hunter2secret",
            "phone=hunter2secret",
            "email=hunter2secret",
            "name=hunter2secret",
            "address=hunter2secret",
            "whatsapp=hunter2secret",
            "customer_name=hunter2secret",
            "full_name=hunter2secret",
            "iban=hunter2secret",
            "cin=hunter2secret",
            "passport=hunter2secret",
            "dob=hunter2secret",
            "latitude=hunter2secret",
            "longitude=hunter2secret",
            "plate=hunter2secret",
            "phone: hunter2secret",
            "<username>hunter2secret</username>",
            "<phone>hunter2secret</phone>",
            "username is hunter2secret",
        )
        for text in cases:
            with self.subTest(text=text):
                self.assertNotIn("hunter2secret", _scrub_text(text))
                self.assertNotIn("hunter2secret",
                                 redact_tokens(text))

    def test_pii_dict_keys_masked_sales(self):
        from sales.redaction import redact_tokens_in

        for key in ("name", "customer_name", "address", "iban",
                    "cin", "passport", "dob", "latitude",
                    "longitude", "plate"):
            with self.subTest(key=key):
                out = redact_tokens_in({key: "hunter2secret"})
                self.assertNotIn("hunter2secret",
                                 str(out.values()))
        for key in ("filename", "pricing", "template", "status"):
            with self.subTest(key=key):
                out = redact_tokens_in({key: "hunter2secret"})
                self.assertIn("hunter2secret", str(out.values()))

    def test_benign_assignments_stay(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for text in ("status=green123", "campaign=summer123",
                     "filename=report123.pdf",
                     "hostname=server123",
                     "the name is Alice",
                     "name is green"):
            with self.subTest(text=text):
                self.assertIn(text.split("=")[-1].split()[-1],
                              _scrub_text(text))
                self.assertIn(text.split("=")[-1].split()[-1],
                              redact_tokens(text))


class _FakeSession(dict):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.flushed = False
        self.modified = False

    def flush(self):
        self.flushed = True
        self.clear()

    def cycle_key(self):
        pass


class LayeredStaffSideTests(SimpleTestCase):
    def _run_middleware(self, session, authenticated=True):
        from config.middleware import (
            AbsoluteSessionLifetimeMiddleware)

        seen = {}

        def get_response(request):
            seen["user"] = request.user
            return "ok"

        mw = AbsoluteSessionLifetimeMiddleware(get_response)
        req = SimpleNamespace(
            session=session,
            user=SimpleNamespace(is_authenticated=authenticated))
        self.assertEqual(mw(req), "ok")
        return req, seen

    def test_layered_staff_customer_session_flushed(self):
        for session in (
                {"customer_id": 7, "_auth_user_id": "3"},
                {"customer_id": 7, "_auth_user_id": 3},
                {"customer_id": 7, "_mfa_pending_user_id": 3}):
            with self.subTest(session=session):
                fake = _FakeSession(session)
                req, _seen = self._run_middleware(fake)
                self.assertTrue(fake.flushed)
                self.assertFalse(req.user.is_authenticated)

    def test_plain_sessions_not_flushed(self):
        for session, auth in (
                ({"_auth_user_id": "3"}, True),
                ({"customer_id": 7}, False),
                ({"customer_id": True, "_auth_user_id": "3"}, True),
                ({}, False)):
            with self.subTest(session=session):
                fake = _FakeSession(session)
                self._run_middleware(fake, authenticated=auth)
                self.assertFalse(fake.flushed)

    def test_pending_pk_refuses_customer_layered(self):
        from accounts.mfa_views import _strict_pending_pk

        now = time.time()
        plain = SimpleNamespace(session={
            "_mfa_pending_user_id": 3, "_mfa_pending_ts": now})
        self.assertEqual(_strict_pending_pk(plain), 3)
        layered = SimpleNamespace(session={
            "_mfa_pending_user_id": 3, "_mfa_pending_ts": now,
            "customer_id": 7})
        self.assertIsNone(_strict_pending_pk(layered))

    def test_staff_login_drops_customer_identity(self):
        from rest_framework.test import APIRequestFactory

        from accounts.models import User
        from accounts.views import LoginView

        user = MagicMock(spec=User)
        user.is_authenticated = True
        user.role = User.Roles.TENANT_OWNER
        user.must_change_password = False
        factory = APIRequestFactory()
        req = factory.post("/api/login/", {}, format="json")
        req.user = MagicMock(is_authenticated=False)
        req.session = _FakeSession({"customer_id": 7})
        with patch.object(LoginView, "throttle_classes", []):
            with patch("accounts.views.LoginSerializer") as ser:
                ser.return_value.is_valid.return_value = True
                ser.return_value.validated_data = {"user": user}
                with patch("accounts.models.UserTOTPDevice") as totp:
                    totp.objects.filter.return_value.exists \
                        .return_value = False
                    with patch("accounts.views.login"):
                        with patch(
                                "accounts.views"
                                ".serialize_user_session",
                                return_value={"id": 1}):
                            resp = LoginView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("customer_id", req.session)


class PrivateMediaSegmentTests(SimpleTestCase):
    def test_resolved_spellings_are_ours(self):
        from accounts.private_media import (
            is_private_media_path, storage_path_from_url)

        cases = (
            ("/media/uploads/private;/doc.jpg",
             "uploads/private/doc.jpg"),
            ("/media/uploads/private%3bparam/doc.jpg",
             "uploads/private/doc.jpg"),
            ("/media/uploads/\u2003private/doc.jpg",
             "uploads/private/doc.jpg"),
            ("/media/uploads/private\u2003/doc.jpg",
             "uploads/private/doc.jpg"),
            ("/media/uploads/private\u3002/doc.jpg",
             "uploads/private/doc.jpg"),
            ("/media/uploads/private\u29f7doc.jpg",
             "uploads/private/doc.jpg"),
            ("/media/uploads/private%00/doc.jpg",
             "uploads/private/doc.jpg"),
            ("/media/uploads/private/doc.jpg%00.png",
             "uploads/private/doc.jpg"),
            ("/media/uploads/private/doc.jpg;param",
             "uploads/private/doc.jpg"),
        )
        for url, rel in cases:
            with self.subTest(url=url):
                self.assertEqual(storage_path_from_url(url), rel)
                path = url[len("/media/"):]
                self.assertTrue(is_private_media_path(path))

    def test_public_paths_stay_public(self):
        from accounts.private_media import (
            is_private_media_path, storage_path_from_url)

        for url in ("/media/uploads/public;/doc.jpg",
                    "/media/uploads/private/../../etc/passwd",
                    "https://cdn.example.com/x.jpg"):
            with self.subTest(url=url):
                self.assertIsNone(storage_path_from_url(url))
        self.assertFalse(
            is_private_media_path("uploads/public;/doc.jpg"))


class OtpRecipientAliasTests(SimpleTestCase):
    def test_alias_domains_share_guard_bucket(self):
        from accounts.views import _canonical_otp_recipient

        cases = (
            ("user@protonmail.com", "user@proton.me"),
            ("user@pm.me", "user@proton.me"),
            ("user+tag@protonmail.com", "user@proton.me"),
            ("user@me.com", "user@icloud.com"),
            ("user@mac.com", "user@icloud.com"),
            ("user+tag@me.com", "user@icloud.com"),
            ("a.b@googlemail.com", "ab@gmail.com"),
        )
        for raw, canon in cases:
            with self.subTest(raw=raw):
                self.assertEqual(
                    _canonical_otp_recipient(raw), canon)
        # Distinct inboxes stay distinct.
        self.assertNotEqual(
            _canonical_otp_recipient("user@hotmail.com"),
            _canonical_otp_recipient("user@outlook.com"))
        self.assertNotEqual(
            _canonical_otp_recipient("a.b@outlook.com"),
            _canonical_otp_recipient("ab@outlook.com"))
