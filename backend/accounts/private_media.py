"""Private media: driver KYC docs + delivery proof photos (21 Dec P0-4).

Stored files live under ``uploads/private/`` (legacy KYC/proof files under
``uploads/driver-docs/``). Neither prefix is publicly servable: nginx returns
404 for both and the Django DEBUG media handler refuses them. The only way
to read a file is a short-lived signed URL minted per view by an authorized
endpoint (platform admin for KYC, the driver for their own docs, the order
owner / tracking-token holder for proof). Every mint is audit-logged.

Token payload binds (kind, subject id, doc kind, storage path). The serve
view re-checks that the path is still the subject's CURRENT stored doc, so
replacing a document revokes outstanding signed URLs for the old file
(which is also deleted from storage on replace).

Residual: if default storage is a public S3 bucket, objects are still
reachable at their bucket URL by anyone who learns the UUID path; the
bucket must be private (or these prefixes ACL-denied) for the signed
endpoint to be the only door. Local filesystem + nginx is fully covered.
"""
import hashlib
import logging
import mimetypes
from urllib.parse import unquote, urlparse

from django.core import signing
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

logger = logging.getLogger(__name__)

PRIVATE_PREFIXES = ("uploads/private/", "uploads/driver-docs/")
SIGNED_URL_TTL_SECONDS = 300
_SALT = "kepoli-private-media-v1"

DOC_FIELDS = {
    "id": "driver_id_doc_url",
    "licence": "driver_licence_url",
    "insurance": "driver_insurance_url",
    "registration": "driver_registration_url",
}


def storage_path_from_url(url):
    """Storage-relative path for a stored media URL, or None.

    Accepts absolute or root-relative URLs whose path contains a private
    prefix; anything else (external CDN test URLs, blanks) returns None so
    callers never delete/serve files we do not own.
    """
    if not url:
        return None
    # Heavy55-D: judge the RESOLVED segments (the same judge
    # as is_private_media_path), not the literal prefix --
    # uploads//private, uploads/./private, UPLOADS/PRIVATE,
    # unicode-slash, fullwidth and zero-width spellings
    # were not recognised as our file, so delete-on-replace
    # left the old KYC/proof file in storage and mint /
    # revocation equality split across spellings. Return
    # the canonical storage-relative path; a traversal
    # that resolves OUT of the private prefix is not ours.
    parts = _normalised_path_parts(
        urlparse(str(url)).path or "",
        preserve_case=True)
    for idx in range(len(parts) - 2):
        pair = [s.lower() for s in parts[idx:idx + 2]]
        if pair in (["uploads", "private"],
                    ["uploads", "driver-docs"]):
            # Canonical prefix, filename case preserved.
            return "/".join(pair + parts[idx + 2:])
    return None


