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

R7-11 tzdata probe (corrected R8-15 — see the R7-11 overturn note in the
round-8 hunt file)
  Morocco is permanent UTC+0 since 2026-09-20 (Decree 2.26.530, IANA tzdata
  2026c) — ZoneInfo("Africa/Casablanca") reading UTC+0 in Nov 2026 is
  CORRECT, not stale, and no money bucket is one hour off. A tenant timezone
  is flagged in "tzdata" (stale_zones) only when its rules look exhausted
  while it is still rule-driven: no offset transition in the next 12 months
  but one in the preceding 12 (see _zone_is_stale). Zones with no transition
  in either direction for 24 months are permanent by decree, not stale, and
  known-permanent zones (Africa/Casablanca, Africa/El_Aaiun) are allow-listed
  outright. An empty zone list fails LOUD (ok False, "no tenant timezones
  configured") — the old code reported "tzdata current" while evaluating
  zero zones. This is a WARNING only: it never changes the overall status,
  never returns 503, and never blocks boot. The check is cached for one hour
  (the data only changes on a rebuild).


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

import logging
import time

from django.core.cache import cache
from django.db import connection, transaction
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

# R11-I3: bound on the health-check DB probe. SELECT 1 itself is sub-ms on a
# warm connection (burst profile 4 Dec 2026, local PG: cold first call ~375 ms
# for connection setup, then ~0 ms; cache/heartbeat reads ~0 ms) - the live
# 2 s p50 is connection setup under contention, not the query. 2 s is ~100x
# the warm-query cost: a check slower than this is wedged, not slow. The
# timeout bounds statement EXECUTION only; connection establishment is
# bounded by the DSN connect_timeout (none is set - out of scope here).
_HEALTH_DB_STATEMENT_TIMEOUT_SECONDS = 2


logger = logging.getLogger(__name__)

# R7-11: tzdata staleness probe — cached 1h (the data only changes on a rebuild).
# R9-26: the empty-list failure is NOT cached (see _check_tzdata) -- a transient
# enumeration failure must not stay loud for an hour after recovery.
_TZDATA_CACHE_TTL_SECONDS = 3600
_tzdata_cache = {"at": None, "result": None}

# R12-P09: schema-validity probe - cached 1h per schema, mirroring
# _check_tzdata. Only evaluated results are cached; a failed probe
# (schema_ok False) is re-checked on the next request, never cached.
_SCHEMA_PROBE_CACHE_TTL_SECONDS = 3600
_schema_probe_cache = {"at": None, "schema": None, "result": None}

# R12-P09: the tables the app cannot serve without. TENANT-schema tables
# ONLY (menu is the only real tenant app - accounts/tenancy/sales are
# SHARED_APPS, so their tables exist only in the public schema and must
# never be probed here, or every tenant host would report degraded).
# Keep to <=5 tables, landed schema only, never enumerating tenant schemas.
_SCHEMA_PROBE_TABLES = ("menu_order", "menu_orderitem", "menu_dish", "menu_category")


def _zone_has_transition_within(tz_name, days=365):
    """True when the zone's UTC offset changes at least once in the next `days` days.

    Daily sampling: DST/Ramadan transitions are weeks apart, so a day step cannot
    miss one. This is the forward half of the staleness criterion (see
    _zone_is_stale) — on its own it cannot tell a stale rule table from a zone
    that went permanent by decree. Raises ZoneInfoNotFoundError for an unknown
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


# R8-15: zones whose IANA rules ended by decree, not by stale data. Morocco
# moved to permanent UTC+0 on 2026-09-20 (Decree 2.26.530, IANA tzdata
# 2026c): Africa/Casablanca and Africa/El_Aaiun will never transition again,
# so "no transition in 12 months" is their steady state, not staleness.
# Reviewed on each tzdata bump — add a zone here only with a cited
# decree/IANA entry behind it.
_PERMANENT_ZONES = frozenset({"Africa/Casablanca", "Africa/El_Aaiun"})


def _zone_has_transition_in_past(tz_name, days=365):
    """True when the zone's UTC offset changed at least once in the preceding
    `days` days. Mirror of _zone_has_transition_within, sampling backwards.
    Raises ZoneInfoNotFoundError for an unknown zone name.
    """
    from datetime import datetime, timedelta, timezone as _dt_timezone
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(tz_name)
    end = datetime.now(_dt_timezone.utc)
    prev = end.astimezone(tz).utcoffset()
    probe = end
    for _ in range(days):
        probe = probe - timedelta(days=1)
        cur = probe.astimezone(tz).utcoffset()
        if cur != prev:
            return True
        prev = cur
    return False


def _zone_is_stale(tz_name):
    """True when a zone's IANA rules look exhausted while it is still
    rule-driven: no offset transition in the next 12 months, but one in the
    preceding 12 — its rules just ran out. A zone with no transition in
    either direction for 24 months is permanent by decree, not stale.
    Known-permanent zones (see _PERMANENT_ZONES) never flag.
    Raises ZoneInfoNotFoundError for an unknown zone name.
    """
    if tz_name in _PERMANENT_ZONES:
        return False
    return (not _zone_has_transition_within(tz_name)) and _zone_has_transition_in_past(tz_name)


# R8-15: enumeration failures from the last _tenant_timezones() call, surfaced
# in _check_tzdata's detail. Reset by _check_tzdata before each enumeration.
_tenant_timezone_errors = []


def _tenant_timezones():
    """Distinct IANA timezones configured on tenant profiles."""
    zones = set()
    try:
        from tenancy.models import Profile

        # R8-15: Profile lives in SHARED_APPS, so public.tenancy_profile is ONE
        # shared table — there is no per-tenant profile table to enumerate.
        # The old code looped over tenant schemas and read Profile inside each
        # schema_context, which re-read the same first public row once per
        # tenant (public stays in the search_path) and swallowed every
        # failure, so the check evaluated zero zones in production while
        # reporting "current". Read the shared table directly, once,
        # distinct. A read failure is logged (never swallowed) and recorded
        # in _tenant_timezone_errors so _check_tzdata can say so instead of
        # reporting an empty list as clean.
        for z in Profile.objects.values_list("timezone", flat=True).distinct():
            # Next143 C: a padded stored tz reads
            # unconfigured everywhere else, so it is
            # not a configured zone here either.
            if isinstance(z, str) and 1 <= len(z) <= 64 \
                    and z == z.strip():
                zones.add(z)
    except Exception:
        logger.exception("tzdata check: could not read tenant timezones")
        _tenant_timezone_errors.append("profile-read")
    return sorted(zones)


def _check_tzdata() -> dict:
    """R8-15: warn (never fail the overall status) when a tenant timezone's
    IANA rules look exhausted, and fail LOUD when the check evaluated
    nothing at all.

    An empty zone list means the check ran on zero zones — the old code
    returned ok=True / "tzdata current" for that case, so the monitor
    reported health while evaluating nothing (live production proved it:
    tzdata 2026.6, Casablanca provably transition-free for 365 days, yet
    stale_zones == []). Empty now returns ok=False with detail "no tenant
    timezones configured — check unevaluated". This is the tzdata sub-check
    only: like a stale zone, it never changes the overall /api/health/
    status and never returns 503 (see health_view).

    Staleness (see _zone_is_stale): a zone is stale only when its rules ran
    out while it is still rule-driven — a transition in the preceding 12
    months but none in the next 12. Zones with no transition in either
    direction for 24 months are permanent by decree, not stale, and
    known-permanent zones (Morocco, Decree 2.26.530 / IANA 2026c) are
    allow-listed outright, so Casablanca never false-positives.

    Best-effort and cached: any failure inside the evaluation returns a
    "check unavailable" detail so a broken probe can never 500
    /api/health/ — but an EMPTY zone list is not a failure of the probe,
    it is a failure of the input, and that fails loud (ok=False above).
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
        # Reset the enumeration-error record before the (possibly patched)
        # _tenant_timezones() runs, so a stale record from an earlier call
        # can never leak into this verdict.
        _tenant_timezone_errors.clear()
        zones = _tenant_timezones()
        if not zones:
            # R8-15: fail loud — zero zones evaluated is not "current".
            # R9-26: do NOT cache this verdict. _tenant_timezones() also
            # returns [] on a transient read failure, and caching that for
            # the full 1-hour TTL would keep tzdata.ok == False for up to
            # 60 minutes after the database recovered. The enumeration is
            # one cheap DISTINCT query, so the next poll simply re-runs it;
            # only the normal evaluated verdict below is cached.
            result["ok"] = False
            detail = "no tenant timezones configured — check unevaluated"
            if _tenant_timezone_errors:
                detail += "; enumeration failed: " + ", ".join(_tenant_timezone_errors)
            result["detail"] = detail
            return result
        stale, unknown = [], []
        for z in zones:
            try:
                if _zone_is_stale(z):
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


def _probe_schema(cursor):
    """R12-P09: verify the core tenant tables exist in the landed schema.

    Returns (schema_ok, missing_tables). Never raises: a probe error
    reports schema_ok False with every table unproven (degraded, never
    down - the SELECT 1 above already proved connectivity). On the
    public host the probe is skipped (tenant tables do not exist there)
    and the schema is reported ok. Only an evaluated ok result is
    cached, keyed by schema name; a failed probe is re-checked on the
    next request.
    """
    schema = getattr(connection, "schema_name", None)
    if schema == "public":
        return True, []
    now_mono = time.monotonic()
    cached = _schema_probe_cache
    if (
        cached["at"] is not None
        and cached["schema"] == schema
        and now_mono - cached["at"] < _SCHEMA_PROBE_CACHE_TTL_SECONDS
    ):
        return cached["result"]
    try:
        cursor.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = current_schema() AND table_name = ANY(%s)",
            [list(_SCHEMA_PROBE_TABLES)],
        )
        found = {row[0] for row in cursor.fetchall()}
        missing = [t for t in _SCHEMA_PROBE_TABLES if t not in found]
        result = (not missing, missing)
    except Exception:
        return False, list(_SCHEMA_PROBE_TABLES)
    if result[0]:
        cached["at"] = now_mono
        cached["schema"] = schema
        cached["result"] = result
    return result


