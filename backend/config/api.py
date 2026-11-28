"""
Lightweight API helpers that live outside the tenant/public URL routing split.

health_view
-----------
Responds to GET /api/health/ with a JSON payload indicating the status of
each critical subsystem.  Used by uptime monitors (e.g. UptimeRobot, Coolify
health checks) and internal probes.

Response schema (authenticated callers — see A-49 note below)
  {
    "status": "ok" | "degraded" | "down",
    "checks": {
      "db":            {"ok": bool, "latency_ms": int | null},
      "cache":         {"ok": bool, "latency_ms": int | null},
      "celery":        {"ok": bool, "detail": str},
      "channel_layer": {"ok": bool, "detail": str},
      "media":         {"ok": bool, "detail": str}
    },
    "time": "<ISO-8601>",
    "schema": "<db schema name>",
    "tenant": {...} | null,
    "tzdata": {"ok": bool, "stale_zones": [...], "unknown_zones": [...],
              "tzdata_package": str | null, "detail": str}
  }

R7-11 tzdata probe
  A tenant timezone whose IANA rules have no UTC-offset transition in the next
  12 months is flagged in "tzdata" (stale_zones). The bundled tzdata is stale
  for such zones — e.g. Morocco's 2027 Ramadan dates were still unpublished
  upstream as of 2026-11-28, so Africa/Casablanca currently reads UTC+0 in
  Nov 2026 while real Morocco is UTC+1, shifting every money surface bucketed
  by tenant-local day by one hour at the boundary. This is a WARNING only: it
  never changes the overall status, never returns 503, and never blocks boot.
  The check is cached for one hour (the data only changes on a rebuild).


A-49 (RUN8 G3b): the endpoint stays public (uptime monitors / Coolify health
checks call it without credentials) but no longer leaks tenant identity or the
DB schema name to anonymous probers — ``schema`` and ``tenant`` are included
only when the caller is authenticated (session auth). Unauthenticated callers
still get the coarse ``status`` / ``checks`` / ``time`` payload and the same
200/503 policy, so existing health checks keep working unchanged. The view is
also throttled per client IP (HealthThrottle, scope "health", 60/min) so it
cannot be used as an amplification / scraping surface.

HTTP status policy
  200 — db + cache pass  (status "ok" or "degraded" for non-critical subsystems)
  503 — database is down (status "down")

  Celery, channel_layer, and media are non-critical (degraded, not down) because
  the app can serve HTTP requests without them. DB is the only hard-fail.

  No stack traces or credentials are included in any response body.

Celery probe
  A real broker ping requires a live worker, which is not available in dev/CI.
  Instead we check:
    1. Whether CELERY_BROKER_URL is configured. Empty = off by design ONLY
       outside production (DEBUG on): in production (DEBUG off) Celery is
       required — kepoli.E002 already hard-fails the deploy — so a missing
       broker at runtime is a fault -> ok=False (Wave M M-19).
    2. When configured, whether the cache-backed beat heartbeat key written by
       accounts.tasks.write_beat_heartbeat (every ~60s) is fresh. A MISSING or
       STALE heartbeat (older than ~180s) once the process is past its startup
       grace means beat/worker is down -> ok=False (degraded, non-critical).
    3. Wave M M-19: whether the WORKER heartbeat key written by
       cron.write_worker_heartbeat (every ~60s, cron queue) is fresh (<120s).
       A fresh beat heartbeat proves Beat runs; only the worker stamp proves a
       worker consumes the queue. Missing/stale past the grace -> ok=False.
  A missing heartbeat during the post-boot startup grace is tolerated (the first
  beat may not have landed yet) so a fresh deploy never produces a false alarm.

Channel-layer probe
  Issue a group_send to a throwaway group name and catch any exception.  When
  the channel layer is InMemoryChannelLayer (dev) this always succeeds.  When
  it is RedisChannelLayer a connection failure raises an exception.

Media probe
  Backend-aware (Wave M M-19). Local filesystem storage: MEDIA_ROOT must exist,
  be a directory, and be writable (os.access W_OK — no write/delete round-trip,
  so the probe stays fast and artefact-free). S3 storage (STORAGES default
  backend contains "s3"): HEAD the configured bucket via the storage backend
  (head_bucket) — the old local MEDIA_ROOT check was meaningless there because
  MEDIA_ROOT is not where files live under S3.
"""

