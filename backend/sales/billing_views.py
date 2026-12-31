"""Self-signup auto-provision + cash/bank-transfer billing API (16-17 Dec 2026).

POST /api/public/signup/            public restaurant signup -> owner +
                                    tenant provisioned immediately, 14-day
                                    trial, first cash invoice issued.
GET  /api/owner/billing/            owner billing state (trial countdown,
                                    amount due, cash instructions, WhatsApp).
GET  /api/admin/billing/invoices/   platform-admin cash ledger.
POST /api/admin/billing/invoices/<id>/record-cash/
                                    admin records a received payment
                                    (method cash|bank_transfer, audit).
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import os
import re
import urllib.parse
import urllib.request
import json as jsonlib
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core import signing
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.text import slugify
from django_tenants.utils import get_public_schema_name, schema_context
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from accounts.phone import normalize_e164
from tenancy.models import Plan, Profile, Tenant
from tenancy.tiering import (
    canonical_plan_code,
    external_plan_code,
    plan_not_sellable_reason,
    product_code_for_plan,
)

from .billing import (
    TRIAL_DAYS,
    heal_invoice_amount,
    heal_invoice_period,
    record_payment,
    reissue_invoice,
    reverse_payment,
    serialize_invoice,
    sync_tenant_billing,
    void_invoice,
)
from .models import (
    AdminAuditLog,
    Lead,
    SignupPhoneClaim,
    Subscription,
    SubscriptionInvoice,
    account_is_activated,
)
from .permissions import IsPlatformAdmin, IsTenantOwner
from .services import is_reserved_slug, provision_lead

SIGNUP_PLANS = {"basic": "starter", "starter": "starter", "menu_whatsapp": "starter",
                "growth": "growth", "online_ordering": "growth",
                "pro": "pro", "full_pos": "pro"}

logger = logging.getLogger(__name__)


def _dict_body(request):
    """Next38 A fresh: a non-object JSON body (list/string/number)
    crashed ``data.get`` -- a 500 on the public signup door and on
    every admin billing door below. Only an object body proceeds."""
    data = getattr(request, "data", None)
    return data if isinstance(data, dict) else None
_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,48}[a-z0-9])?$")


class PublicSignupThrottle(SimpleRateThrottle):
    """Per-IP signup throttle keyed on the trusted client IP (same rule
    as PublicLeadThrottle — rotating XFF must not reset the bucket)."""

    scope = "public_signup"

    def get_cache_key(self, request, view):
        from sales.audit import get_request_ip

        ident = get_request_ip(request)
        if not ident:
            # Heavy52-D: never the spoofable leftmost XFF entry.
            ident = ("unknown" if request.META.get(
                "HTTP_X_FORWARDED_FOR") else self.get_ident(request))
        return self.cache_format % {"scope": self.scope, "ident": ident}


def _verify_captcha(token: str, request) -> bool:
    """Captcha seam: enforced only when a secret is configured.

    No provider account exists yet, so by default this is a no-op seam
    (honeypot + throttles + uniqueness guards carry abuse defence).
    Set ``KEPOLI_CAPTCHA_SECRET`` (Cloudflare Turnstile secret) and the
    signup form must send ``captcha_token``; verification then fails
    closed. Flagged in docs/KEPOLI_ADSENSE_READINESS.md / billing docs.
    """
    secret = os.getenv("KEPOLI_CAPTCHA_SECRET", "").strip()
    if not secret:
        return True
    if not token:
        return False
    try:
        data = urllib.parse.urlencode({"secret": secret, "response": token}).encode()
        req = urllib.request.Request(
            "https://challenges.cloudflare.com/turnstile/v0/siteverify", data=data
        )
        with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310 - fixed provider URL
            payload = jsonlib.loads(resp.read().decode("utf-8"))
        return bool(payload.get("success"))
    except Exception:
        return False


def _phone_digits(value: str) -> str:
    # Heavy36-D: fallback extracted Arabic-Indic/superscript
    # digits verbatim when normalize_e164 refused them. Judge the
    # canonical spelling so one number keys one way.
    from accounts.phone import ascii_phone_digits

    _canon = ascii_phone_digits(value or "")
    e164 = normalize_e164(value or "", "212") or (
        normalize_e164(_canon, "212") if _canon else "")
    return e164[1:] if e164 else _canon


def _existing_tenant_for_retry(email: str, password: str):
    """Idempotent retry: same email + correct password + live self-signup
    tenant returns that tenant instead of provisioning a duplicate."""
    User = get_user_model()
    user = User.objects.filter(username__iexact=email).first() or User.objects.filter(
        email__iexact=email
    ).first()
    if user is None:
        return None, None
    tenant_id = getattr(user, "tenant_id", None)
    # Owner accounts only (21 Dec next3 A): a staff/customer account
    # carries tenant_id too, and signing up with its own email +
    # password returned that restaurant as a successful "retry"
    # instead of the email_exists refusal -- a misleading success
    # that can never become an owner account.
    from accounts.models import User as _User

    if (
        tenant_id
        and getattr(user, "role", None) == _User.Roles.TENANT_OWNER
        and user.check_password(password)
    ):
        tenant = Tenant.objects.filter(pk=tenant_id).select_related("plan").first()
        if tenant is not None:
            return user, tenant
    return user, None


def _signup_domain_suffix(request_host: str) -> str:
    """Tenant suffix for public signup is server-decided, never client input.

    A client-supplied suffix would let anyone provision a tenant under an
    arbitrary domain (brand apex, a victim domain) instead of the configured
    TENANT_DOMAIN_SUFFIX. Local dev hosts keep the localhost suffix; every
    other host returns "" so provision_lead uses the configured fallback.
    """
    host = (request_host or "").strip().lower().split(":")[0].strip(".")
    if host in {"localhost", "127.0.0.1"} or host.endswith(".localhost"):
        return "localhost"
    return ""


def _heal_partial_self_signup(tenant, owner, email: str, phone_e164: str) -> bool:
    """Finish a self-signup that crashed after provisioning (18 Dec 2026).

    provision_lead commits tenant+owner+an open-ended Subscription, then
    this view sets the owner password, Profile (menu_only_mode + WhatsApp
    order number) and the trial. A crash in between left a tenant that
    looked "legacy" to billing (open-ended = never suspended, free
    forever), with no WhatsApp number for menu-only orders -- and the
    idempotent retry returned it as-is, healing nothing.

    Signature of that partial state, all required: a self-signup Lead for
    this email, a subscription with no trial and no end date, and no
    invoice ever issued. A legacy founding tenant (no self-signup lead)
    or a completed signup (trial/invoice present) is never touched, so
    healing can never start billing someone who was not self-signing up.
    Only missing pieces are filled; trial starts at heal time.
    Returns True when healing ran. Caller holds public schema.
    """
    lead = (
        Lead.objects.filter(email__iexact=email, source="self_signup")
        .order_by("-id")
        .first()
    )
    if lead is None or (lead.tenant_id and lead.tenant_id != tenant.id):
        return False
    sub = (
        Subscription.objects.filter(tenant_id=tenant.id)
        .order_by("-created_at", "-id")
        .first()
    )
    if sub is not None and (sub.trial_ends_at is not None or sub.end_date is not None):
        return False
    if SubscriptionInvoice.objects.filter(tenant_id=tenant.id).exists():
        return False
    if tenant.plan_id is None:
        return False

    # Canonical: an alias row (basic/menu_whatsapp) IS starter; the raw
    # comparison forced menu_only_mode=False on heal (21 Dec next4 A).
    plan_code = canonical_plan_code(getattr(tenant.plan, "code", ""))
    profile, _created = Profile.objects.get_or_create(tenant_id=tenant.id)
    updates = []
    if not (profile.whatsapp or "").strip():
        profile.whatsapp = phone_e164
        updates.append("whatsapp")
    if not (profile.phone or "").strip():
        profile.phone = phone_e164
        updates.append("phone")
    # menu_only_mode is only forced when the signup finishing step clearly
    # never ran (no WhatsApp number was ever recorded for this profile).
    if "whatsapp" in updates and profile.menu_only_mode != (plan_code == "starter"):
        profile.menu_only_mode = plan_code == "starter"
        updates.append("menu_only_mode")
    if updates:
        profile.save(update_fields=updates)

    trial_ends = timezone.now() + timedelta(days=TRIAL_DAYS)
    if sub is None:
        sub = Subscription.objects.create(tenant_id=tenant.id, plan_id=tenant.plan_id)
    # Latest subscription is the billing truth (22 Dec next7 A):
    # align its plan to the tenant's, or sync invoices a tier the
    # restaurant is not on.
    sub.plan_id = tenant.plan_id
    sub.status = "trialing"
    sub.trial_ends_at = trial_ends
    sub.end_date = timezone.localtime(trial_ends).date()
    sub.billing_anchor_day = sub.end_date.day
    sub.save(update_fields=[
        "plan", "status", "trial_ends_at", "end_date", "billing_anchor_day",
    ])
    if lead.tenant_id != tenant.id:
        lead.tenant_id = tenant.id
        lead.save(update_fields=["tenant", "updated_at"])
    if not AdminAuditLog.objects.filter(
        tenant_id=tenant.id, action=AdminAuditLog.Actions.SELF_SIGNUP_PROVISIONED
    ).exists():
        AdminAuditLog.objects.create(
            action=AdminAuditLog.Actions.SELF_SIGNUP_PROVISIONED,
            actor=owner,
            tenant_id=tenant.id,
            lead_id=lead.id,
            target_repr=f"{tenant.slug} ({tenant.name})",
            metadata={
                "plan": external_plan_code(plan_code),
                "trial_days": TRIAL_DAYS,
                "healed_partial_signup": True,
            },
        )
    logger.warning(
        "healed partial self-signup tenant_id=%s slug=%s", tenant.id, tenant.slug
    )
    return True


def _stranded_signup_state(user, email: str, phone_e164: str):
    """Detect a self-signup stranded by a provisioning crash (22 Dec next5 A).

    provision_lead can fail outside ValueError (schema build, phase-3
    activation, the finishing steps below): the owner account then
    exists with a temp password nobody knows, and every retry read
    ``email_exists`` forever -- the email and phone were both burned.
    Signature, all required: owner-role account that has NEVER
    activated (no login, no MFA), a self-signup lead for this email
    whose phone matches the submitted WhatsApp number, and no
    SELF_SIGNUP_PROVISIONED audit (a completed signup always writes
    one, so a finished-but-never-logged-in owner is never reclaimable).
    Returns ("tenant", tenant) when a tenant was created, ("account",
    None) when only the account remains, else None. Caller holds the
    public schema.
    """
    if user is None:
        return None
    from accounts.models import User as _User

    if getattr(user, "role", None) != _User.Roles.TENANT_OWNER:
        return None
    if getattr(user, "is_staff", False) or getattr(user, "is_superuser", False):
        return None
    if account_is_activated(user):
        return None
    lead = (
        Lead.objects.filter(email__iexact=email, source="self_signup")
        .order_by("-id")
        .first()
    )
    if lead is None:
        return None
    if normalize_e164(lead.phone or "", "212") != phone_e164:
        return None
    tenant_id = getattr(user, "tenant_id", None)
    if tenant_id is None:
        return ("account", None)
    if lead.tenant_id and lead.tenant_id != tenant_id:
        return None
    tenant = Tenant.objects.filter(pk=tenant_id).select_related("plan").first()
    if tenant is None:
        return ("account", None)
    if tenant.lifecycle_status == Tenant.LifecycleStatus.CANCELED:
        return None
    if AdminAuditLog.objects.filter(
        tenant_id=tenant.id,
        action=AdminAuditLog.Actions.SELF_SIGNUP_PROVISIONED,
    ).exists():
        return None
    return ("tenant", tenant)


class PublicSignupView(APIView):
    permission_classes = [AllowAny]
    throttle_classes = [PublicSignupThrottle]

    def post(self, request):
        data = _dict_body(request)
        if data is None:
            return Response({"detail": "Invalid submission."}, status=status.HTTP_400_BAD_REQUEST)
        # Next38 A carried: hp=0/False str()-coerced to an empty
        # honeypot and passed; a list captcha token was stringified
        # into the verifier. Both fields are text or refused.
        _hp = data.get("hp")
        # Next128 A fresh (next127 residual lead): filled-
        # after-strip only -- a whitespace/overlong-
        # whitespace hp passed as an empty honeypot. A
        # honeypot is exact-empty or refused.
        if _hp is not None and _hp != "":
            return Response({"detail": "Invalid submission."}, status=status.HTTP_400_BAD_REQUEST)
        _captcha = data.get("captcha_token")
        # Next127 A fresh (next126 residual lead): the token
        # judged type only -- control/invisible/space text
        # and overlong tokens reached the verifier (or
        # passed the no-secret seam) verbatim. Plain token
        # text only (Turnstile tokens are ASCII word/dot/
        # hyphen text, max 2048); absent/empty kept.
        if isinstance(_captcha, str) and _captcha and (
                len(_captcha) > 2048
                or any(not (_c.isascii()
                            and (_c.isalnum()
                                 or _c in "._-"))
                       for _c in _captcha)):
            return Response(
                {"detail": "Captcha verification failed.", "code": "captcha_failed"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if _captcha is not None and not isinstance(_captcha, str):
            return Response(
                {"detail": "Captcha verification failed.", "code": "captcha_failed"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not _verify_captcha(_captcha or "", request):
            return Response(
                {"detail": "Captcha verification failed.", "code": "captcha_failed"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Next10 A: non-string fields were str()-coerced -- a list
        # restaurant_name provisioned a tenant literally named
        # "['Chez']", and bool/list password/email/phone stringified
        # into credentials/claims. Every signup field is text; a
        # non-string is a clean field error, never a coercion.
        errors = {}

        def _txt(key, field=None):
            raw = data.get(key)
            if raw is None:
                return ""
            if not isinstance(raw, str):
                errors[field or key] = "This field must be text."
                return ""
            return raw

        restaurant_name = (
            _txt("restaurant_name") or _txt("name", "restaurant_name")
        ).strip()
        owner_name = _txt("owner_name").strip()
        email = _txt("email").strip().lower()
        phone_raw = _txt("phone").strip()
        password = _txt("password")
        # Next99 A (next98 residual): plan_code/business_type
        # were strip/lower-coerced, so a respelled plan/type
        # provisioned silently. Exact select values only
        # (FE sends exact lowercase); absent/empty keeps
        # the basic/restaurant defaults, respelled values
        # fall into the field errors below.
        plan_code_raw = _txt("plan_code") or "basic"
        raw_slug = _txt("slug")
        _slugified = slugify(raw_slug)
        requested_slug = _slugified[:50].strip("-")
        if raw_slug and _slugified != raw_slug:
            # Next101 A fresh (next100 residual): an explicit
            # signup slug was slugify()-derived, provisioning
            # at a different address than asked (punctuation-
            # only fell back to the restaurant-name slug).
            # Exact slugify output only; absent/empty derives
            # from the restaurant name below.
            errors.setdefault(
                "slug",
                "This address must use lowercase letters, "
                "numbers or hyphens.")
            requested_slug = ""
        if len(_slugified) > 50:
            # Next50 A: explicit slug over 50 refused, never
            # silently truncated onto a different address.
            errors.setdefault(
                "slug", "This address is too long (50 characters max).")
        # A shop must never start life as a restaurant because its
        # type was silently coerced: missing/blank keeps the
        # restaurant default, unknown non-blank is a field error.
        # Next99 A: respelled business_type (padded/case) is a
        # field error below, never strip/lower-canonicalised.
        business_type = _txt("business_type") or "restaurant"
        if business_type not in {c for c, _ in Profile.BusinessType.choices}:
            # Unknown type must never silently provision a restaurant
            # capability set (heavy29-C / next37-A union): missing/blank
            # defaults above, supplied unknown is a field error.
            errors.setdefault(
                "business_type",
                "Choose a business type: restaurant, cafe, bakery, grocery, "
                "retail, pharmacy or other.",
            )
            business_type = "restaurant"

        if len(restaurant_name) < 2:
            errors.setdefault(
                "restaurant_name", "Restaurant name is required.")
        elif len(restaurant_name) > 150:
            # Next51 A fresh: Lead.name max_length is 150 and signup
            # stored restaurant_name[:150], provisioning then copied
            # the truncated lead name onto the tenant -- a 151-200
            # char name silently provisioned under a different name.
            # Refuse over the lead bound; exact 150 passes.
            errors["restaurant_name"] = (
                "Restaurant name is too long (150 characters max).")
        if len(owner_name) > 150:
            errors["owner_name"] = "Owner name is too long."
        # Next103 A fresh: control characters inside the signup
        # names were stored verbatim -- an internal newline/tab
        # lands in the customer-facing tenant name and lead
        # notes, and a NUL byte crashes Lead creation on
        # Postgres (500 on the public signup). The admin
        # delivery-zone text got this belt in next97 A; the
        # signup names missed it. Plain text only; the strip
        # house shape above stays.
        if any(ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
               for _c in restaurant_name):
            errors.setdefault(
                "restaurant_name",
                "Restaurant name must be plain text.")
        if any(ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
               for _c in owner_name):
            errors.setdefault(
                "owner_name", "Owner name must be plain text.")
        if len(password) > 256:
            # Bound the PBKDF2 input: an unbounded password is a cheap
            # hashing-cost amplifier on a public endpoint.
            errors["password"] = "Password is too long."
        # 150 = username max_length: the owner username IS the email,
        # so a longer address passed validation then 500'd inside
        # provisioning, leaking the phone claim for an hour.
        # Next126 A fresh (next125 residual lead): the loose
        # regex admitted control/invisible characters, edge/
        # consecutive dots, edge-hyphen/underscore domain
        # labels, a one-letter/digit TLD and non-ASCII text
        # into the owner username identity (the lead
        # serializer email refuses bad text since next123 A;
        # signup names since next103 A). Plain ASCII email
        # shape only; strip/lower identity normalisation
        # (next100 pin), plus addressing and subdomains kept.
        if len(email) > 150 or not re.fullmatch(
                r"[a-z0-9!#$%&'*+/=?^_`{|}~-]{1,64}"
                r"(?:\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
                r"@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
                r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}"
                r"[a-z0-9])?)*\.[a-z]{2,63}", email) \
                or len(email.split("@", 1)[0]) > 64:
            errors.setdefault("email", "A valid email is required.")
        phone_e164 = normalize_e164(phone_raw, "212")
        if len(phone_e164) > 16:
            # Next52 A fresh: normalize_e164 has a minimum but no
            # maximum, so a 30-digit "phone" passed validation and
            # overflowed SignupPhoneClaim.phone_e164 (max_length
            # 20) at claim creation -- a 500 on the public signup.
            # E.164 is at most 15 digits (+ plus sign); exact 15
            # still passes.
            phone_e164 = ""
        if not phone_e164:
            errors.setdefault(
                "phone",
                "A valid WhatsApp phone is required (e.g. 06xxxxxxxx or +212...).")
        if plan_code_raw not in SIGNUP_PLANS:
            errors.setdefault(
                "plan_code",
                "Choose menu+WhatsApp (basic), online ordering (growth) or full POS (pro).")
        if raw_slug and not requested_slug:
            errors["slug"] = "This address is invalid or reserved."
        elif requested_slug:
            if not _SLUG_RE.match(requested_slug) or is_reserved_slug(requested_slug):
                errors["slug"] = "This address is invalid or reserved."
        try:
            validate_password(password)
        except ValidationError as exc:
            errors.setdefault("password", " ".join(exc.messages))
        if errors:
            return Response({"errors": errors}, status=status.HTTP_400_BAD_REQUEST)

        # Per-identity abuse counters (distributed IPs, same email/phone).
        # Atomic add+incr (the get+set this replaces raced under
        # concurrent attempts); fail-open on a cache outage, matching
        # activation_resend_allowed -- the per-IP throttle and the
        # atomic phone claim below still bound provisioning.
        # Key the phone counter on the NORMALIZED number: 06... and
        # +212... are the same WhatsApp number and must share one
        # bucket, or rotating formats multiplies the allowance.
        # Heavy45-D: plus-tag / gmail-dot respellings minted fresh
        # per-identity counters for one inbox (heavy44 OTP parity;
        # phone already keys on the normalized number).
        _counter_email = email
        if "@" in _counter_email:
            _local, _, _domain = _counter_email.rpartition("@")
            _local = _local.split("+", 1)[0]
            if _domain in ("gmail.com", "googlemail.com"):
                _local = _local.replace(".", "")
                _domain = "gmail.com"
            _counter_email = f"{_local}@{_domain}"
        _counter_keys = []
        for label, value in (("email", _counter_email),
                             ("phone", phone_e164)):
            key = "signup:" + label + ":" + hashlib.sha256(value.encode()).hexdigest()
            _counter_keys.append(key)
            try:
                cache.add(key, 0, 3600)
                count = cache.incr(key)
            except Exception:
                count = None
            if count is not None and count > 5:
                return Response(
                    {"detail": "Too many signup attempts. Try again later.", "code": "rate_limited"},
                    status=status.HTTP_429_TOO_MANY_REQUESTS,
                )

        with schema_context(get_public_schema_name()):
            user, existing_tenant = _existing_tenant_for_retry(email, password)
            if (
                existing_tenant is not None
                and existing_tenant.lifecycle_status
                == Tenant.LifecycleStatus.CANCELED
            ):
                # A canceled restaurant is not a successful signup
                # retry: returning 200 sent the owner to onboarding
                # for a tenant that cannot trade.
                return Response(
                    {
                        "detail": "This account was canceled. Contact Kepoli support to reactivate it.",
                        "code": "tenant_canceled",
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            if existing_tenant is not None:
                # Idempotent retry is not abuse (22 Dec next6 A): the
                # counters above counted before the existing-account
                # check, so an owner retrying a crashed signup burned
                # their 5/hour bucket and then read rate_limited.
                # Refund this attempt; probing (email_exists) still
                # counts.
                for _key in _counter_keys:
                    try:
                        cache.decr(_key)
                    except Exception:
                        pass
                payload = self._payload(existing_tenant, user, created=False)
                if _heal_partial_self_signup(existing_tenant, user, email, phone_e164):
                    payload["billing"] = sync_tenant_billing(existing_tenant)
                return Response(payload, status=status.HTTP_200_OK)
            stranded_account = False
            if user is not None:
                stranded = _stranded_signup_state(user, email, phone_e164)
                if stranded is not None and stranded[0] == "tenant":
                    # Finish the stranded signup: the owner never got
                    # access, so set their password now, restart the
                    # trial, and write off any invoice issued for the
                    # period they could not use.
                    tenant = stranded[1]
                    # The plan chosen on THIS submission wins (22 Dec
                    # next6 A): reclaim silently kept the stranded
                    # plan, and an unsellable plan finished into a
                    # trial sync could never invoice (free forever).
                    chosen_plan = Plan.objects.filter(
                        code=SIGNUP_PLANS[plan_code_raw]
                    ).first()
                    if chosen_plan is None or (
                        plan_not_sellable_reason(chosen_plan) is not None
                    ):
                        return Response(
                            {
                                "detail": "This plan is not available yet. Choose another plan.",
                                "code": "plan_unavailable",
                                "reason": (
                                    plan_not_sellable_reason(chosen_plan)
                                    if chosen_plan is not None
                                    else "plan_unavailable"
                                ),
                            },
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    # Snapshot the write-off set BEFORE restarting the
                    # trial: voiding syncs billing, and with the old
                    # lapsed trial still in place that sync minted
                    # fresh catch-up arrears the reclaim then left
                    # due -- the owner reclaimed into suspension.
                    _write_off_ids = list(
                        SubscriptionInvoice.objects.filter(tenant_id=tenant.id)
                        .exclude(
                            status__in=(
                                SubscriptionInvoice.Status.PAID,
                                SubscriptionInvoice.Status.VOID,
                            )
                        )
                        .values_list("id", flat=True)
                    )
                    user.set_password(password)
                    user.save(update_fields=["password"])
                    Tenant.objects.filter(pk=tenant.pk).update(
                        owner_id=user.id,
                        plan_id=chosen_plan.id,
                        lifecycle_status=Tenant.LifecycleStatus.ACTIVE,
                        suspended_at=None,
                        payment_overdue_since=None,
                    )
                    tenant.owner_id = user.id
                    tenant.plan = chosen_plan
                    tenant.lifecycle_status = Tenant.LifecycleStatus.ACTIVE
                    from .billing import cancel_pending_tier_intents

                    cancel_pending_tier_intents(tenant)
                    profile, _ = Profile.objects.get_or_create(tenant_id=tenant.id)
                    profile.menu_only_mode = (
                        canonical_plan_code(getattr(chosen_plan, "code", ""))
                        == "starter"
                    )
                    profile.whatsapp = phone_e164
                    profile.phone = phone_e164
                    profile.language = profile.language or "fr"
                    profile.account_required_pickup_delivery = True
                    profile.delivery_enabled = False
                    profile.business_type = business_type
                    profile.save(
                        update_fields=[
                            "menu_only_mode", "whatsapp", "phone", "language",
                            "business_type",
                            "account_required_pickup_delivery",
                            "delivery_enabled",
                        ]
                    )
                    trial_ends = timezone.now() + timedelta(days=TRIAL_DAYS)
                    # Update the LATEST subscription (22 Dec next7 A):
                    # get_or_create by chosen plan could resurrect an
                    # older row while a newer stranded subscription
                    # stayed latest -- sync then billed the stranded
                    # plan/trial the reclaim was meant to replace.
                    sub = (
                        Subscription.objects.filter(tenant_id=tenant.id)
                        .order_by("-created_at", "-id")
                        .first()
                    )
                    if sub is None:
                        sub = Subscription.objects.create(
                            tenant_id=tenant.id, plan_id=chosen_plan.id
                        )
                    sub.plan_id = chosen_plan.id
                    sub.status = "trialing"
                    sub.trial_ends_at = trial_ends
                    sub.end_date = timezone.localtime(trial_ends).date()
                    sub.billing_anchor_day = sub.end_date.day
                    sub.pending_plan = None
                    sub.pending_plan_effective_date = None
                    sub.save(update_fields=[
                        "plan", "status", "trial_ends_at", "end_date",
                        "billing_anchor_day", "pending_plan",
                        "pending_plan_effective_date",
                    ])
                    # Write off the stranded period only now that the
                    # trial restarted: each void syncs billing, and
                    # that sync must see the new trial, never mint
                    # catch-up arrears for the unusable period.
                    for _inv_id in _write_off_ids:
                        void_invoice(
                            _inv_id,
                            actor=user,
                            reason="Stranded self-signup reclaim: owner never had access.",
                        )
                    SignupPhoneClaim.objects.update_or_create(
                        phone_e164=phone_e164,
                        defaults={"tenant_id": tenant.id, "source": "self_signup"},
                    )
                    AdminAuditLog.objects.create(
                        action=AdminAuditLog.Actions.SELF_SIGNUP_PROVISIONED,
                        actor=user,
                        tenant_id=tenant.id,
                        target_repr=f"{tenant.slug} ({tenant.name})",
                        metadata={
                            "plan": external_plan_code(
                                getattr(chosen_plan, "code", "")
                            ),
                            "trial_days": TRIAL_DAYS,
                            "reclaimed_stranded_signup": True,
                        },
                    )
                    logger.warning(
                        "reclaimed stranded self-signup tenant_id=%s slug=%s",
                        tenant.id,
                        tenant.slug,
                    )
                    payload = self._payload(tenant, user, created=False)
                    payload["billing"] = sync_tenant_billing(tenant)
                    return Response(payload, status=status.HTTP_200_OK)
                if stranded is not None and stranded[0] == "account":
                    # Only the never-activated account remains (schema
                    # build failed and the tenant was deleted): fall
                    # through and provision onto it instead of burning
                    # the email forever.
                    stranded_account = True
                else:
                    return Response(
                        {
                            "detail": "This email already has an account. Sign in instead.",
                            "code": "email_exists",
                        },
                        status=status.HTTP_409_CONFLICT,
                    )
            # Phone uniqueness is claimed atomically below (unique
            # SignupPhoneClaim row), after the plan sellability check
            # so a refused tier never squats the number. The O(N)
            # Profile scan this replaces also raced concurrent signups.
            if requested_slug and Tenant.objects.filter(slug=requested_slug).exists():
                return Response(
                    {"detail": "This address is taken.", "code": "slug_taken"},
                    status=status.HTTP_409_CONFLICT,
                )

            plan = Plan.objects.filter(code=SIGNUP_PLANS[plan_code_raw]).first()
            if plan is None:
                return Response(
                    {"detail": "Plan is not available yet.", "code": "plan_unavailable"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            # P0-3 (21 Dec 2026): refuse an inactive/unpriced tier
            # BEFORE creating the lead -- previously the prospect filled
            # the whole form, provision_lead refused, and the lead was
            # marked LOST for a product Kepoli would not sell.
            _sellable_reason = plan_not_sellable_reason(plan)
            if _sellable_reason is not None:
                return Response(
                    {
                        "detail": "This plan is not available yet. Choose another plan.",
                        "code": "plan_unavailable",
                        "reason": _sellable_reason,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            # Atomic phone claim: one indexed INSERT decides ownership
            # of the WhatsApp number. A stale in-flight claim (tenant
            # null, >1h -- crashed provisioning) may be reclaimed; a
            # live claim is a 409, and an admin can release a squatted
            # number by deleting the claim row.
            phone_claim = None
            try:
                with transaction.atomic():
                    phone_claim = SignupPhoneClaim.objects.create(
                        phone_e164=phone_e164, source="self_signup"
                    )
            except IntegrityError:
                if stranded_account:
                    # The in-flight claim from the crashed attempt is
                    # this owner's own; adopt it instead of making them
                    # wait out the stale-claim hour.
                    phone_claim = SignupPhoneClaim.objects.filter(
                        phone_e164=phone_e164, tenant__isnull=True
                    ).first()
                stale = None if phone_claim is not None else SignupPhoneClaim.objects.filter(
                    phone_e164=phone_e164,
                    tenant__isnull=True,
                    created_at__lt=timezone.now() - timedelta(hours=1),
                ).first()
                if stale is not None:
                    # Conditional delete (21 Dec next3 A): re-check the
                    # stale signature in the DELETE itself, so a claim
                    # that gained a tenant between the read above and
                    # here is never deleted from under a live signup.
                    SignupPhoneClaim.objects.filter(
                        pk=stale.pk,
                        tenant__isnull=True,
                        created_at__lt=timezone.now() - timedelta(hours=1),
                    ).delete()
                    try:
                        with transaction.atomic():
                            phone_claim = SignupPhoneClaim.objects.create(
                                phone_e164=phone_e164, source="self_signup"
                            )
                    except IntegrityError:
                        phone_claim = None
                if phone_claim is None:
                    return Response(
                        {
                            "detail": "This WhatsApp number already has an account. Sign in instead.",
                            "code": "phone_exists",
                        },
                        status=status.HTTP_409_CONFLICT,
                    )
            lead = Lead.objects.create(
                name=restaurant_name[:150],
                email=email,
                phone=phone_e164,
                source="self_signup",
                plan=plan,
                notes=f"Self-signup owner: {owner_name}"[:500] if owner_name else "Self-signup",
            )
            try:
                result = provision_lead(
                    lead,
                    domain_suffix=_signup_domain_suffix(request.get_host()),
                    requested_slug=requested_slug or slugify(restaurant_name)[:50].strip("-") or None,
                )
            except ValueError as exc:
                # Provisioning refused: release the phone claim so the
                # owner can retry (it was never a live restaurant).
                SignupPhoneClaim.objects.filter(pk=phone_claim.pk).delete()
                # A tier paused/unpriced between the pre-check above and
                # provisioning is a waitlist lead, never a LOST one.
                plan.refresh_from_db(fields=["is_active", "price_monthly"])
                if plan_not_sellable_reason(plan) is not None:
                    return Response(
                        {"detail": str(exc), "code": "plan_unavailable",
                         "reason": plan_not_sellable_reason(plan)},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                lead.status = Lead.Status.LOST
                lead.save(update_fields=["status", "updated_at"])
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            except Exception:
                # Non-ValueError provisioning failure (22 Dec next5 A):
                # schema build / phase-3 activation crashes used to 500
                # and strand the email+phone. Release the claim when no
                # tenant survived, link it when one did, and answer a
                # retryable 503 -- the retry reclaims the stranded
                # account/tenant via _stranded_signup_state.
                logger.exception(
                    "self-signup provisioning failed lead_id=%s", lead.id
                )
                survivor = (
                    Tenant.objects.filter(owner__username__iexact=email)
                    .order_by("-id")
                    .first()
                )
                if survivor is not None:
                    SignupPhoneClaim.objects.filter(pk=phone_claim.pk).update(
                        tenant_id=survivor.id
                    )
                else:
                    SignupPhoneClaim.objects.filter(pk=phone_claim.pk).delete()
                    lead.status = Lead.Status.LOST
                    lead.save(update_fields=["status", "updated_at"])
                return Response(
                    {
                        "detail": (
                            "Signup could not be completed just now. "
                            "Please retry with the same email and WhatsApp number."
                        ),
                        "code": "provisioning_failed",
                    },
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )

            tenant = result.tenant
            owner = result.user
            # Password first (22 Dec next5 A): if a later finishing step
            # crashes, the idempotent retry authenticates with the
            # owner's own password instead of reading email_exists.
            owner.set_password(password)
            owner.save(update_fields=["password"])
            SignupPhoneClaim.objects.filter(pk=phone_claim.pk).update(
                tenant_id=tenant.id
            )
            Tenant.objects.filter(pk=tenant.pk).update(owner_id=owner.id)
            tenant.owner_id = owner.id

            menu_only = SIGNUP_PLANS[plan_code_raw] == "starter"
            profile, _ = Profile.objects.get_or_create(tenant_id=tenant.id)
            profile.menu_only_mode = menu_only
            profile.whatsapp = phone_e164
            profile.phone = phone_e164
            profile.language = "fr"
            # Product1 defaults for new tenants: account required for
            # pickup/delivery, delivery OFF until a carrier is declared.
            profile.account_required_pickup_delivery = True
            profile.delivery_enabled = False
            profile.business_type = business_type
            profile.save(update_fields=["menu_only_mode", "whatsapp", "phone", "language",
                                        "business_type",
                                        "account_required_pickup_delivery", "delivery_enabled"])

            trial_ends = timezone.now() + timedelta(days=TRIAL_DAYS)
            # Latest subscription wins (22 Dec next7 A, same rule as
            # reclaim): never finish signup on an older row while a
            # newer subscription defines billing state.
            sub = (
                Subscription.objects.filter(tenant_id=tenant.id)
                .order_by("-created_at", "-id")
                .first()
            )
            if sub is None:
                sub = Subscription.objects.create(tenant_id=tenant.id, plan=plan)
            sub.plan = plan
            sub.status = "trialing"
            sub.trial_ends_at = trial_ends
            sub.end_date = timezone.localtime(trial_ends).date()
            sub.billing_anchor_day = sub.end_date.day
            sub.save(update_fields=[
                "plan", "status", "trial_ends_at", "end_date",
                "billing_anchor_day",
            ])
            lead.tenant_id = tenant.id
            lead.save(update_fields=["tenant", "updated_at"])
            AdminAuditLog.objects.create(
                action=AdminAuditLog.Actions.SELF_SIGNUP_PROVISIONED,
                actor=owner,
                tenant_id=tenant.id,
                lead_id=lead.id,
                target_repr=f"{tenant.slug} ({tenant.name})",
                metadata={"plan": external_plan_code(plan.code), "trial_days": TRIAL_DAYS},
            )
            state = sync_tenant_billing(tenant)
            payload = self._payload(tenant, owner, created=True)
            payload["billing"] = state
            return Response(payload, status=status.HTTP_201_CREATED)

    @staticmethod
    def _payload(tenant, owner, created: bool) -> dict:
        domain = None
        try:
            row = tenant.domains.filter(is_primary=True).first() or tenant.domains.first()
            domain = row.domain if row else None
        except Exception:
            domain = None
        return {
            "created": created,
            "tenant": {
                "slug": tenant.slug,
                "name": tenant.name,
                "domain": domain,
                "plan_code": external_plan_code(getattr(tenant.plan, "code", "")),
                "product_code": product_code_for_plan(getattr(tenant.plan, "code", "")),
            },
            "owner_email": getattr(owner, "email", ""),
            "trial_days": TRIAL_DAYS,
            "next": "/owner/onboarding",
            "signin_next": "/signin?next=/owner/onboarding",
        }


class OwnerBillingView(APIView):
    # Owner-only (21 Dec next2 A): billing state carries amounts due,
    # cash WhatsApp and bank RIB instructions -- TENANT_STAFF (included
    # in IsTenantEditor) must not read it.
    permission_classes = [IsAuthenticated, IsTenantOwner]

    def get(self, request):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)
        with schema_context(get_public_schema_name()):
            tenant_obj = Tenant.objects.select_related("plan").get(pk=tenant.id)
            state = sync_tenant_billing(tenant_obj)
        state["tenant_slug"] = tenant_obj.slug
        state["plan_code"] = external_plan_code(getattr(tenant_obj.plan, "code", ""))
        return Response(state)



def _encode_ledger_cursor(invoice) -> str:
    """Opaque keyset cursor for the admin ledger ordering (next11 A):
    (unpaid_rank, due_date, -period_start, -id). Offset load-more
    dup/skipped rows whenever a payment or new invoice shifted the
    ledger between pages; a cursor anchors on the last row seen."""
    rank = 0 if invoice.status in (
        SubscriptionInvoice.Status.DUE, SubscriptionInvoice.Status.OVERDUE,
        SubscriptionInvoice.Status.GRACE, SubscriptionInvoice.Status.SUSPENDED,
    ) else 1
    raw = jsonlib.dumps(
        [rank, invoice.due_date.isoformat(),
         invoice.period_start.isoformat(), invoice.id],
        separators=(",", ":")).encode()
    payload = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    # Next14 A carried (cursor unsigned): plain base64 JSON let any
    # ledger reader forge a keyset position. Sign it; the FE only
    # ever echoes the opaque value back.
    return signing.Signer(salt="kepoli-ledger-cursor").sign(payload)


def _decode_ledger_cursor(raw):
    """(rank, due_date, period_start, id) or None when malformed."""
    try:
        # Next14 A carried: unsigned/tampered cursors are malformed.
        raw = signing.Signer(salt="kepoli-ledger-cursor").unsign(raw)
        padded = raw + "=" * (-len(raw) % 4)
        data = jsonlib.loads(base64.urlsafe_b64decode(padded.encode()))
        rank, due, period, inv_id = data
        # Next12 A: rank must be a real int (0.0 passed `in (0, 1)`)
        # and the id must fit a Postgres bigint (a huge id 500'd the
        # keyset filter instead of reading as a malformed cursor).
        if not isinstance(rank, int) or isinstance(rank, bool) or rank not in (0, 1):
            return None
        if (not isinstance(inv_id, int) or isinstance(inv_id, bool)
                or not 1 <= inv_id <= 9223372036854775807):
            return None
        # Next99 A (next98 residual): date.fromisoformat also
        # accepts basic/week respellings ("20261201",
        # "2026-W49-2") of the minted YYYY-MM-DD. Exact
        # plain date text only.
        for _d in (due, period):
            if not isinstance(_d, str) or not re.fullmatch(
                    r"\d{4}-\d{2}-\d{2}", _d):
                return None
        _due = date.fromisoformat(due)
        _period = date.fromisoformat(period)
        if _due.isoformat() != due or _period.isoformat() != period:
            return None
        return rank, _due, _period, inv_id
    except (ValueError, TypeError, binascii.Error, UnicodeDecodeError,
            signing.BadSignature):
        return None


class AdminBillingInvoicesView(APIView):
    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    def get(self, request):
        # Next10 A (carried load-more dup/skip): garbage limit/offset
        # silently fell back to 200/0, so a load-more with a corrupted
        # offset re-appended page 1; an invalid status also ran the
        # full estate sync before its 400. Validate paging + status
        # first, strictly, before any sync side effect.
        # Next98 A fresh: limit/offset were strip-coerced
        # and ?status= strip/lower-coerced, ?q= truncated
        # at 120 (FE sends exact values / trimmed search).
        # Exact plain text only, before the estate sync;
        # absent/empty keeps defaults.
        _limit_raw = request.query_params.get("limit") or "200"
        _offset_raw = request.query_params.get("offset") or "0"
        # Next12 A fresh: isdigit() accepts superscript digits that
        # int() then raises on (500), a 5000-digit limit trips the
        # int-conversion cap, and a huge offset overflows Postgres
        # OFFSET. ASCII digits only, bounded lengths/offset.
        _ascii_digits = lambda v: bool(v) and all(c in "0123456789" for c in v)
        if (not _ascii_digits(_limit_raw) or len(_limit_raw) > 10
                or not 1 <= int(_limit_raw) <= 1000):
            return Response(
                {"detail": "limit must be an integer between 1 and 1000."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if (not _ascii_digits(_offset_raw) or len(_offset_raw) > 10
                or int(_offset_raw) > 10000000):
            return Response(
                {"detail": "offset must be a non-negative integer."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # Next11 A: keyset cursor (carried offset drift). Garbage or
        # cursor+nonzero-offset is a 400 before any sync side effect.
        _cursor = None
        if "cursor" in request.query_params:
            _cursor_raw = request.query_params.get("cursor") or ""
            _cursor = _decode_ledger_cursor(_cursor_raw) if _cursor_raw else None
            if _cursor is None or int(_offset_raw) != 0:
                return Response(
                    {"detail": "cursor is malformed or combined with offset."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        _status_raw = request.query_params.get("status") or ""
        if _status_raw and _status_raw not in SubscriptionInvoice.Status.values:
            return Response(
                {"detail": "Invalid status filter."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        _search_raw = request.query_params.get("q") or ""
        if _search_raw and (
                _search_raw != _search_raw.strip()
                or len(_search_raw) > 120
                or any(ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
                       for _c in _search_raw)):
            return Response(
                {"detail": "Invalid search filter."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        with schema_context(get_public_schema_name()):
            # Sync first so statuses/invoices are current in the ledger,
            # but only tenants whose billing can actually change today
            # (22 Dec next5 A: syncing every tenant on every ledger GET
            # made the page O(tenants x invoices) and held row locks
            # across the whole estate for a read). A tenant needs sync
            # when a downgrade is due, a trial/subscription anchor is
            # inside the renewal horizon, an unpaid invoice is due (or
            # stored overdue/suspended), or a lifecycle/overdue marker
            # may flip. Everyone else's ledger rows are already current.
            from django.db.models import Q

            from .billing import grace_days

            _today = timezone.localdate()
            _horizon = _today + timedelta(days=grace_days())
            _unpaid = (
                SubscriptionInvoice.Status.DUE,
                SubscriptionInvoice.Status.OVERDUE,
                SubscriptionInvoice.Status.GRACE,
                SubscriptionInvoice.Status.SUSPENDED,
            )
            _needs_sync = (
                Q(
                    subscriptions__pending_plan__isnull=False,
                    subscriptions__pending_plan_effective_date__lte=_today,
                )
                | Q(
                    subscriptions__pending_plan__isnull=False,
                    subscriptions__pending_plan_effective_date__isnull=True,
                )
                | Q(subscriptions__trial_ends_at__date__lte=_horizon)
                | Q(subscriptions__end_date__lte=_horizon)
                | Q(
                    subscription_invoices__status__in=_unpaid,
                    subscription_invoices__due_date__lte=_today,
                )
                | Q(
                    subscription_invoices__status__in=(
                        SubscriptionInvoice.Status.OVERDUE,
                        SubscriptionInvoice.Status.GRACE,
                        SubscriptionInvoice.Status.SUSPENDED,
                    )
                )
                | Q(lifecycle_status=Tenant.LifecycleStatus.SUSPENDED)
                | Q(payment_overdue_since__isnull=False)
            )
            # A tenant search scopes the sync as well as the rows
            # (22 Dec next7 A): searching one restaurant used to
            # sync (and lock) every needs-sync tenant in the estate
            # on a read meant to show a single ledger.
            _search = _search_raw
            _sync_qs = (
                Tenant.objects.exclude(schema_name=get_public_schema_name())
                .filter(_needs_sync)
                .distinct()
                .select_related("plan")
            )
            if _search:
                _sync_qs = _sync_qs.filter(
                    Q(name__icontains=_search) | Q(slug__icontains=_search)
                )
            for tenant in _sync_qs:
                try:
                    sync_tenant_billing(tenant)
                except Exception:
                    # Never silent: a tenant whose billing sync throws
                    # daily must be visible in logs, not just missing
                    # from the ledger (hardening loop 17 Dec).
                    logger.exception(
                        "admin billing ledger: sync_tenant_billing failed tenant_id=%s slug=%s",
                        tenant.id,
                        tenant.slug,
                    )
                    continue
            qs = SubscriptionInvoice.objects.select_related("tenant", "plan", "recorded_by")
            # Tenant search (22 Dec next6 A): the ledger had no way to
            # find one restaurant's rows once it outgrew a page.
            search = _search_raw
            if search:
                qs = qs.filter(
                    Q(tenant__name__icontains=search)
                    | Q(tenant__slug__icontains=search)
                )
            status_filter = _status_raw
            if status_filter:
                if status_filter == SubscriptionInvoice.Status.GRACE:
                    # Next8 A: effective grace is stored-overdue inside
                    # the grace window (invoice_effective_status never
                    # returns GRACE); filtering the stored value alone
                    # matched only legacy rows and hid real grace debt.
                    qs = qs.filter(
                        Q(status=SubscriptionInvoice.Status.GRACE)
                        | Q(
                            status=SubscriptionInvoice.Status.OVERDUE,
                            due_date__lte=_today,
                            due_date__gte=_today - timedelta(
                                days=grace_days()),
                        )
                    )
                else:
                    qs = qs.filter(status=status_filter)
            # Collection ledger (21 Dec next2 A): unpaid invoices first,
            # oldest due first, so the rows an admin must collect never
            # fall off the page behind paid history (the old flat
            # latest-200 hid the oldest suspended arrears once the
            # ledger grew). limit/offset page through the rest; total
            # lets the UI say when it is showing a truncated list.
            from django.db.models import Case, IntegerField, Value, When

            qs = qs.annotate(
                _unpaid_rank=Case(
                    When(
                        status__in=(
                            SubscriptionInvoice.Status.DUE,
                            SubscriptionInvoice.Status.OVERDUE,
                            SubscriptionInvoice.Status.GRACE,
                            SubscriptionInvoice.Status.SUSPENDED,
                        ),
                        then=Value(0),
                    ),
                    default=Value(1),
                    output_field=IntegerField(),
                )
            ).order_by("_unpaid_rank", "due_date", "-period_start", "-id")
            total = qs.count()
            limit = int(_limit_raw)
            offset = int(_offset_raw)
            if _cursor is not None:
                _rank, _due, _period, _cid = _cursor
                qs = qs.filter(
                    Q(_unpaid_rank__gt=_rank)
                    | Q(_unpaid_rank=_rank, due_date__gt=_due)
                    | Q(_unpaid_rank=_rank, due_date=_due,
                        period_start__lt=_period)
                    | Q(_unpaid_rank=_rank, due_date=_due,
                        period_start=_period, id__lt=_cid)
                )
                fetched = list(qs[: limit + 1])
            else:
                fetched = list(qs[offset : offset + limit + 1])
            has_more = len(fetched) > limit
            page = fetched[:limit]
            rows = [serialize_invoice(i) for i in page]
            next_cursor = (
                _encode_ledger_cursor(page[-1]) if has_more and page else None
            )
        return Response(
            {
                "invoices": rows,
                "total": total,
                "limit": limit,
                "offset": offset,
                "has_more": has_more,
                "next_cursor": next_cursor,
            }
        )


class AdminRecordCashView(APIView):
    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    def post(self, request, invoice_id):
        # Next11 A fresh: str() coerced a list/dict note into the
        # ledger + audit ("['x']"). Text fields must be text.
        _data = _dict_body(request)
        if _data is None:
            return Response(
                {"detail": "Request body must be an object."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        for _field in ("note", "method"):
            if _data.get(_field) is not None and not isinstance(_data.get(_field), str):
                return Response(
                    {"detail": f"{_field} must be text."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        try:
            invoice = record_payment(
                invoice_id,
                actor=request.user,
                amount=_data.get("amount"),
                note=_data.get("note") or "",
                request=request,
                method=_data.get("method") or "cash",
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        with schema_context(get_public_schema_name()):
            invoice = SubscriptionInvoice.objects.select_related("tenant", "plan", "recorded_by").get(pk=invoice.pk)
            return Response({"invoice": serialize_invoice(invoice)})


class AdminVoidInvoiceView(APIView):
    """POST /api/admin/billing/invoices/<id>/void/ -- void an unpaid
    invoice with a required reason (operator-error write-off, audited;
    a paid invoice can never be voided)."""

    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    def post(self, request, invoice_id):
        # Next11 A fresh: reason=["x"] passed the required-reason
        # audit gate as "['x']". The reason must be text.
        _body = _dict_body(request)
        if _body is None:
            return Response(
                {"detail": "Request body must be an object."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        _reason = _body.get("reason")
        if _reason is not None and not isinstance(_reason, str):
            return Response(
                {"detail": "reason must be text."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            invoice = void_invoice(
                invoice_id,
                actor=request.user,
                reason=_reason or "",
                request=request,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        with schema_context(get_public_schema_name()):
            invoice = SubscriptionInvoice.objects.select_related("tenant", "plan", "recorded_by").get(pk=invoice.pk)
            return Response({"invoice": serialize_invoice(invoice)})


class AdminReversePaymentView(APIView):
    """POST /api/admin/billing/invoices/<id>/reverse-payment/ -- undo a
    recorded payment with a required reason (next18 A carried)."""

    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    def post(self, request, invoice_id):
        _body = _dict_body(request)
        if _body is None:
            return Response(
                {"detail": "Request body must be an object."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        _reason = _body.get("reason")
        if _reason is not None and not isinstance(_reason, str):
            return Response(
                {"detail": "reason must be text."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            invoice = reverse_payment(
                invoice_id,
                actor=request.user,
                reason=_reason or "",
                request=request,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        with schema_context(get_public_schema_name()):
            invoice = SubscriptionInvoice.objects.select_related("tenant", "plan", "recorded_by").get(pk=invoice.pk)
            return Response({"invoice": serialize_invoice(invoice)})


class AdminReissueInvoiceView(APIView):
    """POST /api/admin/billing/invoices/<id>/reissue/ -- reissue a
    void invoice with a required reason (next19 A carried; a paid
    or live invoice can never be reissued)."""

    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    def post(self, request, invoice_id):
        _body = _dict_body(request)
        if _body is None:
            return Response(
                {"detail": "Request body must be an object."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        _reason = _body.get("reason")
        if _reason is not None and not isinstance(_reason, str):
            return Response(
                {"detail": "reason must be text."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            invoice = reissue_invoice(
                invoice_id,
                actor=request.user,
                reason=_reason or "",
                request=request,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        with schema_context(get_public_schema_name()):
            invoice = SubscriptionInvoice.objects.select_related("tenant", "plan", "recorded_by").get(pk=invoice.pk)
            return Response({"invoice": serialize_invoice(invoice)})


class AdminHealInvoicePeriodView(APIView):
    """POST /api/admin/billing/invoices/<id>/heal-period/ -- heal an
    invalid-period invoice with a required reason (next24 A carried;
    paid/valid rows refuse, span bounded in the service)."""

    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    def post(self, request, invoice_id):
        _data = _dict_body(request)
        if _data is None:
            return Response(
                {"detail": "Request body must be an object."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        for _field in ("reason", "period_end"):
            if _data.get(_field) is not None and not isinstance(
                    _data.get(_field), str):
                return Response(
                    {"detail": f"{_field} must be text."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        try:
            invoice = heal_invoice_period(
                invoice_id,
                actor=request.user,
                period_end=_data.get("period_end") or "",
                reason=_data.get("reason") or "",
                request=request,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        with schema_context(get_public_schema_name()):
            invoice = SubscriptionInvoice.objects.select_related("tenant", "plan", "recorded_by").get(pk=invoice.pk)
            return Response({"invoice": serialize_invoice(invoice)})


class AdminHealInvoiceAmountView(APIView):
    """POST /api/admin/billing/invoices/<id>/heal-amount/ -- heal an
    uncollectable-amount invoice with a required reason (next27 A
    fresh; paid/collectable rows refuse, amount bounded in the
    service)."""

    permission_classes = [IsAuthenticated, IsPlatformAdmin]

    def post(self, request, invoice_id):
        _data = _dict_body(request)
        if _data is None:
            return Response(
                {"detail": "Request body must be an object."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        # Next36 A fresh: reason shared amount's numeric allowance,
        # so reason=123 str()-coerced to "123" and passed the
        # required-reason gate, bypassing the service strict reason.
        _reason = _data.get("reason")
        if _reason is not None and not isinstance(_reason, str):
            return Response(
                {"detail": "reason must be text."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        _amount = _data.get("amount")
        if _amount is not None and (
                isinstance(_amount, bool)
                or not isinstance(_amount, (str, int, float))):
            return Response(
                {"detail": "amount must be text."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            invoice = heal_invoice_amount(
                invoice_id,
                actor=request.user,
                amount=_amount,
                reason=_reason or "",
                request=request,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        with schema_context(get_public_schema_name()):
            invoice = SubscriptionInvoice.objects.select_related("tenant", "plan", "recorded_by").get(pk=invoice.pk)
            return Response({"invoice": serialize_invoice(invoice)})