def _normalised_path_parts(path, preserve_case=False):
    """Lexically resolved, case-folded path segments.

    Heavy52-D: the guarded handler prefix-checked the raw path,
    so uploads/./private/, uploads//private/, public/../uploads/
    private/, UPLOADS/PRIVATE/, percent-encoded and trailing
    dot/space (Windows) spellings bypassed it while the static
    serve resolved them to the private file. Judge the resolved
    segments, never the raw spelling.
    """
    raw = str(path or "")
    for _ in range(3):
        decoded = unquote(raw)
        if decoded == raw:
            break
        raw = decoded
    # Heavy54-D: unicode slash spellings (fullwidth solidus,
    # division/fraction slash, fullwidth/reverse solidus)
    # dodged the segment split while some proxies/filesystems
    # normalise them to separators; judge the folded shape.
    for _slash in ("\uff0f", "\u2215", "\u2044", "\uff3c",
                   "\u29f5", "\u29f8", "\u29f6", "\u2571",
                   "\u29f7"):
        raw = raw.replace(_slash, "/")
    parts = []
    for seg in raw.replace("\\", "/").split("/"):
        # Heavy55-D: fullwidth segment letters
        # (\uff55\uff50\uff4c\uff4f\uff41\uff44\uff53) and
        # zero-width/format chars inside a segment
        # (pri\u200bvate) dodged the judge while proxies /
        # filesystems normalise them; NFKC + strip first
        # (fullwidth colon folds to the ADS colon too).
        import unicodedata as _ud

        seg = _ud.normalize("NFKC", seg)
        seg = "".join(
            c for c in seg
            if c not in "\u200b\u200c\u200d\ufeff\u2060"
            "\u00ad\u200e\u200f\u061c\u202a\u202b\u202c"
            "\u202d\u202e\u2064\u2066\u2067\u2068\u2069"
            "\u180e")
        # Heavy56-D: semicolon path params (private;/,
        # doc.jpg;param -- some proxies strip them), NUL/
        # control truncation (private%00/, doc.jpg%00.png
        # -- C-string layers stop at the NUL), unicode-
        # space padding (em-space segment) and the
        # ideographic full stop (private\u3002/) dodged the
        # segment judge / split canonical identity.
        seg = seg.replace("\u3002", ".").replace(
            "\uff61", ".")
        seg = seg.split("\x00", 1)[0]
        seg = "".join(c for c in seg if ord(c) >= 0x20
                      and ord(c) != 0x7f)
        shown = seg.split(":", 1)[0].split(";", 1)[0]
        shown = shown.strip()
        seg = shown.lower()
        # Heavy54-D: unicode hyphen spellings in driver-docs
        # (driver\u2010docs) dodged the segment judge.
        for _hyphen in ("\u2010", "\u2011", "\u2012",
                        "\u2013", "\u2014", "\u2015",
                        "\u2212", "\uff0d"):
            seg = seg.replace(_hyphen, "-")
            shown = shown.replace(_hyphen, "-")
        if seg in ("", "."):
            continue
        if seg == "..":
            if parts:
                parts.pop()
            continue
        seg = seg.rstrip(". ")
        shown = shown.rstrip(". ")
        # Heavy53-D: NTFS 8.3 short names (uploads/DRIVER~1/ for
        # driver-docs, private~1, uploads~1) resolve to the same
        # directory on a Windows filesystem but dodged the
        # segment judge. Judge the long-name reading.
        _mapped = {"driver~1": "driver-docs",
                   "private~1": "private",
                   "uploads~1": "uploads"}.get(seg)
        if _mapped is not None:
            seg = shown = _mapped
        # Heavy54-D: NTFS short names past ~1 (DRIVER~2 when a
        # sibling name took ~1) resolve the same way.
        import re as _re

        _short = _re.fullmatch(r"(driver|private|uploads)~\d+",
                               seg)
        if _short:
            seg = {"driver": "driver-docs"}.get(
                _short.group(1), _short.group(1))
            shown = seg
        if seg:
            parts.append(shown if preserve_case else seg)
    return parts


def is_private_media_path(path):
    # Next6-C: backslash form must not bypass the guarded handler.
    # Heavy52-D: resolved-segment judge (see above); the bare
    # directory (uploads/private) is private too.
    parts = _normalised_path_parts(path)
    return parts[:2] in (["uploads", "private"],
                         ["uploads", "driver-docs"])


def delete_stored_media(url):
    """Best-effort delete of a replaced private file. Returns True if gone."""
    rel = storage_path_from_url(url)
    if not rel:
        return False
    try:
        if default_storage.exists(rel):
            default_storage.delete(rel)
        return not default_storage.exists(rel)
    except Exception:
        logger.exception("private media delete failed path=%s", rel)
        return False


def _path_fingerprint(rel_path):
    return hashlib.sha256(rel_path.encode()).hexdigest()[:16]


def mint_signed_url(request, *, kind, subject_id, doc_kind, stored_url,
                    audit_action=None, audit_target="", audit_metadata=None):
    """Mint a short-lived signed URL for one private file; audit the mint.

    Returns None when the stored URL is not one of our private files.
    """
    rel = storage_path_from_url(stored_url)
    if not rel:
        return None
    payload = {
        "k": kind, "s": int(subject_id), "d": doc_kind,
        "p": rel, "f": _path_fingerprint(rel),
    }
    token = signing.dumps(payload, salt=_SALT, compress=True)
    if audit_action:
        try:
            from sales.audit import log_admin_action
            log_admin_action(
                action=audit_action, request=request,
                target_repr=audit_target or f"{kind}:{subject_id}:{doc_kind}",
                metadata={"doc_kind": doc_kind, "ttl_seconds": SIGNED_URL_TTL_SECONDS,
                          **(audit_metadata or {})},
            )
        except Exception:
            # Next6-C: KYC viewing is audit-or-nothing -- a mint that
            # cannot be logged must not hand out the document.
            logger.exception("private media audit mint failed kind=%s", kind)
            return None
    path = f"/api/private-media/{token}/"
    return request.build_absolute_uri(path) if request is not None else path