import time

from django.core.cache import cache
from django.db import connection
from django.utils.timezone import now
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from accounts.throttles import HealthThrottle

# Process start (monotonic). Used as the health "start_period" grace: right after a fresh
# deploy the beat may not have written its first heartbeat yet, so a missing key during the
# grace window is NOT a fault. Once the process has been up longer than the grace, a missing
# or stale heartbeat means beat/worker is down -> degraded.
_PROCESS_START_MONOTONIC = time.monotonic()

# A heartbeat older than this (or absent past the grace window) means beat/worker is dead.
# Beat writes every 60s, so 180s tolerates two missed beats before flagging.
_CELERY_HEARTBEAT_STALE_SECONDS = 180
# Wave M M-19: the worker heartbeat (cron.write_worker_heartbeat, every 60s)
# must be fresher — 120s tolerates one missed run before flagging a dead worker.
_WORKER_HEARTBEAT_STALE_SECONDS = 120
# Grace after process boot before a missing/stale heartbeat is treated as a fault. Kept
# above the staleness threshold so the first beat (within 60s) always lands before the
# grace expires — a fresh deploy can never produce a false "degraded".
_CELERY_HEARTBEAT_START_GRACE_SECONDS = 240


# R7-11: tzdata staleness probe — cached 1h (the data only changes on a rebuild).
_TZDATA_CACHE_TTL_SECONDS = 3600
_tzdata_cache = {"at": None, "result": None}


def _zone_has_transition_within(tz_name, days=365):
    """True when the zone's UTC offset changes at least once in the next `days` days.

    Daily sampling: DST/Ramadan transitions are weeks apart, so a day step cannot
    miss one; the failure this guards is "no transition at all" (a stale tzdata
    that ends the zone's rule table). Raises ZoneInfoNotFoundError for an unknown
    zone name.
    """
    from datetime import datetime, timedelta, timezone as _dt_timezone
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(tz_name)
    start = datetime.now(_dt_timezone.utc)
    prev = start.astimezone(tz).utcoffset()
    probe = start
    for _ in range(days):
        probe = probe + timedelta(days=1)
        cur = probe.astimezone(tz).utcoffset()
        if cur != prev:
            return True
        prev = cur
    return False


def _tenant_timezones():
    """Distinct IANA timezones configured on tenant profiles (best-effort)."""
    zones = set()
    try:
        from django_tenants.utils import schema_context
        from tenancy.models import Profile, Tenant

        for schema in Tenant.objects.values_list("schema_name", flat=True):
            try:
                with schema_context(schema):
                    z = Profile.objects.values_list("timezone", flat=True).first()
                if z:
                    zones.add(str(z).strip())
            except Exception:
                continue
    except Exception:
        pass
    return sorted(z for z in zones if z)


def _check_tzdata() -> dict:
    """R7-11: warn (never fail) when a tenant timezone has no offset transition
    in the next 12 months. A stale tzdata shifts every money surface bucketed by
    tenant-local day. Best-effort and cached: any failure returns ok=True with a
    "check unavailable" detail so a broken probe can never 500 /api/health/ or
    flip the overall status.
    """
    now_mono = time.monotonic()
    cached = _tzdata_cache
    if cached["at"] is not None and now_mono - cached["at"] < _TZDATA_CACHE_TTL_SECONDS:
        return cached["result"]
    result = {
        "ok": True,
        "stale_zones": [],
        "unknown_zones": [],
        "tzdata_package": None,
        "detail": "tzdata current",
    }
    try:
        from importlib import metadata as _md

        try:
            result["tzdata_package"] = _md.version("tzdata")
        except Exception:
            result["tzdata_package"] = None
        stale, unknown = [], []
        for z in _tenant_timezones():
            try:
                if not _zone_has_transition_within(z):
                    stale.append(z)
            except Exception:
                unknown.append(z)
        result["stale_zones"] = stale
        result["unknown_zones"] = unknown
        if stale:
            result["ok"] = False
            result["detail"] = (
                "No UTC-offset transition in the next 12 months for: "
                + ", ".join(stale)
                + ". The bundled tzdata is stale for these zones — money "
                "surfaces bucketed by tenant-local day may be shifted at the "
                "boundary until IANA publishes the missing rules."
            )
        elif unknown:
            result["detail"] = "Could not evaluate: " + ", ".join(unknown)
    except Exception:
        result = {
            "ok": True,
            "stale_zones": [],
            "unknown_zones": [],
            "tzdata_package": None,
            "detail": "tzdata check unavailable",
        }
    cached["at"] = now_mono
    cached["result"] = result
    return result


