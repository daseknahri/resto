"""Heavy30-D security/privacy proof tests (red-first).

Gaps:
1. Authenticated downloads (QR bearer codes, order/customer/reservation
   PII exports, invoices, fiscal receipts, full restaurant export,
   customer data export) served without Cache-Control: no-store -- QR
   exports even ``private, max-age=300`` -- so a shared-device browser
   disk cache retains them after sign-out.
2. ``_csv_safe`` only checked the first character: leading-whitespace
   formula (``" =2+5"``) and ``|``/``%`` triggers passed through, and
   Z-report staff/voided-by/comped-by names were written raw.
3. Sentry scrubber matched sensitive keys exactly only
   (``customer_phone``/``otp_code``/``reset_token``/``x-csrf-token``
   leaked) and never scrubbed free-text string values (exception
   messages / breadcrumb data carrying email/phone).
4. Tenant-not-found CORS helper reflected preflight
   Allow-Methods/Allow-Headers for ANY origin, matched origin regexes
   with ``re.match`` (prefix match: ``a.example.com.evil.com`` passes
   an unanchored pattern), and clobbered an existing Vary header.
"""
from __future__ import annotations

import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent


class TestCsvSafe:
    def test_leading_whitespace_formula_prefixed(self):
        from menu.views import _csv_safe

        for raw in (" =2+5", "  @SUM(A1:A9)", "\t=cmd", " +2+5", " -2+5"):
            assert _csv_safe(raw).startswith("\t"), raw

    def test_pipe_and_percent_triggers_prefixed(self):
        from menu.views import _csv_safe

        assert _csv_safe("|calc").startswith("\t")
        assert _csv_safe("%0A=cmd").startswith("\t")

    def test_plain_values_unchanged(self):
        from menu.views import _csv_safe

        assert _csv_safe("Yassine") == "Yassine"
        assert _csv_safe("Table 4") == "Table 4"
        assert _csv_safe("") == ""
        assert _csv_safe(None) == ""


class TestDownloadNoStore:
    def test_every_sensitive_download_is_no_store(self):
        offenders = []
        for rel in ("menu/views.py", "sales/views.py", "accounts/views.py"):
            lines = (BACKEND / rel).read_text(encoding="utf-8").splitlines()
            for i, line in enumerate(lines):
                if "attachment" not in line or ("Content-Disposition" not in line and "facture-" not in line):
                    continue
                if "menu_import_template" in line:
                    continue  # blank template, no tenant/customer data
                window = "\n".join(lines[i : i + 4])
                if "no-store" not in window:
                    offenders.append(f"{rel}:{i + 1}: {line.strip()[:90]}")
        assert offenders == [], offenders

    def test_no_private_max_age_on_qr_bearer_exports(self):
        src = (BACKEND / "menu/views.py").read_text(encoding="utf-8")
        assert 'Cache-Control"] = "private, max-age=300"' not in src


class TestSentryScrub:
    def test_sensitive_key_substrings_scrubbed(self):
        from config.sentry import scrub_sentry_event

        event = {
            "extra": {
                "customer_phone": "+212600029110",
                "otp_code": "123456",
                "reset_token": "abc123",
                "x-csrf-token": "xyz",
                "password_confirmation": "hunter2",
                "tenant_slug": "chez-hassan",
            }
        }
        out = scrub_sentry_event(event)["extra"]
        for key in (
            "customer_phone", "otp_code", "reset_token",
            "x-csrf-token", "password_confirmation",
        ):
            assert out[key] == "***", key
        assert out["tenant_slug"] == "chez-hassan"

    def test_free_text_email_and_phone_scrubbed(self):
        from config.sentry import scrub_sentry_event

        event = {
            "exception": {"values": [
                {"type": "ValueError",
                 "value": "bad recipient person.name@example.com / +212 600-029-110"},
            ]},
            "breadcrumbs": {"values": [
                {"message": "sms to +212600029110 failed for a@b.co"},
            ]},
        }
        blob = str(scrub_sentry_event(event))
        assert "person.name@example.com" not in blob
        assert "600029110" not in blob.replace(" ", "").replace("-", "")
        assert "a@b.co" not in blob

    def test_benign_text_kept(self):
        from config.sentry import scrub_sentry_event

        out = scrub_sentry_event({"message": "order 42 ready at table 7"})
        assert out["message"] == "order 42 ready at table 7"


class TestCorsHelper:
    def _req(self, origin, method="OPTIONS", req_headers="x-custom"):
        class Req:
            pass

        req = Req()
        req.method = method
        req.META = {"HTTP_ORIGIN": origin,
                    "HTTP_ACCESS_CONTROL_REQUEST_HEADERS": req_headers}
        return req

    def test_origin_regex_must_match_whole_origin(self, settings):
        from config.middleware import _origin_allowed

        settings.CORS_ALLOWED_ORIGINS = []
        settings.CORS_ALLOWED_ORIGIN_REGEXES = [r"https://[a-z]+\.example\.com"]
        assert _origin_allowed("https://chez.example.com") is True
        assert _origin_allowed("https://chez.example.com.evil.com") is False
        assert _origin_allowed("https://chez.example.com@evil.com") is False

    def test_preflight_headers_only_for_allowed_origin(self, settings):
        from django.http import JsonResponse

        from config.middleware import _set_cors_headers

        settings.CORS_ALLOWED_ORIGINS = ["https://ok.example.com"]
        settings.CORS_ALLOWED_ORIGIN_REGEXES = []
        resp = _set_cors_headers(JsonResponse({}), self._req("https://evil.com"))
        assert "Access-Control-Allow-Origin" not in resp
        assert "Access-Control-Allow-Headers" not in resp
        assert "Access-Control-Allow-Methods" not in resp

        resp = _set_cors_headers(
            JsonResponse({}), self._req("https://ok.example.com"))
        assert resp["Access-Control-Allow-Origin"] == "https://ok.example.com"
        assert resp["Access-Control-Allow-Headers"] == "x-custom"

    def test_vary_origin_appended_not_clobbered(self, settings):
        from django.http import JsonResponse

        from config.middleware import _set_cors_headers

        settings.CORS_ALLOWED_ORIGINS = ["https://ok.example.com"]
        settings.CORS_ALLOWED_ORIGIN_REGEXES = []
        resp = JsonResponse({})
        resp["Vary"] = "Accept-Encoding"
        resp = _set_cors_headers(resp, self._req("https://ok.example.com"))
        vary = {v.strip() for v in resp["Vary"].split(",")}
        assert vary == {"Accept-Encoding", "Origin"}


class TestZReportCsvNames:
    def test_staff_and_actor_names_csv_safe(self):
        src = (BACKEND / "menu/views.py").read_text(encoding="utf-8")
        assert '_csv_safe(row["name"])' in src
        assert '_csv_safe(item["voided_by"] or "")' in src
        assert '_csv_safe(item["comped_by"] or "")' in src
        assert not re.search(r'writer\.writerow\(\["staff", row\["name"\]', src)
