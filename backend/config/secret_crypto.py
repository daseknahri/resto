"""Fernet encryption for reversible secrets at rest (heavy29-D).

Push subscription auth secrets must be reversible (pywebpush needs the
raw value), so they cannot be hashed like bearer tokens -- encrypt
them instead, same pattern as the heavy28-D TOTP secret. Key:
PUSH_SECRET_ENCRYPTION_KEY (a Fernet key) when set in host env, else
derived from SECRET_KEY. A DB-only leak no longer yields usable push
credentials; DB + key custody is the residual (set the dedicated key
in host env, keep it out of DB backups). Rotating the key breaks
stored subscriptions -- they fail to send and browsers re-register.
"""
from __future__ import annotations

import base64
import hashlib

_PREFIX = "enc:v1:"


def _fernet():
    from cryptography.fernet import Fernet
    from django.conf import settings

    configured = str(
        getattr(settings, "PUSH_SECRET_ENCRYPTION_KEY", "") or ""
    ).strip()
    if configured:
        return Fernet(configured.encode("utf-8"))
    derived = hashlib.sha256(
        f"push-secret:{settings.SECRET_KEY}".encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt_push_auth(raw) -> str:
    raw = str(raw or "")
    if not raw:
        return ""
    if raw.startswith(_PREFIX):
        return raw
    token = _fernet().encrypt(raw.encode("utf-8")).decode("utf-8")
    return f"{_PREFIX}{token}"


def decrypt_push_auth(stored) -> str:
    stored = str(stored or "")
    if not stored:
        return ""
    if not stored.startswith(_PREFIX):
        return stored  # legacy plaintext row, pre-heavy29-D
    try:
        return _fernet().decrypt(
            stored[len(_PREFIX):].encode("utf-8")).decode("utf-8")
    except Exception:  # noqa: BLE001 - wrong/rotated key: unusable sub
        return ""