def _check_db() -> dict:
    """Ping the database with a minimal query and measure round-trip time."""
    start = time.monotonic()
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
        latency_ms = round((time.monotonic() - start) * 1000)
        return {"ok": True, "latency_ms": latency_ms}
    except Exception:
        return {"ok": False, "latency_ms": None}


def _check_cache() -> dict:
    """Round-trip a sentinel value through the cache backend."""
    _KEY = "_health_probe"
    _VAL = "1"
    start = time.monotonic()
    try:
        cache.set(_KEY, _VAL, timeout=5)
        result = cache.get(_KEY)
        latency_ms = round((time.monotonic() - start) * 1000)
        return {"ok": result == _VAL, "latency_ms": latency_ms}
    except Exception:
        return {"ok": False, "latency_ms": None}


def _heartbeat_age_seconds(heartbeat) -> float | None:
    """Seconds since *heartbeat* (an ISO-8601 string or epoch number), or None if unparseable.

    The beat task writes ``now().isoformat()``; we also accept a bare epoch number for
    forward-compatibility. A negative age (clock skew) is clamped to 0.
    """
    if heartbeat is None:
        return None
    try:
        if isinstance(heartbeat, (int, float)):
            ts = float(heartbeat)
        else:
            from datetime import datetime
            ts = datetime.fromisoformat(str(heartbeat)).timestamp()
    except (ValueError, TypeError, OverflowError):
        return None
    from django.utils.timezone import now as _now
    age = _now().timestamp() - ts
    return max(0.0, age)


