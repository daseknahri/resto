"""Kepoli heavy57 Track D security proof (26 Dec 2026).

Fresh gaps, not repeating heavy49-56-D: (1) residual homoglyph
secret/PII keys -- Greek upsilon/psi/zeta/xi, Cyrillic
zhe/yu/ya/ie/yi/je, Armenian o/f/v/h/l/i/y, Georgian (heavy56-D
named residual), Cherokee beyond the folded subset + Cherokee
small letters, Runic, Glagolitic, Lisu, Tifinagh and Canadian
syllabics respellings dodged every key judge and the free-text
assignment token alphabets; (2) PII parity -- lat/lng/gps/city/
street/town/postal/zip/tel/mobile/msisdn/imei/cvv/cvc/card/
salary/birth/licence/license/account/wallet/device/fingerprint/
customer/guest/driver/location/coord/bank/national/social were
sensitive in dict/query lanes but rode verbatim in Sentry+sales
free-text assignments, XML and space forms, and in the sales
dict lane (incl. camelCase customerName/cardNumber/birthDate);
(3) layered pending-MFA sessions -- a strict customer_id beside
a pending challenge still authenticated at the central customer
reader, throttle ident and customer/driver/order sockets, a
pending challenge beside a staff identity still completed, the
owner/admin sockets ignored a layered customer/pending identity,
customer login minted beside a pending challenge, and staff
login doors inherited a stale mfa_verified_at stamp (admin gate)
plus pending keys. Pre-hijack session-epoch + MFA stamp max-age:
design carried, not faked. Wallet OFF.
"""
import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