def _current_stored_url(payload):
    """The subject's current stored URL for this doc, or None.

    Proof photos live on the tenant-schema Order; the token carries the
    tenant schema so the serve view (public host possible) can resolve it.
    """
    kind, subject_id, doc_kind = payload.get("k"), payload.get("s"), payload.get("d")
    if kind == "driver_doc":
        field = DOC_FIELDS.get(doc_kind)
        if not field:
            return None
        from .models import Customer
        row = Customer.objects.filter(pk=subject_id).values_list(field, flat=True).first()
        return row or None
    if kind == "proof":
        schema = payload.get("schema") or ""
        from django_tenants.utils import schema_context
        from menu.models import Order
        try:
            with schema_context(schema):
                row = (Order.objects.filter(pk=subject_id)
                       .values_list("delivery_proof_photo_url", flat=True).first())
        except Exception:
            return None
        return row or None
    return None


def mint_proof_url(request, *, order, tenant_schema, viewer):
    rel = storage_path_from_url(getattr(order, "delivery_proof_photo_url", ""))
    if not rel:
        return None
    payload = {
        "k": "proof", "s": int(order.pk), "d": "proof", "p": rel,
        "f": _path_fingerprint(rel), "schema": tenant_schema or "",
    }
    token = signing.dumps(payload, salt=_SALT, compress=True)
    # Order-status polling re-mints every few seconds; audit at most once
    # per order+viewer per TTL window so the log stays meaningful.
    try:
        from django.core.cache import cache
        if not cache.add(
                f"proof-mint-audit:{tenant_schema or ''}:{order.pk}:{viewer}",
                1, SIGNED_URL_TTL_SECONDS):
            path = f"/api/private-media/{token}/"
            return request.build_absolute_uri(path) if request is not None else path
    except Exception:
        # Cache down: fall through and audit this mint directly.
        pass
    try:
        from sales.audit import log_admin_action
        from sales.models import AdminAuditLog
        # request=None: the viewer is a Customer principal, not a User;
        # passing it would make the audit actor FK unresolvable.
        log_admin_action(
            action=AdminAuditLog.Actions.DELIVERY_JOB_PII_VIEWED,
            request=None,
            target_repr=f"proof:{tenant_schema or ''}:order:{order.pk}",
            metadata={"doc_kind": "proof", "viewer": viewer,
                      "tenant_schema": tenant_schema or "",
                      "ttl_seconds": SIGNED_URL_TTL_SECONDS},
        )
    except Exception:
        # Next7-C: audit-or-nothing, KYC parity -- a proof mint that
        # cannot be logged hands out no URL (was swallowed).
        logger.exception("proof media audit mint failed order=%s", order.pk)
        return None
    path = f"/api/private-media/{token}/"
    return request.build_absolute_uri(path) if request is not None else path