def _check_celery() -> dict:
    """
    Lightweight Celery/broker reachability check.

    Celery is OPT-IN (CELERY_BROKER_URL must be set).  When it is not set the
    broker is intentionally absent — that is not a fault, and we return ok with a
    ``celery_off`` detail (preserved verbatim so dev / no-broker prod-fallback never
    flips to degraded).

    When it IS set we check the cache-backed beat heartbeat key written by
    accounts.tasks.write_beat_heartbeat (every ~60s):
      * During the post-boot grace window a missing/stale key is tolerated (the first
        beat may not have landed yet) -> ok.
      * Once the process has been up past the grace, a MISSING or STALE heartbeat
        (older than the staleness threshold) means beat/worker is dead -> ok=False
        (the response treats celery as non-critical, so overall status is "degraded").
    """
    try:
        from django.conf import settings
        broker_url = (getattr(settings, "CELERY_BROKER_URL", "") or "").strip()
        if not broker_url:
            # Wave M M-19: "off by design" holds only outside production. In
            # production Celery is required (kepoli.E002 hard-fails the deploy
            # without it), so a missing broker at runtime is a fault.
            if getattr(settings, "DEBUG", False):
                return {"ok": True, "detail": "celery_off: CELERY_BROKER_URL not set (by design)"}
            return {"ok": False, "detail": "broker_missing: CELERY_BROKER_URL not set in production"}

        # The heartbeat is a CROSS-PROCESS signal: beat writes it, this web process reads it.
        # That only works through a SHARED cache (Redis). If the cache is a per-process
        # LocMemCache (e.g. an emergency SKIP_DEPLOY_CHECK single-process deploy where
        # CELERY_BROKER_URL is set but REDIS_URL is not, so CACHES fell back to locmem), the
        # web process can NEVER see beat's heartbeat — absence is not evidence of a dead beat,
        # so do not false-flag. (Normal prod can't hit this: kepoli.E001 hard-fails a
        # DEBUG=False boot without REDIS_URL.)
        cache_backend = str(
            (getattr(settings, "CACHES", {}).get("default", {}) or {}).get("BACKEND", "")
        ).lower()
        if "locmem" in cache_backend:
            return {"ok": True, "detail": "broker_configured: heartbeat unavailable (per-process cache; needs shared Redis)"}

        # Beat writes a heartbeat key every minute.  Stale/absent = worker / beat down.
        HEARTBEAT_KEY = "celery_beat_heartbeat"
        heartbeat = cache.get(HEARTBEAT_KEY)
        in_grace = (time.monotonic() - _PROCESS_START_MONOTONIC) < _CELERY_HEARTBEAT_START_GRACE_SECONDS

        if heartbeat is None:
            # Within the boot grace, an absent key is just "not written yet" — not a fault.
            if in_grace:
                return {
                    "ok": True,
                    "detail": "broker_configured: heartbeat key absent (within startup grace)",
                }
            return {
                "ok": False,
                "detail": "beat_down: heartbeat key absent past startup grace (beat/worker not running)",
            }

        age = _heartbeat_age_seconds(heartbeat)
        if age is None:
            # Key exists but is unparseable — treat as present (don't flap on a bad value).
            return {"ok": True, "detail": f"beat_ok: last_heartbeat={heartbeat}"}
        if age > _CELERY_HEARTBEAT_STALE_SECONDS and not in_grace:
            return {
                "ok": False,
                "detail": f"beat_stale: last_heartbeat={heartbeat} age={round(age)}s (beat/worker down?)",
            }
        # Wave M M-19: a fresh beat heartbeat proves Beat runs, not that a
        # worker consumes the queue. Require the worker stamp too (fresh <120s).
        worker_heartbeat = cache.get("celery_worker_heartbeat")
        if worker_heartbeat is None:
            if in_grace:
                return {
                    "ok": True,
                    "detail": f"beat_ok: last_heartbeat={heartbeat} (worker heartbeat not yet written — within startup grace)",
                }
            return {
                "ok": False,
                "detail": "worker_down: worker heartbeat key absent past startup grace (celery worker not running)",
            }
        worker_age = _heartbeat_age_seconds(worker_heartbeat)
        if worker_age is not None and worker_age > _WORKER_HEARTBEAT_STALE_SECONDS and not in_grace:
            return {
                "ok": False,
                "detail": f"worker_stale: last_worker_heartbeat={worker_heartbeat} age={round(worker_age)}s (celery worker down?)",
            }
        return {"ok": True, "detail": f"beat_ok: last_heartbeat={heartbeat}; worker_ok: last_worker_heartbeat={worker_heartbeat}"}
    except Exception as exc:
        return {"ok": False, "detail": f"error: {type(exc).__name__}"}


def _check_channel_layer() -> dict:
    """
    Probe the Django Channels channel layer by attempting a group_send.

    InMemoryChannelLayer (dev): always succeeds.
    RedisChannelLayer (prod): raises if Redis is unreachable.

    The probe is synchronous — it uses async_to_sync so it can run inside a
    regular Django view without starting an event loop from scratch.
    """
    try:
        from channels.layers import get_channel_layer
        layer = get_channel_layer()
        if layer is None:
            return {"ok": True, "detail": "channels_not_configured"}

        from asgiref.sync import async_to_sync

        async_to_sync(layer.group_send)(
            "_health_probe_group",
            {"type": "health.ping"},
        )
        return {"ok": True, "detail": "ok"}
    except ImportError:
        # channels not installed — not a fault (it is optional)
        return {"ok": True, "detail": "channels_not_installed"}
    except Exception as exc:
        return {"ok": False, "detail": f"error: {type(exc).__name__}"}


def _check_media_s3() -> dict:
    """Wave M M-19: HEAD the configured S3 bucket via the default storage backend.

    The local MEDIA_ROOT check is meaningless under S3 (files live in the
    bucket, not on disk), so probe the bucket itself instead.
    """
    try:
        from django.core.files.storage import storages
        storage = storages["default"]
        bucket = getattr(storage, "bucket_name", None)
        connection = getattr(storage, "connection", None)
        if not bucket or connection is None:
            return {"ok": False, "detail": "s3_unreachable: storage has no bucket/connection"}
        connection.meta.client.head_bucket(Bucket=bucket)
        return {"ok": True, "detail": "s3_ok: bucket reachable"}
    except Exception as exc:
        return {"ok": False, "detail": f"s3_unreachable: {type(exc).__name__}"}


