"""Single authoritative driver-work predicate (21 Dec 2026 hardening).

Verification state is the authority, not the legacy ``driver_approved``
flag alone: a driver whose papers/identity changed goes back to
``pending`` and must not go online, see the pool, accept/claim a job or
ride, or be manually/frozen assigned until an admin re-approves — even
while ``driver_approved`` is still True. Papers completeness (when
``DRIVER_PAPERS_REQUIRED``) and licence/insurance expiry gate the same
paths. Override reasons may waive online/GPS, never this predicate.

Legacy grandfathering, deliberate: an approved driver whose
verification status is still ``none`` (pre-status rows; dispatch has
always allowed them and register heals them to ``approved``) and a null
licence/insurance expiry (not recorded) are not blocked here. New
approvals require future expiries (admin approve / car-approve), so the
null-expiry population only shrinks.
"""
from __future__ import annotations


def _paper_present(value) -> bool:
    # Next16 C carried (KYC audit): a whitespace-only URL counted
    # as a present document. Blank-after-strip is missing.
    return isinstance(value, str) and bool(value.strip())


def papers_state(customer) -> dict:
    return {
        "id": _paper_present(getattr(customer, "driver_id_doc_url", "")),
        "licence": _paper_present(getattr(customer, "driver_licence_url", "")),
        "insurance": _paper_present(
            getattr(customer, "driver_insurance_url", "")),
        "registration": _paper_present(
            getattr(customer, "driver_registration_url", "")),
    }


def papers_required() -> bool:
    from django.conf import settings as _cfg
    return bool(getattr(_cfg, "DRIVER_PAPERS_REQUIRED", True))


def papers_missing(customer) -> list:
    if not papers_required():
        return []
    return [k for k, v in papers_state(customer).items() if not v]


def _expiry_date(value):
    """Normalize a stored paper expiry to a date, or None.

    Next17 C fresh: papers_expired compared the raw value against
    today, so a datetime/ISO-string expiry (import/JSON drift)
    raised TypeError and crashed every can-work gate. A datetime
    reads as its date and an ISO string parses; anything else
    present-but-unparseable returns the _INVALID_EXPIRY sentinel
    (counts as expired -- fail closed). Null/blank stays None:
    the deliberate legacy grandfathering, unchanged."""
    from datetime import date, datetime

    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            return _INVALID_EXPIRY
    return _INVALID_EXPIRY


_INVALID_EXPIRY = object()


def papers_expired(customer) -> list:
    from django.utils import timezone
    today = timezone.localdate()
    expired = []
    for name, raw in (
            ("licence", getattr(customer, "driver_licence_expiry", None)),
            ("insurance", getattr(customer, "driver_insurance_expiry", None)),
    ):
        exp = _expiry_date(raw)
        if exp is _INVALID_EXPIRY or (exp is not None and exp < today):
            expired.append(name)
    return expired


def driver_can_work(customer, *, require_online=False):
    """Return (ok, code, extra) — code/extra shape the API refusal."""
    if customer is None or not getattr(customer, "is_driver", False):
        return False, "driver_not_approved", {}
    if getattr(customer, "is_suspended", False) or \
            getattr(customer, "driver_verification_status", "") == "suspended":
        return False, "driver_suspended", {}
    status = getattr(customer, "driver_verification_status", "") or "none"
    if status not in ("approved", "none") or not getattr(customer, "driver_approved", False):
        return False, "pending_approval", {}
    missing = papers_missing(customer)
    if missing:
        return False, "papers_incomplete", {"missing": missing}
    expired = papers_expired(customer)
    if expired:
        return False, "papers_expired", {"expired": expired}
    if require_online and not getattr(customer, "is_driver_online", False):
        return False, "driver_offline", {}
    return True, "", {}


def can_work_qs(qs):
    """Filter a Customer queryset to drivers passing driver_can_work
    (online not required; callers add it when the surface needs it)."""
    from django.utils import timezone
    qs = qs.filter(
        is_driver=True,
        driver_approved=True,
        is_suspended=False,
        driver_verification_status__in=("approved", "none"),
    )
    if papers_required():
        # Next16 C carried: whitespace-only URLs are blank papers.
        qs = (qs.exclude(driver_id_doc_url__regex=r"^\s*$")
                .exclude(driver_licence_url__regex=r"^\s*$")
                .exclude(driver_insurance_url__regex=r"^\s*$")
                .exclude(driver_registration_url__regex=r"^\s*$"))
    today = timezone.localdate()
    return (qs.exclude(driver_licence_expiry__lt=today)
              .exclude(driver_insurance_expiry__lt=today))