RESPELLED_KEYS = (
    # Greek upsilon/psi/zeta/xi (+ caps)
    "a\u03c5th", "\u03c5sername", "\u03c8assword", "pa\u03b6\u03b6word",
    "s\u03becret", "A\u03a5TH", "\u03a8ASSWORD", "PA\u0396\u0396WORD",
    "S\u039ecret",
    # Cyrillic zhe/yu/ya/ie/yi/je (+ caps)
    "\u0436hatsapp", "\u044e sername".replace(" ", ""),
    "passwo\u044fd", "s\u0454cret", "p\u0457n", "\u0458wt",
    "\u0416HATSAPP", "\u042eSERNAME", "PASSWO\u042fD",
    "S\u0404CRET", "P\u0407N", "\u0408WT",
    # Armenian o/f/v/h/l/i/y (+ caps where phonetic)
    "\u0585tp", "\u0586ingerprint", "\u057eoucher", "\u0570mac",
    "\u056catitude", "p\u056bn", "cit\u0575", "\u0575mac",
    "\u0555TP", "\u0556INGERPRINT", "\u054eOUCHER",
    "\u053cATITUDE", "P\u053bN", "CIT\u0545",
    # Georgian lowercase + capital (heavy56-D residual)
    "\u10deassword", "\u10e2oken", "\u10e1ecret", "\u10d0pi_key",
    "p\u10d8n", "t\u10ddken", "\u10dcame", "e\u10dbail",
    "p\u10dbssword", "passwo\u10e0d", "\u10d3igest",
    "api_\u10d9ey", "\u10f0mac", "\u10e3sername",
    "\u10d5oucher", "\u10daatitude", "\u10d1earer",
    "\u10d2ps", "\u10e4ingerprint", "\u10eaity", "\u10efwt",
    "\u10aeassword", "\u10b2oken", "\u10b1ecret",
    "\u10a0pi_key", "P\u10a8N", "T\u10adKEN", "\u10acame",
    "E\u10abAIL", "PASSWO\u10b0D", "\u10a3igest",
    "API_\u10a9EY", "\u10c0mac", "\u10b3sername",
    "\u10a5oucher", "\u10aaatitude", "\u10a1earer",
    "\u10a2ps", "\u10b4ingerprint", "\u10baity", "\u10bfwt",
    # Cherokee beyond folded subset + small letters
    "s\u13a1cret", "p\u13a2n", "t\u13a3ken", "\u13a4sername",
    "\u13cdecret", "\u13a5oucher", "\u13admac", "\u13b3atitude",
    "\u13beame", "e\u13b9ail", "\u13d4oken", "\u13d3igest",
    "api_\u13a7ey", "\u13e9hatsapp", "\u13a6ps",
    "s\uab71cret", "p\uab72n", "t\uab73ken",
    "\uab74sername", "\uab9decret", "\uab82oucher",
    "\uabb2assword",
    # Runic
    "\u16c8assword", "\u16cfoken",
    "\u16caecret", "\u16a8pi_key", "p\u16c1n", "t\u16dfken",
    "\u16beame", "e\u16d7ail", "passwo\u16b1d",
    "\u16dedigest", "api_\u16b4ey", "\u16bahmac",
    "\u16a2sername", "\u16b9hatsapp", "\u16daatitude",
    "\u16d2earer", "\u16b7ps", "\u16a0ingerprint",
    "\u16cdity", "\u16c3wt",
    # Glagolitic small + capital
    "\u2c42assword", "\u2c45oken", "\u2c44ecret",
    "\u2c30pi_key", "p\u2c3bn", "t\u2c41ken", "\u2c40ame",
    "e\u2c3fail", "passwo\u2c43d", "\u2c34igest",
    "api_\u2c3dey", "\u2c48mac", "\u2c46sername",
    "\u2c3eatitude", "\u2c31earer", "\u2c33ps",
    "\u2c47ingerprint", "\u2c4city", "\u2c32oucher",
    "\u2c12assword", "\u2c15oken", "\u2c14ecret",
    "\u2c00pi_key", "P\u2c0bN", "T\u2c11KEN",
    # Lisu
    "\ua4d1assword", "\ua4d4oken", "\ua4e2ecret",
    "\ua4eepi_key", "p\ua4f2n", "t\ua4f3ken", "\ua4e0ame",
    "e\ua4dfail", "\ua4d3igest", "api_\ua4d7ey",
    "\ua4e6mac", "\ua4f4sername", "\ua4eahatsapp",
    "\ua4e1atitude", "\ua4d0earer", "\ua4d6ps",
    "\ua4e9ingerprint", "\ua4daity", "\ua4d9wt",
    # Tifinagh
    "\u2d52assword", "\u2d5coken", "\u2d59ecret",
    "\u2d30pi_key", "p\u2d49n", "t\u2d67ken", "\u2d4fame",
    "e\u2d4eail", "passwo\u2d54d", "\u2d37igest",
    "api_\u2d3dey", "\u2d40mac", "\u2d53sername",
    "\u2d61hatsapp", "\u2d4datitude", "\u2d31earer",
    "\u2d33ps", "\u2d3cingerprint", "cit\u2d62",
    # Canadian syllabics
    "\u142fassword", "\u144coken", "\u14f4ecret",
    "\u140api_key", "p\u1403n", "t\u1405ken", "\u14c7ame",
    "e\u14aaail", "\u1438ssword", "api_\u146dey",
    "\u1417hatsapp", "\u14daatitude", "\u1559ingerprint",
    "cit\u1528",
)
BENIGN_KEYS = ("status", "lang", "campaign", "duration_ms",
               "\u03c5tatus", "\u10e1tatus", "\u16ca tatus".replace(" ", ""),
               "\ua4e2tatus", "\u2d59tatus")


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
            "\u03c8assword=hunter2secret",
            "\u0436hatsapp=hunter2secret",
            "\u0586ingerprint=hunter2secret",
            "\u10deassword=hunter2secret",
            "\u10aeassword=hunter2secret",
            "\u13cdecret=hunter2secret",
            "\uab9decret=hunter2secret",
            "\u16c8assword=hunter2secret",
            "\u2c42assword=hunter2secret",
            "\ua4d1assword=hunter2secret",
            "\u2d52assword=hunter2secret",
            "\u142fassword=hunter2secret",
            "t\u10ddken=hunter2secret",
            "<\u10e2oken>hunter2secret</\u10e2oken>",
            "<\u16c8assword>hunter2secret</\u16c8assword>",
            "$ecret=hunter2secret",
            "@pi_key=hunter2secret",
            "p!n=hunter2secret",
            "+oken=hunter2secret",
            "s\u20accret=hunter2secret",
            "\u00a3atitude=hunter2secret",
            "te!=hunter2secret",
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
            {"path": "/order/chez-hassan?\u10e2oken"
                     "=ZZZ111secret&\u16c8assword"
                     "=ZZZ222secret&lang=fr"},
            HTTP_HOST="example.com")
        with patch("accounts.og_views.cache") as mock_cache:
            mock_cache.get.return_value = None
            mock_cache.set = MagicMock()
            body = OGView.as_view()(req).content.decode()
        self.assertNotIn("ZZZ111", body)
        self.assertNotIn("ZZZ222", body)
        self.assertIn("lang=fr", body)