def _check_media() -> dict:
    """
    Verify media storage is reachable — backend-aware (Wave M M-19).

    S3 (STORAGES default backend contains "s3"): HEAD the bucket via the
    configured storage. Local filesystem: MEDIA_ROOT must exist, be a
    directory, and be writable (os.access — no write/delete round-trip, so
    there are no artefacts and the probe is instantaneous).
    """
    try:
        from django.conf import settings
        # Backend detection must be a real string comparison: settings may be a
        # MagicMock in unit tests, whose attributes are truthy mocks — hence the
        # isinstance guards (a mock backend never matches "s3").
        storages_cfg = getattr(settings, "STORAGES", None) or {}
        default_cfg = storages_cfg.get("default", {}) if isinstance(storages_cfg, dict) else {}
        backend = default_cfg.get("BACKEND", "") if isinstance(default_cfg, dict) else ""
        if isinstance(backend, str) and "s3" in backend.lower():
            return _check_media_s3()
        media_root = getattr(settings, "MEDIA_ROOT", None)
        if not media_root:
            return {"ok": False, "detail": "MEDIA_ROOT not configured"}
        from pathlib import Path
        import os
        p = Path(media_root)
        if not p.exists():
            return {"ok": False, "detail": "MEDIA_ROOT does not exist"}
        if not p.is_dir():
            return {"ok": False, "detail": "MEDIA_ROOT is not a directory"}
        if not os.access(p, os.W_OK):
            return {"ok": False, "detail": "MEDIA_ROOT is not writable"}
        # Do NOT return the absolute path — it leaks server filesystem layout
        # to unauthenticated callers. Return a plain boolean instead.
        return {"ok": True, "detail": True}
    except Exception as exc:
        return {"ok": False, "detail": f"error: {type(exc).__name__}"}


@api_view(["GET"])
@permission_classes([AllowAny])
@throttle_classes([HealthThrottle])
def health_view(request):
    # NOTE: @api_view wraps the plain HttpRequest in a DRF Request. The default
    # authentication classes (SessionAuthentication) run, so request.user is the
    # logged-in user when a session cookie is present; AllowAny keeps the endpoint
    # public for uptime monitors (no credentials).
    # request.tenant proxies through to the underlying HttpRequest (set by the
    # tenant middleware on tenant hosts; None on the public host).
    db = _check_db()
    cache_check = _check_cache()
    celery_check = _check_celery()
    channel_check = _check_channel_layer()
    media_check = _check_media()

    # DB is the only hard-fail (the app cannot serve without it).
    # Cache, celery, channel_layer, and media are non-critical — degraded, not down.
    if not db["ok"]:
        overall = "down"
    elif not cache_check["ok"] or not celery_check["ok"] or not channel_check["ok"] or not media_check["ok"]:
        overall = "degraded"
    else:
        overall = "ok"

    http_status = 503 if overall == "down" else 200

    # A-49: tenant identity + DB schema name go only to authenticated callers.
    # Unauthenticated callers (uptime monitors, anonymous probers) get the coarse
    # status/checks/time payload only — same shape otherwise, same 200/503 policy,
    # so existing health checks keep working unchanged.
    # R7-11: tzdata staleness is a WARNING only — it never changes `overall`
    # (a stale zone must not flip the deploy health gate or the Docker
    # HEALTHCHECK); the flag lives in its own payload key.
    payload = {
        "status": overall,
        "checks": {
            "db": db,
            "cache": cache_check,
            "celery": celery_check,
            "channel_layer": channel_check,
            "media": media_check,
        },
        "tzdata": _check_tzdata(),
        "time": now().isoformat(),
    }
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        tenant = getattr(request, "tenant", None)
        payload["schema"] = getattr(connection, "schema_name", "unknown")
        payload["tenant"] = (
            {
                "id": getattr(tenant, "id", None),
                "slug": getattr(tenant, "slug", None),
                "name": getattr(tenant, "name", None),
            }
            if tenant
            else None
        )

    return Response(payload, status=http_status)