class PrivateMediaServeView(APIView):
    """GET /api/private-media/<token>/ — the signed URL itself is the
    credential (300s, bound to subject+doc+path, revoked on replace)."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @property
    def throttle_classes(self):
        from .throttles import PrivateMediaThrottle
        return [PrivateMediaThrottle]

    def get(self, request, token):
        try:
            payload = signing.loads(token, salt=_SALT,
                                    max_age=SIGNED_URL_TTL_SECONDS)
        except signing.BadSignature:
            raise Http404
        rel = payload.get("p") or ""
        if not is_private_media_path(rel) or ".." in rel.split("/"):
            raise Http404
        if payload.get("f") != _path_fingerprint(rel):
            raise Http404
        # Revocation: the file must still be the subject's current doc.
        current = _current_stored_url(payload)
        if storage_path_from_url(current) != rel:
            raise Http404
        try:
            fh = default_storage.open(rel, "rb")
        except Exception:
            raise Http404
        content_type = mimetypes.guess_type(rel)[0] or "application/octet-stream"
        resp = FileResponse(fh, content_type=content_type)
        resp["Cache-Control"] = "private, no-store"
        resp["X-Content-Type-Options"] = "nosniff"
        resp["Content-Security-Policy"] = "default-src 'none'; sandbox"
        return resp


class AdminDriverDocViewUrlView(APIView):
    """GET /api/admin/drivers/<id>/docs/<kind>/view/ — platform admin mints
    a 300s signed URL for ONE driver document. List payloads carry no URLs."""

    @property
    def permission_classes(self):
        from sales.permissions import IsPlatformAdmin
        return [IsPlatformAdmin]

    @property
    def throttle_classes(self):
        # Next3-C: KYC mint follows the admin PII pattern (was the
        # one unthrottled admin PII surface).
        from .throttles import AdminPIIThrottle
        return [AdminPIIThrottle]

    def get(self, request, driver_id, kind):
        field = DOC_FIELDS.get(kind)
        if not field:
            return Response({"detail": "Unknown document kind.", "code": "bad_kind"},
                            status=status.HTTP_400_BAD_REQUEST)
        from django.db.models import Q
        from .models import Customer
        # Next5-C: a REJECTED applicant (is_driver forced False) must
        # stay reviewable for appeal/re-approval; a plain customer
        # with no driver history still 404s.
        driver = Customer.objects.filter(
            Q(is_driver=True) | Q(driver_rejected_at__isnull=False),
            pk=driver_id).first()
        if driver is None:
            return Response({"detail": "Driver not found.", "code": "not_found"},
                            status=status.HTTP_404_NOT_FOUND)
        stored = getattr(driver, field) or ""
        if not stored:
            return Response({"detail": "Document not uploaded.", "code": "no_document"},
                            status=status.HTTP_404_NOT_FOUND)
        from sales.models import AdminAuditLog
        url = mint_signed_url(
            request, kind="driver_doc", subject_id=driver.id, doc_kind=kind,
            stored_url=stored,
            audit_action=AdminAuditLog.Actions.CAR_DOCS_VIEWED,
            audit_target=f"driver:{driver.id}:doc:{kind}",
            audit_metadata={"viewer": "platform_admin"},
        )
        if not url:
            return Response({"detail": "Document unavailable.", "code": "no_document"},
                            status=status.HTTP_404_NOT_FOUND)
        return Response({"url": url, "expires_in": SIGNED_URL_TTL_SECONDS})


class DriverOwnDocViewUrlView(APIView):
    """GET /api/driver/docs/<kind>/view/ — driver mints a signed URL for
    their OWN document (customer session, is_driver)."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @property
    def throttle_classes(self):
        from .throttles import RideDriverThrottle
        return [RideDriverThrottle]

    def get(self, request, kind):
        from accounts.authentication import session_customer_id
        # Heavy55-D: layered session mints no own-doc URL.
        customer_id = session_customer_id(request.session)
        if customer_id is None:
            return Response({"detail": "Customer session required."},
                            status=status.HTTP_401_UNAUTHORIZED)
        field = DOC_FIELDS.get(kind)
        if not field:
            return Response({"detail": "Unknown document kind.", "code": "bad_kind"},
                            status=status.HTTP_400_BAD_REQUEST)
        from django.db.models import Q
        from .models import Customer
        # Next5-C: rejected applicants can still view their OWN docs.
        driver = Customer.objects.filter(
            Q(is_driver=True) | Q(driver_rejected_at__isnull=False),
            pk=customer_id).first()
        # Next2-C: suspended accounts hold no session, own docs too.
        if driver is not None and getattr(driver, "is_suspended", False) is True:
            return Response({"detail": "Account suspended.",
                             "code": "account_suspended"},
                            status=status.HTTP_403_FORBIDDEN)
        if driver is None:
            return Response({"detail": "Driver account not found."},
                            status=status.HTTP_403_FORBIDDEN)
        stored = getattr(driver, field) or ""
        if not stored:
            return Response({"detail": "Document not uploaded.", "code": "no_document"},
                            status=status.HTTP_404_NOT_FOUND)
        from sales.models import AdminAuditLog
        url = mint_signed_url(
            request, kind="driver_doc", subject_id=driver.id, doc_kind=kind,
            stored_url=stored,
            audit_action=AdminAuditLog.Actions.CAR_DOCS_VIEWED,
            audit_target=f"driver:{driver.id}:doc:{kind}",
            audit_metadata={"viewer": "driver_self"},
        )
        if not url:
            return Response({"detail": "Document unavailable.", "code": "no_document"},
                            status=status.HTTP_404_NOT_FOUND)
        return Response({"url": url, "expires_in": SIGNED_URL_TTL_SECONDS})


def guarded_media_serve(request, path, document_root=None):
    """Django media handler (DEBUG / SERVE_MEDIA_FROM_DJANGO) that refuses
    private prefixes — the stored KYC/proof path is 404 even in dev.
    Prod nginx carries the same 404 locations."""
    if is_private_media_path(path):
        raise Http404
    from django.views.static import serve as _serve
    return _serve(request, path, document_root=document_root)