PII_PARITY_NAMES = (
    "lat", "lng", "gps", "city", "street", "town", "postal",
    "zip", "tel", "mobile", "msisdn", "imei", "cvv", "cvc",
    "card", "salary", "birth", "licence", "license", "account",
    "wallet", "device", "fingerprint", "customer", "guest",
    "driver", "location", "coord", "coords", "bank", "national",
    "social",
)


class PiiParityTests(SimpleTestCase):
    def test_pii_parity_assignments_scrubbed(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for name in PII_PARITY_NAMES:
            for text in (f"{name}=hunter2secret",
                         f"{name}: hunter2secret",
                         f"<{name}>hunter2secret</{name}>",
                         f"{name} hunter2secret9",
                         f"customer_{name}=hunter2secret"):
                with self.subTest(text=text):
                    self.assertNotIn("hunter2secret",
                                     _scrub_text(text))
                    self.assertNotIn("hunter2secret",
                                     redact_tokens(text))

    def test_pii_parity_respelled_assignments(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for text in ("l\u0430t=hunter2secret",
                     "te1=hunter2secret",
                     "mobi1e=hunter2secret",
                     "c\u03b9ty=hunter2secret",
                     "\u10eaity=hunter2secret",
                     "w\u0430llet=hunter2secret"):
            with self.subTest(text=text):
                self.assertNotIn("hunter2secret", _scrub_text(text))
                self.assertNotIn("hunter2secret",
                                 redact_tokens(text))

    def test_pii_parity_dict_keys_masked_sales(self):
        from sales.redaction import redact_tokens_in

        for key in PII_PARITY_NAMES + (
                "customerName", "fullName", "birthDate",
                "cardNumber", "bankAccount", "postalCode",
                "driverLicence", "customer_name"):
            with self.subTest(key=key):
                out = redact_tokens_in({key: "hunter2secret"})
                self.assertNotIn("hunter2secret",
                                 str(out.values()))
        for key in ("filename", "pricing", "template", "status",
                    "discard", "cardigan"):
            with self.subTest(key=key):
                out = redact_tokens_in({key: "hunter2secret"})
                self.assertIn("hunter2secret", str(out.values()))

    def test_licence_query_keys_sensitive(self):
        from config.logging_utils import _is_sensitive_query_key

        for key in ("licence", "license", "driver_licence",
                    "driverLicense"):
            with self.subTest(key=key):
                self.assertTrue(_is_sensitive_query_key(key))

    def test_benign_assignments_stay(self):
        from config.sentry import _scrub_text
        from sales.redaction import redact_tokens

        for text in ("status=green123", "campaign=summer123",
                     "filename=report123.pdf",
                     "hostname=server123", "discard=report123",
                     "template=summer123", "cardigan=wool123",
                     "customer is happy", "device is online",
                     "the city is Tangier"):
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


class LayeredPendingTests(SimpleTestCase):
    def test_customer_reader_refuses_pending_layered(self):
        from accounts.authentication import session_customer_id

        self.assertEqual(session_customer_id({"customer_id": 7}), 7)
        self.assertIsNone(session_customer_id(
            {"customer_id": 7, "_mfa_pending_user_id": 3}))
        self.assertIsNone(session_customer_id(
            {"customer_id": 7, "_auth_user_id": "3"}))

    def test_pending_pk_refuses_staff_layered(self):
        from accounts.mfa_views import _strict_pending_pk

        now = time.time()
        plain = SimpleNamespace(session={
            "_mfa_pending_user_id": 3, "_mfa_pending_ts": now})
        self.assertEqual(_strict_pending_pk(plain), 3)
        for extra in ({"_auth_user_id": "3"},
                      {"_auth_user_id": 9},
                      {"customer_id": 7}):
            layered = SimpleNamespace(session={
                "_mfa_pending_user_id": 3,
                "_mfa_pending_ts": now, **extra})
            with self.subTest(extra=extra):
                self.assertIsNone(_strict_pending_pk(layered))

    def test_customer_login_conflict_on_pending(self):
        from accounts.views import _staff_session_conflict

        plain = SimpleNamespace(
            session=_FakeSession(),
            user=SimpleNamespace(is_authenticated=False))
        self.assertIsNone(_staff_session_conflict(plain))
        pending = SimpleNamespace(
            session=_FakeSession({"_mfa_pending_user_id": 3}),
            user=SimpleNamespace(is_authenticated=False))
        resp = _staff_session_conflict(pending)
        self.assertIsNotNone(resp)
        self.assertEqual(resp.status_code, 403)

    def test_throttle_ident_refuses_layered(self):
        from accounts.throttles import _customer_throttle_ident

        def req(session):
            return SimpleNamespace(
                session=session,
                user=SimpleNamespace(is_authenticated=False))

        self.assertEqual(
            _customer_throttle_ident(req({"customer_id": 7})), "c7")
        self.assertIsNone(_customer_throttle_ident(req(
            {"customer_id": 7, "_mfa_pending_user_id": 3})))
        self.assertIsNone(_customer_throttle_ident(req(
            {"customer_id": 7, "_auth_user_id": "3"})))

    def test_socket_live_refuses_layered(self):
        from realtime import consumers

        async def run(live, key, value):
            consumer = SimpleNamespace(
                session_started_at=None, session_key="k")
            with patch.object(
                    consumers, "_load_live_session",
                    new=AsyncMock(return_value=live)):
                return await consumers._session_still_live(
                    consumer, key, value)

        self.assertTrue(asyncio.run(run(
            {"customer_id": 7}, "customer_id", 7)))
        self.assertFalse(asyncio.run(run(
            {"customer_id": 7, "_mfa_pending_user_id": 3},
            "customer_id", 7)))
        self.assertFalse(asyncio.run(run(
            {"customer_id": 7, "_auth_user_id": "3"},
            "customer_id", 7)))
        self.assertTrue(asyncio.run(run(
            {"_auth_user_id": "3"}, "_auth_user_id", 3)))
        self.assertFalse(asyncio.run(run(
            {"_auth_user_id": "3", "customer_id": 7},
            "_auth_user_id", 3)))
        self.assertFalse(asyncio.run(run(
            {"_auth_user_id": "3", "_mfa_pending_user_id": 3},
            "_auth_user_id", 3)))

    def _login_view(self, session, mfa=False):
        from rest_framework.test import APIRequestFactory

        from accounts.models import User
        from accounts.views import LoginView

        user = MagicMock(spec=User)
        user.is_authenticated = True
        user.pk = 3
        user.role = User.Roles.TENANT_OWNER
        user.must_change_password = False
        factory = APIRequestFactory()
        req = factory.post("/api/login/", {}, format="json")
        req.user = MagicMock(is_authenticated=False)
        req.session = session
        with patch.object(LoginView, "throttle_classes", []):
            with patch("accounts.views.LoginSerializer") as ser:
                ser.return_value.is_valid.return_value = True
                ser.return_value.validated_data = {"user": user}
                with patch("accounts.models.UserTOTPDevice") as totp:
                    totp.objects.filter.return_value.exists \
                        .return_value = mfa
                    with patch("accounts.views.login"):
                        with patch(
                                "accounts.views"
                                ".serialize_user_session",
                                return_value={"id": 3}):
                            resp = LoginView.as_view()(req)
        return resp

    def test_staff_login_drops_stamp_and_pending(self):
        session = _FakeSession({
            "customer_id": 7,
            "mfa_verified_at": int(time.time()),
            "_mfa_pending_user_id": 9,
            "_mfa_pending_ts": time.time(),
            "_mfa_enrollment_required": True,
        })
        resp = self._login_view(session, mfa=False)
        self.assertEqual(resp.status_code, 200)
        for key in ("customer_id", "mfa_verified_at",
                    "_mfa_pending_user_id", "_mfa_pending_ts",
                    "_mfa_enrollment_required"):
            self.assertNotIn(key, session)

    def test_pending_issuance_drops_prior_identities(self):
        session = _FakeSession({
            "customer_id": 7,
            "_auth_user_id": "9",
            "_auth_user_backend": "django.contrib.auth.backends"
                                  ".ModelBackend",
            "_auth_user_hash": "stalehash",
            "mfa_verified_at": int(time.time()),
        })
        resp = self._login_view(session, mfa=True)
        self.assertEqual(resp.status_code, 202)
        self.assertEqual(session.get("_mfa_pending_user_id"), 3)
        for key in ("customer_id", "_auth_user_id",
                    "_auth_user_backend", "_auth_user_hash",
                    "mfa_verified_at"):
            self.assertNotIn(key, session)
