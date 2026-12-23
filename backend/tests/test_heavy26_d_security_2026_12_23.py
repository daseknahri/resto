"""Heavy26-D security proof: token hashing at rest, prod env fail-safe,
analytics source/session sanitise. Unit-level (SimpleTestCase + mocks)."""
import hashlib
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from accounts.models import PasswordResetToken
from menu.views import AnalyticsEventInputSerializer
from sales.models import ActivationToken

RAW = "raw-token-value-0123456789-abcdefghij"


def _sha(v):
    return hashlib.sha256(v.encode()).hexdigest()


@contextmanager
def _noop_ctx(*a, **k):
    yield


class TokenHashAtRestTests(SimpleTestCase):
    def test_activation_field_is_hash_only(self):
        names = {f.name for f in ActivationToken._meta.get_fields()}
        self.assertIn("token_hash", names)
        self.assertNotIn("token", names)

    def test_reset_field_is_hash_only(self):
        names = {f.name for f in PasswordResetToken._meta.get_fields()}
        self.assertIn("token_hash", names)
        self.assertNotIn("token", names)

    def test_activation_setter_hashes_and_keeps_raw_transient(self):
        obj = ActivationToken(token=RAW)
        self.assertEqual(obj.token_hash, _sha(RAW))
        self.assertEqual(obj.token, RAW)

    def test_reset_setter_hashes_and_keeps_raw_transient(self):
        obj = PasswordResetToken(token=RAW)
        self.assertEqual(obj.token_hash, _sha(RAW))
        self.assertEqual(obj.token, RAW)

    def test_loaded_row_never_exposes_raw(self):
        obj = ActivationToken(token_hash=_sha(RAW))
        self.assertEqual(obj.token, "")
        obj2 = PasswordResetToken(token_hash=_sha(RAW))
        self.assertEqual(obj2.token, "")

    def test_hash_token_classmethod(self):
        self.assertEqual(ActivationToken.hash_token(RAW), _sha(RAW))
        self.assertEqual(PasswordResetToken.hash_token(RAW), _sha(RAW))

    def test_activation_issue_stores_hash_only(self):
        tenant, user = SimpleNamespace(id=1), SimpleNamespace(id=2)
        with patch.object(ActivationToken.objects, "filter") as filt, \
                patch.object(ActivationToken.objects, "create") as create:
            create.side_effect = lambda **kw: ActivationToken(token_hash=kw["token_hash"])
            obj = ActivationToken.issue(tenant=tenant, user=user)
        kw = create.call_args.kwargs
        self.assertNotIn("token", kw)
        self.assertEqual(kw["token_hash"], _sha(obj.token))
        self.assertNotEqual(kw["token_hash"], obj.token)
        self.assertTrue(filt.called)

    def test_reset_issue_stores_hash_only(self):
        user = SimpleNamespace(id=2)
        with patch.object(PasswordResetToken.objects, "filter"), \
                patch.object(PasswordResetToken.objects, "create") as create:
            create.side_effect = lambda **kw: PasswordResetToken(token_hash=kw["token_hash"])
            obj = PasswordResetToken.issue(user=user)
        kw = create.call_args.kwargs
        self.assertNotIn("token", kw)
        self.assertEqual(kw["token_hash"], _sha(obj.token))

    def test_onboarding_package_issues_fresh_instead_of_reshowing(self):
        # Hashed at rest => the old raw link cannot be rebuilt; re-show
        # must rotate (issue fresh, revoking the previous link).
        from sales.services import onboarding_package_for_lead

        job = MagicMock()
        job.tenant = SimpleNamespace(id=7, slug="demo", schema_name="demo")
        owner = SimpleNamespace(id=11, email="o@example.com", last_login=None)
        lead = SimpleNamespace(id=3, phone="+212600000000")
        issued = (
            SimpleNamespace(token=RAW), "https://d/admin/", "https://d/owner",
            "https://d/signin", "https://d", "https://d/activate?token=" + RAW,
            "https://wa", "msg",
        )
        with patch("sales.services.transaction"), \
                patch("sales.services.schema_context", _noop_ctx), \
                patch("sales.services._get_latest_provisioning_job", return_value=job), \
                patch("sales.services._get_tenant_owner_user", return_value=owner), \
                patch("sales.services.account_is_activated", return_value=False), \
                patch("sales.services.issue_activation", return_value=issued) as issue:
            result = onboarding_package_for_lead(lead)
        issue.assert_called_once()
        self.assertIn(RAW, result.activation_url)