def _check_db() -> dict:
    """Ping the database with a minimal query and measure round-trip time.

    R11-I3: the probe runs under a statement timeout (SET LOCAL inside an
    explicit transaction, so the setting dies with the transaction and never
    leaks onto the connection) - a wedged DB fails fast with ok=False
    instead of hanging the health-check thread. Response shape is additive:
    {"ok": bool, "latency_ms": int | None} plus (R12-P09) "schema_ok" and
    "missing_tables" when the probe ran; the failure shape stays exactly
    {"ok": False, "latency_ms": None} with no schema keys.

    R12-P09: SELECT 1 proves connectivity, not schema validity. After it,
    _probe_schema verifies a small fixed set of tenant tables in the
    landed schema (public host: skipped, schema_ok True). A failed probe
    is degraded-only (health_view), never down; a failed probe is never
    cached, an evaluated one is cached 1h per schema.
    """
    start = time.monotonic()
    try:
        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(
                    f"SET LOCAL statement_timeout = '{_HEALTH_DB_STATEMENT_TIMEOUT_SECONDS}s'"
                )
                cursor.execute("SELECT 1")
                schema_ok, missing_tables = _probe_schema(cursor)
        latency_ms = round((time.monotonic() - start) * 1000)
        return {"ok": True, "latency_ms": latency_ms, "schema_ok": schema_ok, "missing_tables": missing_tables}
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
    # R12-P09: a failed schema probe is degraded too (one tenant broken is not
    # a platform outage); it never flips overall to down on its own.
    if not db["ok"]:
        overall = "down"
    elif not db.get("schema_ok", True) or not cache_check["ok"] or not celery_check["ok"] or not channel_check["ok"] or not media_check["ok"]:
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
    else:
        # R12-P09: table names are schema internals - anonymous callers keep
        # the schema_ok boolean but never the missing_tables list.
        payload["checks"]["db"] = {
            k: v for k, v in db.items() if k != "missing_tables"
        }

    return Response(payload, status=http_status)
