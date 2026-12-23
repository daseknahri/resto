"""Heavy24-E security/ops proof: path-token log redaction, Sentry scrub,
backup atomicity/permissions, WS origin validation, email masking."""
import os
from types import SimpleNamespace

from django.test import SimpleTestCase

TOKEN = "eyJzZWNyZXQtdG9rZW4tdmFsdWU.signaturepart"


def _req(path, qs=""):
    return SimpleNamespace(path=path, META={"QUERY_STRING": qs})


class PathTokenLogRedactionTests(SimpleTestCase):
    def _safe(self, path, qs=""):
        from config.middleware import RequestLoggingMiddleware
        return RequestLoggingMiddleware._safe_path(_req(path, qs))

    def test_private_media_token_redacted(self):
        out = self._safe(f"/api/private-media/{TOKEN}/")
        self.assertNotIn(TOKEN, out)
        self.assertIn("/api/private-media/***/", out)

    def test_unsubscribe_and_track_tokens_redacted(self):
        for p in (f"/api/unsubscribe/{TOKEN}/", f"/api/track/{TOKEN}/",
                  f"/track/{TOKEN}", f"/r/{TOKEN}"):
            out = self._safe(p)
            self.assertNotIn(TOKEN, out, p)

    def test_reservation_manage_and_referral_redacted(self):
        uuid = "12345678-1234-5678-1234-567812345678"
        self.assertNotIn(uuid, self._safe(f"/api/reservations/manage/{uuid}/"))
        self.assertNotIn("SECRETCODE", self._safe("/api/referral/SECRETCODE/"))

    def test_benign_paths_preserved(self):
        self.assertEqual(self._safe("/api/marketplace/menu/pizza-place/"),
                         "/api/marketplace/menu/pizza-place/")
        self.assertEqual(self._safe("/order/pizza-place/status/ABC-123"),
                         "/order/pizza-place/status/ABC-123")
        self.assertEqual(self._safe("/api/health/", "verbose=1"),
                         "/api/health/?verbose=1")

    def test_path_and_query_both_redacted(self):
        out = self._safe(f"/api/private-media/{TOKEN}/", f"t={TOKEN}&page=2")
        self.assertNotIn(TOKEN, out)
        self.assertIn("page=2", out)


class SentryScrubTests(SimpleTestCase):
    def test_before_send_scrubs_url_query_headers_breadcrumbs(self):
        from config.sentry import scrub_sentry_event
        event = {
            "request": {
                "url": f"https://tenant.example/api/private-media/{TOKEN}/?t={TOKEN}",
                "query_string": "phone=0612345678&page=2",
                "headers": {"Authorization": "Bearer abc", "Cookie": "sessionid=x",
                            "X-Request-ID": "rid-1"},
                "cookies": {"sessionid": "x"},
            },
            "breadcrumbs": {"values": [
                {"data": {"url": f"/api/track/{TOKEN}/?email=a@b.c"}}]},
            "extra": {"target_email": "person@example.com", "note": "ok"},
        }
        out = scrub_sentry_event(event, {})
        blob = repr(out)
        self.assertNotIn(TOKEN, blob)
        self.assertNotIn("0612345678", blob)
        self.assertNotIn("Bearer abc", blob)
        self.assertNotIn("sessionid=x", blob)
        self.assertNotIn("person@example.com", blob)
        self.assertIn("rid-1", blob)
        self.assertIn("page=2", blob)

    def test_init_wires_before_send(self):
        import inspect
        from config import sentry as sentry_mod
        src = inspect.getsource(sentry_mod.init_sentry)
        self.assertIn("before_send", src)


class BackupScriptTests(SimpleTestCase):
    def _read(self, rel):
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        with open(os.path.join(root, rel), encoding="utf-8") as fh:
            return fh.read()

    def test_backup_atomic_verified_private(self):
        src = self._read(os.path.join("infra", "coolify", "backup_postgres.sh"))
        self.assertIn(".partial", src)               # never a fresh-looking partial
        self.assertIn("pg_restore", src)             # verify before publish
        self.assertIn("--list", src)
        self.assertIn("chmod 600", src)              # dump holds PII + hashes
        self.assertIn('cd "$OUTPUT_DIR"', src)       # checksum stores basename only

    def test_restore_validates_admin_and_basename_checksum(self):
        src = self._read(os.path.join("infra", "coolify", "restore_postgres.sh"))
        self.assertIn("ADMIN_USER", src)
        # admin user interpolated into sh -lc must be identifier-validated
        self.assertRegex(src, r'ADMIN_USER.*=~|Unsafe --admin-user')
        self.assertIn("basename", src)


class WebSocketOriginTests(SimpleTestCase):
    def test_asgi_wraps_websocket_with_origin_validator(self):
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        with open(os.path.join(root, "backend", "config", "asgi.py"),
                  encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("AllowedHostsOriginValidator", src)


class EmailMaskTests(SimpleTestCase):
    def test_suppression_log_masks_email(self):
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        with open(os.path.join(root, "backend", "accounts", "views.py"),
                  encoding="utf-8") as fh:
            src = fh.read()
        self.assertFalse('logger.info("email_suppression: suppressed %s' in src)