class ProdEnvFailSafeTests(SimpleTestCase):
    def _settings(self, extra):
        env = dict(os.environ)
        env.update({
            "DJANGO_DEBUG": "False",
            "DJANGO_SECRET_KEY": "proof-only-strong-value-0123456789abcdef",
        })
        env.update(extra)
        code = (
            "import json, config.settings as s;"
            "print(json.dumps({k: getattr(s, k, None) for k in ["
            "'SESSION_COOKIE_SECURE','CSRF_COOKIE_SECURE','SESSION_COOKIE_HTTPONLY',"
            "'SESSION_COOKIE_SAMESITE','CSRF_COOKIE_SAMESITE','SECURE_SSL_REDIRECT',"
            "'SECURE_HSTS_SECONDS','SECURE_HSTS_INCLUDE_SUBDOMAINS','X_FRAME_OPTIONS',"
            "'SESSION_COOKIE_AGE']}))"
        )
        out = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True,
            env=env, timeout=60,
        )
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        return json.loads(out.stdout.strip().splitlines()[-1])

    def test_weakening_env_coerced_in_prod(self):
        s = self._settings({
            "DJANGO_SESSION_COOKIE_SECURE": "False",
            "DJANGO_CSRF_COOKIE_SECURE": "False",
            "DJANGO_SESSION_COOKIE_HTTPONLY": "False",
            "DJANGO_SESSION_COOKIE_SAMESITE": "None",
            "DJANGO_CSRF_COOKIE_SAMESITE": "bogus",
            "DJANGO_SECURE_SSL_REDIRECT": "False",
            "DJANGO_SECURE_HSTS_SECONDS": "0",
            "DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS": "False",
            "DJANGO_X_FRAME_OPTIONS": "ALLOWALL",
            "DJANGO_SESSION_COOKIE_AGE": "999999999",
        })
        self.assertTrue(s["SESSION_COOKIE_SECURE"])
        self.assertTrue(s["CSRF_COOKIE_SECURE"])
        self.assertTrue(s["SESSION_COOKIE_HTTPONLY"])
        self.assertEqual(s["SESSION_COOKIE_SAMESITE"], "Lax")
        self.assertEqual(s["CSRF_COOKIE_SAMESITE"], "Lax")
        self.assertTrue(s["SECURE_SSL_REDIRECT"])
        self.assertGreaterEqual(s["SECURE_HSTS_SECONDS"], 31536000)
        self.assertTrue(s["SECURE_HSTS_INCLUDE_SUBDOMAINS"])
        self.assertEqual(s["X_FRAME_OPTIONS"], "DENY")
        self.assertLessEqual(s["SESSION_COOKIE_AGE"], 60 * 60 * 24 * 90)

    def test_stricter_env_kept_in_prod(self):
        s = self._settings({
            "DJANGO_SESSION_COOKIE_SAMESITE": "Strict",
            "DJANGO_X_FRAME_OPTIONS": "SAMEORIGIN",
            "DJANGO_SECURE_HSTS_SECONDS": "63072000",
        })
        self.assertEqual(s["SESSION_COOKIE_SAMESITE"], "Strict")
        self.assertEqual(s["X_FRAME_OPTIONS"], "SAMEORIGIN")
        self.assertEqual(s["SECURE_HSTS_SECONDS"], 63072000)


class AnalyticsSanitiseTests(SimpleTestCase):
    def _valid(self, **kw):
        data = {"event_type": "menu_view"}
        data.update(kw)
        ser = AnalyticsEventInputSerializer(data=data)
        self.assertTrue(ser.is_valid(), ser.errors)
        return ser.validated_data

    def test_legit_source_and_session_kept(self):
        v = self._valid(source="customer_menu_browse", session_id="m3abc123-x9y8z7w6")
        self.assertEqual(v["source"], "customer_menu_browse")
        self.assertEqual(v["session_id"], _sha("m3abc123-x9y8z7w6"))  # heavy27-D hashed

    def test_email_source_and_session_dropped(self):
        v = self._valid(source="owner@example.com", session_id="owner@example.com")
        self.assertEqual(v["source"], "")
        self.assertEqual(v["session_id"], "")

    def test_phone_shaped_session_dropped(self):
        for bad in ("0618201196", "+212618201196", "06 18 20 11 96"):
            self.assertEqual(self._valid(session_id=bad)["session_id"], "", bad)

    def test_markup_and_spaces_dropped(self):
        v = self._valid(source="<script>alert(1)</script>", session_id="a b c")
        self.assertEqual(v["source"], "")
        self.assertEqual(v["session_id"], "")

    def test_metadata_benign_key_pii_value_dropped(self):
        v = self._valid(metadata={
            "note": "call owner@example.com",
            "ref": "0618201196",
            "section": "hero",
            "nested": {"label": "mail me at a@b.co", "ok": "fine"},
        })
        self.assertNotIn("note", v["metadata"])
        self.assertNotIn("ref", v["metadata"])
        self.assertEqual(v["metadata"]["section"], "hero")
        self.assertNotIn("label", v["metadata"]["nested"])
        self.assertEqual(v["metadata"]["nested"]["ok"], "fine")


class TokenInputCapTests(SimpleTestCase):
    def test_activation_and_reset_token_capped(self):
        from accounts.serializers import (
            ActivationSerializer, PasswordResetConfirmSerializer,
        )
        for cls in (ActivationSerializer, PasswordResetConfirmSerializer):
            ser = cls(data={"token": "x" * 500, "password": "Whatever123!"})
            self.assertFalse(ser.is_valid())
            self.assertIn("token", ser.errors)
