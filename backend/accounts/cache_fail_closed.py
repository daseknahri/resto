"""Fail-closed cache helpers for auth lockouts (M-13, round 13 group 2).

Why this module exists
-----------------------
``CACHES`` is configured with ``IGNORE_EXCEPTIONS=True`` (django-redis), so
when Redis is unreachable the cache methods do NOT raise: ``cache.get``
returns its default, ``cache.add`` / ``cache.incr`` / ``cache.has_key``
return ``None``. Code that reads a lockout counter with
``cache.get(key) or 0`` therefore sees "no failures" during an outage and
lets brute-force attempts through — every cache-backed lockout in the auth
path failed OPEN, exactly when the platform is degraded.

These helpers make the outage *observable*:

* ``cache.has_key`` / ``cache.add`` / ``cache.incr`` return ``None`` ONLY on
  a swallowed backend error (on success they return a bool / int), so a
  ``None`` result is proof the cache is down.
* ``cache.get`` cannot distinguish "key absent" from "backend down" (both
  yield the default), so every read here is preceded by a ``has_key`` probe.

On a detected outage the helpers raise :class:`CacheUnavailable`; call sites
refuse the auth attempt (503 / lockout) and the outage is logged at error
level so it surfaces in Sentry instead of silently degrading.

The helpers are backend-agnostic: under LocMemCache (tests, dev without
REDIS_URL) ``has_key`` / ``add`` / ``incr`` never return ``None``, so the
fail-closed path never triggers there.
"""

import logging

logger = logging.getLogger("app.auth_lockout")


class CacheUnavailable(Exception):
    """The cache backend is unreachable; the caller must refuse the attempt."""


def _unavailable(where: str, exc: BaseException | None = None) -> CacheUnavailable:
    # Alert: a cache outage on an auth path is a security-relevant event, not
    # a routine miss — log it at error level (Sentry) with the traceback.
    if exc is not None:
        logger.error("auth lockout cache unavailable at %s: %s", where, exc, exc_info=True)
    else:
        logger.error("auth lockout cache unavailable at %s (swallowed backend error)", where)
    return CacheUnavailable("cache unavailable at %s" % where)


def cache_has_key(cache, key: str, *, where: str) -> bool:
    """has_key that raises CacheUnavailable when the backend is down."""
    try:
        present = cache.has_key(key)
    except Exception as exc:  # noqa: BLE001 - any backend error fails closed
        raise _unavailable(where, exc) from exc
    if present is None:
        # django-redis with IGNORE_EXCEPTIONS=True swallows the connection
        # error and returns None — the ONLY case that yields None.
        raise _unavailable(where)
    return bool(present)


def cache_counter(cache, key: str, *, where: str) -> int:
    """Read an integer counter; 0 when absent. Raises CacheUnavailable on outage."""
    if not cache_has_key(cache, key, where=where):
        return 0
    try:
        value = cache.get(key)
    except Exception as exc:  # noqa: BLE001
        raise _unavailable(where, exc) from exc
    if value is None:
        # Expired between the probe and the read — the window is over.
        return 0
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        # A corrupt counter must never read as "no failures".
        raise _unavailable(where, exc) from exc


def cache_incr_fixed_window(cache, key: str, ttl_seconds: int, *, where: str) -> int:
    """Atomic fixed-window increment (cache.add + cache.incr).

    Mirrors the existing R7a pattern: ``add`` sets the key to 0 with the full
    TTL only on the first call in the window (a no-op afterwards, so the TTL
    stays anchored at the first failure); ``incr`` is the atomic server-side
    increment. Raises CacheUnavailable when the backend is down.
    """
    try:
        added = cache.add(key, 0, ttl_seconds)
    except Exception as exc:  # noqa: BLE001
        raise _unavailable(where, exc) from exc
    if added is None:
        raise _unavailable(where)
    try:
        value = cache.incr(key)
    except Exception as exc:  # noqa: BLE001
        raise _unavailable(where, exc) from exc
    if value is None:
        raise _unavailable(where)
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise _unavailable(where, exc) from exc


def cache_read(cache, key: str, *, where: str):
    """Read a cache entry, distinguishing absent from unreachable.

    Returns ``(True, value)`` when the key exists, ``(False, None)`` when it
    does not. Raises CacheUnavailable when the backend is down.
    """
    if not cache_has_key(cache, key, where=where):
        return False, None
    try:
        value = cache.get(key)
    except Exception as exc:  # noqa: BLE001
        raise _unavailable(where, exc) from exc
    if value is None:
        # Expired between the probe and the read.
        return False, None
    return True, value


def cache_store(cache, key: str, value, timeout: int, *, where: str) -> None:
    """Store a value, verifying it stuck. Raises CacheUnavailable on outage.

    ``cache.set`` has no portable success signal (BaseCache.set returns None
    on success too), so the write is verified with a has_key probe afterwards.
    """
    try:
        cache.set(key, value, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        raise _unavailable(where, exc) from exc
    if not cache_has_key(cache, key, where=where):
        # The set was swallowed (or the key vanished instantly) — refuse
        # rather than claiming the write happened.
        raise _unavailable(where)


def cache_delete_best_effort(cache, key: str) -> None:
    """Best-effort delete (clearing a counter is never security-critical)."""
    try:
        cache.delete(key)
    except Exception:  # noqa: BLE001
        pass
