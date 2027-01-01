import csv
import logging
import re

# Import shared CSV-injection sanitiser (see menu/views.py for the rationale).
from menu.views import _csv_safe, get_or_create_default_super_category
from menu.throttles import OwnerExportThrottle
from datetime import date, timedelta
from math import ceil
from urllib.parse import quote_plus

from django.db import IntegrityError, transaction
from django.db.models import Count, F, OuterRef, Prefetch, Q, Subquery, Sum, Value
from django.db.models.functions import TruncDate, ExtractHour, ExtractWeekDay
from django.db.models.functions import Coalesce
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.text import slugify
from django_tenants.utils import get_public_schema_name, schema_context
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .throttles import PublicLeadThrottle, UserLeadsThrottle

from menu.commission import COMMISSIONABLE_STATUSES
from menu.models import AnalyticsEvent, Category, ComboComponent, Dish, DishOption, OptionGroup, Order, OrderItem, SuperCategory, TableLink
from tenancy.models import Domain, FeatureFlag, Plan, Profile, Tenant
from tenancy.serializers import ProfileSerializer
from tenancy.tiering import (
    PRODUCTS,
    canonical_plan_code,
    external_plan_code,
    plan_display_name,
    plan_feature_flag_catalog,
    plan_not_sellable_reason,
    plan_tier_order,
    product_code_for_plan,
    is_plan_upgrade,
)
from accounts.phone import normalize_e164
from config.brand import plain_stored_host
from .messaging import build_onboarding_url, build_owner_checklist, build_public_menu_url

from .audit import log_admin_action
from .models import AdminAuditLog, Lead, ProvisioningJob, ReservationReminder, ReservationTimelineEvent, TierUpgradeRequest
from .permissions import IsPlatformAdmin, IsTenantEditor, IsTenantOwner
from .serializers import (
    AdminTenantSerializer,
    AdminPlanFeatureFlagPlanSerializer,
    AdminPlanFeatureFlagUpdateSerializer,
    AdminAuditLogSerializer,
    LeadSerializer,
    OwnerReservationBulkReminderSerializer,
    OwnerReservationBulkReminderResultSerializer,
    OwnerReservationBulkUpdateSerializer,
    ReservationReminderResultSerializer,
    ReservationReminderSerializer,
    OwnerReservationSerializer,
    ReservationTimelineCreateSerializer,
    ReservationTimelineEventSerializer,
    OwnerReservationUpdateSerializer,
    OwnerReservationPatchSerializer,
    ProvisioningJobSerializer,
    TierUpgradeDecisionSerializer,
    TenantLifecycleUpdateSerializer,
    TierUpgradeTargetSerializer,
    TierUpgradeRequestCreateSerializer,
    TierUpgradeRequestSerializer,
)
from .sla import (
    RESERVATION_SOURCES,
    reservation_due_soon_cutoff,
    reservation_due_soon_minutes,
    reservation_overdue_cutoff,
    reservation_sla_minutes,
)
from .redaction import mask_token_in
from .services import (
    OwnerAlreadyActivatedError,
    cancel_tier_upgrade_request,
    create_tier_upgrade_request,
    decide_tier_upgrade_request,
    onboarding_package_for_lead,
    preview_lead_provision,
    provision_lead,
    resend_activation_for_email,
    resend_activation_for_lead,
)


OWNER_RESERVATION_STATUSES = {
    Lead.Status.NEW,
    Lead.Status.CONTACTED,
    Lead.Status.WON,
    Lead.Status.LOST,
    Lead.Status.NO_SHOW,
}
OWNER_REMINDER_STATUSES = {
    ReservationReminder.Statuses.SENT,
    ReservationReminder.Statuses.OPENED,
    ReservationReminder.Statuses.FAILED,
    "none",
}
DEFAULT_OWNER_RESERVATION_PAGE_SIZE = 20
MAX_OWNER_RESERVATION_PAGE_SIZE = 100
DEFAULT_ADMIN_AUDIT_PAGE_SIZE = 50
MAX_ADMIN_AUDIT_PAGE_SIZE = 200
DEFAULT_ADMIN_TENANT_PAGE_SIZE = 25
MAX_ADMIN_TENANT_PAGE_SIZE = 200
DEFAULT_ADMIN_TENANT_TIMELINE_PAGE_SIZE = 10
MAX_ADMIN_TENANT_TIMELINE_PAGE_SIZE = 50
TENANT_SETTINGS_EXPORT_VERSION = 3
logger = logging.getLogger(__name__)


def _parse_iso_date(value: str):
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def _owner_reservations_queryset(tenant_id, *, status_filter="", reminder_filter="", search="", from_date=None, to_date=None, booked_for_date=None, booked_for_from=None, booked_for_to=None):
    queryset = _with_reservation_reminder_metrics(
        Lead.objects.filter(
            tenant_id=tenant_id,
            source__in=RESERVATION_SOURCES,
            archived_at__isnull=True,
        ).select_related("tenant")
    )

    if status_filter:
        queryset = queryset.filter(status=status_filter)
    if reminder_filter:
        if reminder_filter == "none":
            queryset = queryset.filter(reminder_count=0)
        else:
            queryset = queryset.filter(last_reminder_status=reminder_filter)
    if search:
        term = search[:120]
        queryset = queryset.filter(
            Q(name__icontains=term)
            | Q(email__icontains=term)
            | Q(phone__icontains=term)
            | Q(notes__icontains=term)
        )
    if from_date:
        queryset = queryset.filter(created_at__date__gte=from_date)
    if to_date:
        queryset = queryset.filter(created_at__date__lte=to_date)
    if booked_for_date:
        queryset = queryset.filter(booked_for__date=booked_for_date)
    # booked_for RANGE (the reservation calendar filters by the date a table is booked FOR,
    # not created_at — an advance booking must appear on the week it's for).
    if booked_for_from:
        queryset = queryset.filter(booked_for__date__gte=booked_for_from)
    if booked_for_to:
        queryset = queryset.filter(booked_for__date__lte=booked_for_to)
    return queryset


def _with_reservation_reminder_metrics(queryset):
    latest_reminder_rows = ReservationReminder.objects.filter(lead_id=OuterRef("pk")).order_by("-created_at")
    return queryset.annotate(
        last_reminder_status=Subquery(latest_reminder_rows.values("status")[:1]),
        last_reminder_at=Subquery(latest_reminder_rows.values("created_at")[:1]),
        last_reminder_failure_reason=Subquery(latest_reminder_rows.values("failure_reason")[:1]),
        reminder_count=Count("reminders"),
        reminder_opened_count=Count(
            "reminders",
            filter=Q(reminders__status=ReservationReminder.Statuses.OPENED),
        ),
        reminder_failed_count=Count(
            "reminders",
            filter=Q(reminders__status=ReservationReminder.Statuses.FAILED),
        ),
    )


def _owner_reservations_base_queryset(tenant_id, *, status_filter="", reminder_filter="", search="", from_date=None, to_date=None, booked_for_date=None, booked_for_from=None, booked_for_to=None):
    """Lean twin of ``_owner_reservations_queryset`` with the SAME tenant scoping and
    filters but WITHOUT the heavy reminder-metrics annotation (a JOIN + GROUP BY + 3
    subqueries). Use it for ``.count()``-only call sites and the CSV export, where the
    reminder fields are never serialized.

    The ``reminder_filter`` still filters on annotation-derived values, so we add ONLY the
    single annotation that the active filter needs instead of the full six-annotation set —
    keeping results identical to the annotated queryset while doing far less DB work.
    """
    queryset = Lead.objects.filter(
        tenant_id=tenant_id,
        source__in=RESERVATION_SOURCES,
        archived_at__isnull=True,
    )

    if status_filter:
        queryset = queryset.filter(status=status_filter)
    if reminder_filter:
        if reminder_filter == "none":
            queryset = queryset.annotate(reminder_count=Count("reminders")).filter(reminder_count=0)
        else:
            latest_reminder_rows = ReservationReminder.objects.filter(lead_id=OuterRef("pk")).order_by("-created_at")
            queryset = queryset.annotate(
                last_reminder_status=Subquery(latest_reminder_rows.values("status")[:1])
            ).filter(last_reminder_status=reminder_filter)
    if search:
        term = search[:120]
        queryset = queryset.filter(
            Q(name__icontains=term)
            | Q(email__icontains=term)
            | Q(phone__icontains=term)
            | Q(notes__icontains=term)
        )
    if from_date:
        queryset = queryset.filter(created_at__date__gte=from_date)
    if to_date:
        queryset = queryset.filter(created_at__date__lte=to_date)
    if booked_for_date:
        queryset = queryset.filter(booked_for__date=booked_for_date)
    # booked_for RANGE (the reservation calendar filters by the date a table is booked FOR,
    # not created_at — an advance booking must appear on the week it's for).
    if booked_for_from:
        queryset = queryset.filter(booked_for__date__gte=booked_for_from)
    if booked_for_to:
        queryset = queryset.filter(booked_for__date__lte=booked_for_to)
    return queryset


def _parse_positive_int(value: str, *, default: int, min_value: int = 1, max_value: int | None = None) -> int:
    raw = str(value or "").strip()
    if not raw:
        return default
    # Next70 A fresh (next69 residual): int() coerced respelled
    # text -- underscore (1_0), Arabic-Indic/fullwidth digits --
    # paging at a number never typed in plain form. Plain ASCII
    # integer text only; respelled keeps the existing default.
    _digits = raw[1:] if raw[:1] in "+-" else raw
    if not _digits.isascii() or not _digits.isdigit():
        return default
    try:
        parsed = int(raw)
    except ValueError:
        return default
    if parsed < min_value:
        parsed = min_value
    if max_value is not None and parsed > max_value:
        parsed = max_value
    return parsed


def _pagination_belt(request, *params):
    # Next98 B (next97 residual): garbage/respelled paging
    # ints silently fell back to defaults in
    # _parse_positive_int, paging at a page never asked
    # for. Plain integer text only (FE sends numeric
    # paging), refused before any query; absent/empty
    # keeps defaults, plain out-of-range keeps the clamp.
    for _param in params:
        _raw = request.query_params.get(_param)
        if _raw and (
                len(_raw) > 18
                or not _raw.isascii()
                or not re.fullmatch(r"-?\d+", _raw)):
            return Response(
                {"detail": f"Invalid {_param} filter."},
                status=status.HTTP_400_BAD_REQUEST)
    return None


def _search_belt(request):
    # Next121 A fresh: C0/DEL/C1 controls refuse at every
    # sales text belt (next120) but invisible format / bidi
    # controls (U+202A-202E, U+2066-2069, U+2060-2064,
    # U+200B, U+2028/2029, U+FEFF) stored/searched verbatim,
    # spoofing the displayed name/text (U+202E reverses what
    # follows). They refuse like C0/DEL/C1 at all 15 sales/
    # tenancy sites (header, search/source/audit, zone,
    # signup, lead, image_url literal/decoded, domains,
    # ledger q, manifest name). ZWNJ/ZWJ and LRM/RLM/ALM
    # script marks keep their pinned lanes.
    # Next120 A fresh (next119 residual): sales C1-control
    # lanes judged C0/DEL only -- tenant-header text, the
    # search/source belts and the delivery-zone text below
    # (plus signup names, lead serializer fields, ledger q
    # and the manifest name fallback) let a C1 control
    # (\x80-\x9f) store/search verbatim. DEL/C1 refuse
    # like C0 at every sales text belt; exact non-ASCII
    # text keeps its pinned shape.
    # Next98 B fresh: ?q= was strip-coerced / truncated
    # (FE trims its search inputs). Exact plain search
    # text only, refused before any query.
    _raw = request.query_params.get("q") or ""
    if _raw and (
            _raw != _raw.strip()
            or len(_raw) > 120
            or any(ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
                   for _c in _raw)):
        return Response(
            {"detail": "Invalid search filter."},
            status=status.HTTP_400_BAD_REQUEST)
    return None


def _next_unique_slug(raw_value, *, fallback: str, max_length: int, used: set[str]) -> str:
    base = slugify(str(raw_value or "").strip()) or fallback
    base = base[:max_length].strip("-") or fallback
    candidate = base
    index = 2
    while candidate in used:
        suffix = f"-{index}"
        candidate = f"{base[: max(max_length - len(suffix), 1)]}{suffix}".strip("-")
        if not candidate:
            candidate = f"{fallback}-{index}"[:max_length]
        index += 1
    used.add(candidate)
    return candidate


def _build_tenant_settings_export_payload(tenant):
    profile_payload = {}
    categories_payload = []
    table_links_payload = []

    with schema_context(getattr(tenant, "schema_name", get_public_schema_name())):
        profile, _ = Profile.objects.get_or_create(tenant_id=tenant.id)
        profile_payload = dict(ProfileSerializer(instance=profile).data)

        # Bake the option ordering into the prefetch so we never re-query per dish.
        # Dishes come back in Dish.Meta.ordering = ("position", "name") — the exact order
        # the old explicit .order_by() applied — so iterating the prefetch cache directly
        # preserves output order while collapsing 1+N+M queries into ~3.
        categories = (
            Category.objects.select_related("super_category")
            .order_by("position", "name")
            .prefetch_related(
                Prefetch("dishes__options", queryset=DishOption.objects.order_by("id")),
                Prefetch("dishes__option_groups",
                         queryset=OptionGroup.objects.order_by("position", "name", "id")),
            )
        )
        for category in categories:
            dishes_payload = []
            for dish in category.dishes.all():
                # Heavy33 C: shop fields + option-group structure ride
                # the export; dropping them round-tripped a quote /
                # on-request / weight / pack product back as a plain
                # priced piece dish (stored price public again).
                groups = list(dish.option_groups.all())
                group_index = {group.id: i for i, group in enumerate(groups)}

                def _dec(value):
                    return None if value is None else str(value)

                options_payload = [
                    {
                        "name": option.name,
                        "name_i18n": option.name_i18n or {},
                        "price_delta": str(option.price_delta),
                        "is_required": bool(option.is_required),
                        "max_select": int(option.max_select),
                        "position": int(getattr(option, "position", 0) or 0),
                        "group": group_index.get(getattr(option, "group_id", None)),
                        "sku": getattr(option, "sku", "") or "",
                        "barcode": getattr(option, "barcode", "") or "",
                        "stock_qty": getattr(option, "stock_qty", None),
                        "image_url": getattr(option, "image_url", "") or "",
                        "is_available": bool(getattr(option, "is_available", True)),
                        "price_absolute": _dec(getattr(option, "price_absolute", None)),
                        "brand": getattr(option, "brand", "") or "",
                        "unit_label": getattr(option, "unit_label", "") or "",
                    }
                    for option in dish.options.all()
                ]
                dishes_payload.append(
                    {
                        "name": dish.name,
                        "name_i18n": dish.name_i18n or {},
                        "slug": dish.slug,
                        "description": dish.description,
                        "description_i18n": dish.description_i18n or {},
                        "price": str(dish.price),
                        "currency": dish.currency,
                        "image_url": dish.image_url,
                        "position": int(dish.position),
                        "is_published": bool(dish.is_published),
                        "tags": list(getattr(dish, "tags", None) or []),
                        "allergens": list(getattr(dish, "allergens", None) or []),
                        "is_available": bool(getattr(dish, "is_available", True)),
                        "stock_qty": getattr(dish, "stock_qty", None),
                        "low_stock_threshold": int(
                            getattr(dish, "low_stock_threshold", 3) or 0),
                        "cost_price": _dec(getattr(dish, "cost_price", None)),
                        "availability_schedule": getattr(
                            dish, "availability_schedule", None),
                        "attributes": dict(getattr(dish, "attributes", None) or {}),
                        "gallery_urls": list(getattr(dish, "gallery_urls", None) or []),
                        "selling_mode": getattr(dish, "selling_mode", "piece") or "piece",
                        "unit_step": _dec(getattr(dish, "unit_step", None)),
                        "min_qty": _dec(getattr(dish, "min_qty", None)),
                        "weight_tolerance_pct": _dec(
                            getattr(dish, "weight_tolerance_pct", None)),
                        "price_visibility": getattr(
                            dish, "price_visibility", "public") or "public",
                        "pack_min_qty": getattr(dish, "pack_min_qty", None),
                        "pack_step_qty": getattr(dish, "pack_step_qty", None),
                        "stock_on_confirmation": bool(
                            getattr(dish, "stock_on_confirmation", False)),
                        "is_demo": bool(getattr(dish, "is_demo", False)),
                        "stock_auto_zeroed": bool(
                            getattr(dish, "stock_auto_zeroed", False)),
                        "option_groups": [
                            {
                                "name": group.name,
                                "name_i18n": group.name_i18n or {},
                                "min_select": int(group.min_select),
                                "max_select": int(group.max_select),
                                "position": int(group.position),
                            }
                            for group in groups
                        ],
                        "options": options_payload,
                    }
                )

            categories_payload.append(
                {
                    # Lets an import back into this tenant keep each category under
                    # its own super category (unknown slugs fall back to the default).
                    "super_category": category.super_category.slug,
                    "name": category.name,
                    "name_i18n": category.name_i18n or {},
                    "slug": category.slug,
                    "description": category.description,
                    "description_i18n": category.description_i18n or {},
                    "image_url": category.image_url,
                    "position": int(category.position),
                    "is_published": bool(category.is_published),
                    "dishes": dishes_payload,
                }
            )

        table_links_payload = [
            {
                "label": table.label,
                "slug": table.slug,
                "position": int(table.position),
                "is_active": bool(table.is_active),
            }
            for table in TableLink.objects.order_by("position", "label", "id")
        ]

    domains = list(tenant.domains.order_by("-is_primary", "id").values_list("domain", flat=True))
    return {
        "version": TENANT_SETTINGS_EXPORT_VERSION,
        "exported_at": timezone.now().isoformat(),
        "tenant": {
            "id": tenant.id,
            "name": tenant.name,
            "slug": tenant.slug,
            "schema_name": tenant.schema_name,
            "is_active": bool(tenant.is_active),
            "lifecycle_status": getattr(tenant, "lifecycle_status", ""),
            "plan_code": external_plan_code(getattr(getattr(tenant, "plan", None), "code", "")),
            "plan_name": plan_display_name(
                getattr(getattr(tenant, "plan", None), "code", ""),
                fallback=getattr(getattr(tenant, "plan", None), "name", ""),
            ),
            "domains": domains,
        },
        "profile": profile_payload,
        "categories": categories_payload,
        "table_links": table_links_payload,
    }


def _coerce_payload_list(value, *, field_name: str):
    if value is None:
        return None
    if not isinstance(value, list):
        raise ValueError(f"'{field_name}' must be a list.")
    return value


_I18N_LOCALE_RE = re.compile(r"^[a-z]{2}(?:-[a-z]{2})?$")


def _coerce_i18n_dict(value, *, field_name: str, max_length: int,
                      multiline=False):
    if value in (None, ""):
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"'{field_name}' must be an object.")
    cleaned = {}
    for raw_locale, raw_text in value.items():
        locale = str(raw_locale or "").strip().lower().replace("_", "-")
        if not locale or not _I18N_LOCALE_RE.match(locale):
            raise ValueError(f"'{field_name}' locale must be like 'en', 'fr', or 'ar'.")
        # Next40 A fresh: a non-string i18n text str()-coerced to
        # "['x']" and was stored as the translated name.
        if raw_text is not None and not isinstance(raw_text, str):
            raise ValueError(f"'{field_name}' values must be text.")
        # Next124 A fresh: i18n text judged type/length only --
        # control/invisible text imported verbatim pre-wipe
        # (the menu serializer i18n belt, next122 C, refuses
        # it). Description translations keep newline/tab;
        # ZWNJ/ZWJ + LRM/RLM/ALM marks stay allowed.
        if isinstance(raw_text, str) and any(
                not (multiline and _c in "\n\t")
                and (ord(_c) < 32 or 127 <= ord(_c) <= 159
                     or ord(_c) == 0x200b
                     or 0x2028 <= ord(_c) <= 0x202e
                     or 0x2060 <= ord(_c) <= 0x2069
                     or ord(_c) == 0xfeff) for _c in raw_text):
            raise ValueError(
                f"'{field_name}' values must be plain text.")
        text = (raw_text or "").strip()
        if not text:
            continue
        # Next47 A fresh: locale keys normalise (strip/lower/
        # underscore->hyphen), so {"EN": ..., "en": ...} or
        # {"en_US": ..., "en-us": ...} silently overwrote the first
        # translation and the wipe imported with one lost. Two real
        # texts for one normalised locale refuse pre-wipe; an empty
        # side is dropped above and still passes.
        if locale in cleaned:
            raise ValueError(
                f"'{field_name}' has duplicate locale '{locale}'.")
        # Next48 A carried: main text overlong refuses pre-wipe
        # (next42) but an overlong translation silently truncated
        # at the same bound, so the wipe imported with a cut
        # translation and no refusal. Refuse instead; the stripped
        # text is the stored form, so exact bounds still pass.
        if len(text) > max_length:
            raise ValueError(
                f"'{field_name}' must be {max_length} characters "
                "or fewer.")
        cleaned[locale] = text
    return cleaned


def _settings_shop_dish_values(raw_dish, where):
    """Heavy33 C: strict shop-field values for one imported dish.

    Missing fields keep legacy defaults (pre-v3 exports import as
    plain piece dishes, as before); present-but-garbage values refuse
    BEFORE the menu wipe instead of silently downgrading a quote /
    weight / pack product to a priced piece dish. Gallery /
    attributes / tags / allergens / schedule reuse the DishSerializer
    validators so import truth == API truth.
    """
    from decimal import Decimal, InvalidOperation

    def _enum(field, allowed, default):
        value = raw_dish.get(field)
        if value is None:
            return default
        if not isinstance(value, str) or value.strip().lower() not in allowed:
            raise ValueError(f"{where}.{field} is not a known value.")
        return value.strip().lower()

    def _bool(field, default):
        if field not in raw_dish or raw_dish[field] is None:
            return default
        if not isinstance(raw_dish[field], bool):
            raise ValueError(f"{where}.{field} must be a boolean.")
        return raw_dish[field]

    def _opt_int(field, *, lo, hi):
        value = raw_dish.get(field)
        if value is None:
            return None
        # Heavy36-D: unbounded digit string crashed int() past the
        # conversion cap instead of the named refusal.
        if isinstance(value, bool) or not (
                isinstance(value, int)
                or (isinstance(value, str)
                    and value.strip().isascii()
                    and value.strip().isdigit()
                    and len(value.strip()) <= 19)):
            raise ValueError(f"{where}.{field} must be an integer.")
        value = int(value)
        if not lo <= value <= hi:
            raise ValueError(f"{where}.{field} is out of range.")
        return value

    def _opt_decimal(field, *, lo, hi, places, lo_exclusive=False):
        value = raw_dish.get(field)
        if value is None:
            return None
        # Heavy36 B: unicode/underscore digit spellings refuse.
        # Heavy49 B: exponent/shorthand too (cost_price / weight
        # knobs) -- plain decimal text only (house regex, the
        # _money sibling shape); JSON numbers unchanged.
        if isinstance(value, bool) or not isinstance(value, (int, float, str)) or (
                isinstance(value, str)
                and not re.fullmatch(
                    r"[+-]?[0-9]+(\.[0-9]+)?", value.strip())):
            raise ValueError(f"{where}.{field} must be a number.")
        try:
            amount = Decimal(str(value).strip())
        except (InvalidOperation, ValueError):
            raise ValueError(f"{where}.{field} must be a number.") from None
        quantum = Decimal(1).scaleb(-places)
        if (not amount.is_finite()
                or amount > Decimal(hi)
                or (amount <= Decimal(lo) if lo_exclusive
                    else amount < Decimal(lo))
                or amount != amount.quantize(quantum)):
            raise ValueError(f"{where}.{field} is out of range.")
        return amount

    from menu.serializers import DishSerializer
    from rest_framework import serializers as _drf_serializers
    _dish_ser = DishSerializer()

    def _via_serializer(field, validator, default):
        if field not in raw_dish or raw_dish[field] is None:
            return default
        try:
            return validator(raw_dish[field])
        except _drf_serializers.ValidationError as exc:
            raise ValueError(f"{where}.{field}: {exc.detail}") from None

    for _list_field in ("tags", "allergens"):
        _raw_list = raw_dish.get(_list_field)
        if _raw_list is not None and (
                not isinstance(_raw_list, list)
                or any(not isinstance(item, str) for item in _raw_list)):
            raise ValueError(f"{where}.{_list_field} must be a list of text.")

    selling_mode = _enum(
        "selling_mode", ("piece", "weight", "quote", "service"), "piece")
    unit_step = _opt_decimal(
        "unit_step", lo="0", hi="100", places=3, lo_exclusive=True)
    min_qty = _opt_decimal(
        "min_qty", lo="0", hi="999", places=3, lo_exclusive=True)
    tolerance = _opt_decimal(
        "weight_tolerance_pct", lo="0", hi="50", places=2)
    if selling_mode == "weight":
        # Mirror DishSerializer.validate defaults + reachable minimum.
        if unit_step is None:
            unit_step = Decimal("0.250")
        if min_qty is None:
            min_qty = unit_step
        if tolerance is None:
            tolerance = Decimal("10.00")
        if min_qty < unit_step or (min_qty % unit_step) != 0:
            raise ValueError(
                f"{where}.min_qty must be a multiple of the weight step.")
    else:
        # Stale weight knobs never leak into a piece/quote product.
        unit_step = min_qty = tolerance = None

    pack_min = _opt_int("pack_min_qty", lo=1, hi=9999)
    pack_step = _opt_int("pack_step_qty", lo=1, hi=9999)
    if pack_min is not None and pack_min % (pack_step or 1) != 0:
        raise ValueError(
            f"{where}.pack_min_qty must be a multiple of the pack step.")

    low_stock = _opt_int("low_stock_threshold", lo=0, hi=32767)
    return {
        "tags": _via_serializer("tags", _dish_ser.validate_tags, []),
        "allergens": _via_serializer(
            "allergens", _dish_ser.validate_allergens, []),
        "is_available": _bool("is_available", True),
        "stock_qty": _opt_int("stock_qty", lo=0, hi=2147483647),
        "low_stock_threshold": 3 if low_stock is None else low_stock,
        "cost_price": _opt_decimal(
            "cost_price", lo="0", hi="999999.99", places=2),
        "availability_schedule": _via_serializer(
            "availability_schedule",
            _dish_ser.validate_availability_schedule, None),
        "attributes": _via_serializer(
            "attributes", _dish_ser.validate_attributes, {}),
        "gallery_urls": _via_serializer(
            "gallery_urls", _dish_ser.validate_gallery_urls, []),
        "selling_mode": selling_mode,
        "unit_step": unit_step,
        "min_qty": min_qty,
        "weight_tolerance_pct": tolerance,
        "price_visibility": _enum(
            "price_visibility", ("public", "on_request"), "public"),
        "pack_min_qty": pack_min,
        "pack_step_qty": pack_step,
        "stock_on_confirmation": _bool("stock_on_confirmation", False),
        "is_demo": _bool("is_demo", False),
        "stock_auto_zeroed": _bool("stock_auto_zeroed", False),
    }


def _settings_shop_groups(raw_dish, where):
    """Heavy33 C: option-group rows for one imported dish (strict)."""
    groups = raw_dish.get("option_groups")
    if groups is None:
        return []
    if not isinstance(groups, list):
        raise ValueError(f"{where}.option_groups must be a list.")
    cleaned = []
    for index, raw_group in enumerate(groups):
        gwhere = f"{where}.option_groups[{index}]"
        if not isinstance(raw_group, dict):
            raise ValueError(f"{gwhere} must be an object.")
        # Heavy39-D: unknown group keys were silently ignored (a
        # typo'd mx_select imported the default after the wipe --
        # the row-key refusal next44-A never reached group rows)
        # and an overlong name silently truncated at 150.
        _unknown_group_keys = sorted(
            str(key)[:80] for key in raw_group
            if key not in {"name", "name_i18n", "min_select",
                           "max_select", "position"})
        if _unknown_group_keys:
            raise ValueError(
                f"{gwhere} has unknown keys: "
                + ", ".join(_unknown_group_keys) + ".")
        name = raw_group.get("name")
        if name is not None and not isinstance(name, str):
            raise ValueError(f"{gwhere}.name must be text.")
        if name is not None and len(name.strip()) > 150:
            raise ValueError(
                f"{gwhere}.name must be 150 characters or fewer.")
        values = {"name": (name or "").strip() or f"Group {index + 1}",
                  "name_i18n": _coerce_i18n_dict(
                      raw_group.get("name_i18n"),
                      field_name=f"{gwhere}.name_i18n", max_length=150)}
        for field in ("min_select", "max_select", "position"):
            value = raw_group.get(field)
            if value is None:
                values[field] = 0 if field == "position" else 1
                continue
            if isinstance(value, bool) or not (
                    isinstance(value, int)
                    or (isinstance(value, str) and value.strip().isascii()
                        and value.strip().isdigit()
                        and len(value.strip()) <= 19)):
                raise ValueError(f"{gwhere}.{field} must be an integer.")
            if not 0 <= int(value) <= 2147483647:
                raise ValueError(f"{gwhere}.{field} is out of range.")
            values[field] = int(value)
        # Heavy39-D: min above max imported a group no cart could
        # ever satisfy, discovered only at checkout after the wipe.
        if values["min_select"] > values["max_select"]:
            raise ValueError(
                f"{gwhere}.min_select cannot exceed max_select.")
        cleaned.append(values)
    return cleaned


def _settings_shop_option_values(raw_option, where, group_count):
    """Heavy33 C: variant values for one imported option (strict).

    Returns (create_kwargs, group_index_or_None). Codes/brand/unit
    mirror the serializer caps + control-char refusal (they ride the
    WhatsApp quote line); a group index outside the dish's groups
    refuses instead of silently ungrouping the variant.
    """
    from decimal import Decimal, InvalidOperation

    def _code(field, max_len):
        value = raw_option.get(field)
        if value is None:
            return ""
        if not isinstance(value, str):
            raise ValueError(f"{where}.{field} must be text.")
        text = value.strip()
        if len(text) > max_len:
            raise ValueError(f"{where}.{field} is too long.")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
            raise ValueError(f"{where}.{field} must not contain control characters.")
        return text

    stock = raw_option.get("stock_qty")
    if stock is not None:
        if isinstance(stock, bool) or not (
                isinstance(stock, int)
                or (isinstance(stock, str) and stock.strip().isascii()
                    and stock.strip().isdigit()
                    and len(stock.strip()) <= 19)):
            raise ValueError(f"{where}.stock_qty must be an integer.")
        stock = int(stock)
        if not 0 <= stock <= 2147483647:
            raise ValueError(f"{where}.stock_qty is out of range.")

    absolute = raw_option.get("price_absolute")
    if absolute is not None:
        # Heavy39-D: the one money lane the unicode/underscore
        # sweep missed -- Decimal() parsed Arabic-Indic digits and
        # "1_2.50" onto a variant price never typed in ASCII
        # (dish price / price_delta already refused via _money).
        # Heavy49 B: exponent/shorthand variant price too --
        # plain decimal text only (house regex).
        if isinstance(absolute, bool) or not isinstance(
                absolute, (int, float, str)) or (
                isinstance(absolute, str)
                and not re.fullmatch(
                    r"[+-]?[0-9]+(\.[0-9]+)?", absolute.strip())):
            raise ValueError(f"{where}.price_absolute must be a number.")
        try:
            absolute = Decimal(str(absolute).strip())
        except (InvalidOperation, ValueError):
            raise ValueError(
                f"{where}.price_absolute must be a number.") from None
        if (not absolute.is_finite() or absolute < 0
                or absolute > Decimal("999999.99")
                or absolute != absolute.quantize(Decimal("0.01"))):
            raise ValueError(f"{where}.price_absolute is out of range.")

    is_available = raw_option.get("is_available", True)
    if not isinstance(is_available, bool):
        raise ValueError(f"{where}.is_available must be a boolean.")
    position = raw_option.get("position")
    if position is not None and (
            isinstance(position, bool) or not isinstance(position, int)
            or not 0 <= position <= 2147483647):
        raise ValueError(f"{where}.position must be an integer.")
    image_url = raw_option.get("image_url")
    if image_url is not None and (
            not isinstance(image_url, str) or len(image_url.strip()) > 200):
        raise ValueError(f"{where}.image_url must be text.")

    group = raw_option.get("group")
    if group is not None:
        if isinstance(group, bool) or not isinstance(group, int) \
                or not 0 <= group < group_count:
            raise ValueError(f"{where}.group is out of range.")

    return {
        "position": position or 0,
        "sku": _code("sku", 64),
        "barcode": _code("barcode", 64),
        "stock_qty": stock,
        "image_url": (image_url or "").strip(),
        "is_available": is_available,
        "price_absolute": absolute,
        "brand": _code("brand", 80),
        "unit_label": _code("unit_label", 40),
    }, group


def _validate_settings_import_payload(categories_payload, table_links_payload,
                                      profile_payload=None):
    """Next14 A fresh: reject coerced types before the import wipes
    the menu. bool("false") published hidden categories/dishes,
    activated table links and made optional extras required;
    int(1.9/True) truncated position/max_select; list names stored
    as "['x']"; a bad dish price was only discovered after the
    whole-menu delete (atomic rollback saved the DB, the wipe ran
    first). Export-shaped payloads (real bools/ints/text, money as
    decimal strings) pass unchanged."""
    from decimal import Decimal, InvalidOperation
    from urllib.parse import urlparse

    def _text(row, field, where, multiline=False):
        value = row.get(field)
        if value is not None and not isinstance(value, str):
            raise ValueError(f"{where}.{field} must be text.")
        # Next124 A fresh: category/dish/option/table name,
        # description and label text judged type/length only
        # -- control/invisible text imported verbatim
        # pre-wipe and spoofed the public menu identity (the
        # header/slug/image lanes and menu serializers
        # already refuse it). Descriptions keep newline/tab;
        # ZWNJ/ZWJ + LRM/RLM/ALM marks stay allowed.
        if isinstance(value, str) and any(
                not (multiline and _c in "\n\t")
                and (ord(_c) < 32 or 127 <= ord(_c) <= 159
                     or ord(_c) == 0x200b
                     or 0x2028 <= ord(_c) <= 0x202e
                     or 0x2060 <= ord(_c) <= 0x2069
                     or ord(_c) == 0xfeff) for _c in value):
            raise ValueError(
                f"{where}.{field} must be plain text.")

    def _bounded_text(row, field, where, max_length, *, strip=False):
        # Next42 A fresh: overlong text was silently truncated at
        # create (name[:150] etc.) after the wipe. Refuse instead;
        # exact model bounds still pass.
        value = row.get(field)
        if value is None:
            return
        text = value.strip() if strip else value
        if len(text) > max_length:
            raise ValueError(
                f"{where}.{field} must be {max_length} characters or fewer.")

    def _slug(row, field, where, max_length):
        # Next42 A carried: slug garbage ("!!!", "a b", overlong) was
        # silently rewritten to the fallback/truncated slug. Export
        # carries slugify output; anything else refuses pre-wipe.
        value = row.get(field)
        if value is None or value == "":
            return
        # Next104 A residual: a padded slug strip-canonicalised
        # into a URL never typed in plain form; export slugs
        # are exact. Padded (incl. blank-space) refuses.
        if value != value.strip():
            raise ValueError(f"{where}.{field} must be a valid slug.")
        slug = value
        if len(slug) > max_length or not re.fullmatch(
                r"[a-z0-9]+(?:[-_][a-z0-9]+)*", slug):
            raise ValueError(f"{where}.{field} must be a valid slug.")

    def _image_url(row, where):
        # Next42 A carried: image_url scheme was not swept -- a
        # javascript:/data:/protocol-relative URL was stored verbatim
        # and rendered as an <img> src. Blank, a local /media/ path,
        # or an absolute http(s) URL only.
        value = row.get("image_url")
        if value is None or value == "":
            return
        # Next105 A residual: a padded image_url strip-
        # canonicalised into a URL never typed in plain form;
        # export URLs are exact. Padded (incl. blank-space)
        # refuses pre-wipe.
        if value != value.strip():
            raise ValueError(f"{where}.image_url must be a valid URL.")
        url = value
        # Next117 A fresh: literal C0/space and encoded/
        # literal traversal refused, but a literal DEL/C1
        # control character (\x7f, \x80-\x9f) stored
        # verbatim pre-wipe. DEL/C1 controls refuse like
        # C0; non-ASCII letters, /media/ and blank lanes
        # keep their pinned shapes.
        if len(url) > 2000 or any(
                ch.isspace() or ord(ch) < 32
                or 127 <= ord(ch) <= 159 or ord(ch) == 0x200b or 0x2028 <= ord(ch) <= 0x202e or 0x2060 <= ord(ch) <= 0x2069 or ord(ch) == 0xfeff for ch in url):
            raise ValueError(f"{where}.image_url must be a valid URL.")
        # Next114 A fresh: the image_url authority was never
        # judged -- a userinfo URL (example.com@evil.com
        # renders the evil host), a garbage/out-of-range
        # port, a backslash authority, a fragment, or a
        # garbage host (underscore / hyphen-edged / empty
        # label) stored verbatim pre-wipe. Exact authority
        # shape: http(s) on a plain dotted host or localhost,
        # optional valid port, no userinfo/backslash/
        # fragment; /media/ and blank lanes stay pinned.
        if "\\" in url or "#" in url:
            raise ValueError(f"{where}.image_url must be a valid URL.")
        # Next115 A fresh: the authority judged above, but the
        # path/query percent shape was never judged -- a
        # garbage escape ("%zz"), an encoded traversal
        # ("/media/%2e%2e/secret") or an encoded control
        # character ("%0a") stored verbatim pre-wipe. Every
        # "%" is a hex escape, no decoded control character,
        # no decoded "." / ".." path segment; sound escapes
        # and query strings keep their pinned shapes.
        if "%" in url:
            from urllib.parse import unquote as _unquote

            if re.search(r"%(?![0-9A-Fa-f]{2})", url):
                raise ValueError(
                    f"{where}.image_url must be a valid URL.")
            _decoded = _unquote(url)
            # Next117 A fresh: an encoded C1 control
            # (%c2%80/%c2%85/%c2%9f) decoded past the
            # C0/DEL check above; decoded DEL/C1 refuse
            # too, sound escapes keep their pinned shape.
            if any(ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
                   for _c in _decoded) or any(
                    _seg in (".", "..") for _seg in
                    _decoded.split("?", 1)[0].split("/")):
                raise ValueError(
                    f"{where}.image_url must be a valid URL.")
        # Next116 A fresh: encoded traversal refused above,
        # but a literal unencoded "." / ".." path segment in
        # an absolute image_url without "%" (or "/media/./x")
        # stored verbatim pre-wipe. Literal dot segments in
        # the path refuse; dotted filenames, query strings,
        # /media/ and blank lanes keep their pinned shapes.
        if any(_seg in (".", "..") for _seg in
               url.split("?", 1)[0].split("/")):
            raise ValueError(
                f"{where}.image_url must be a valid URL.")
        if url.startswith("/media/") and ".." not in url.split("/"):
            return
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"{where}.image_url must be a valid URL.")
        try:
            _port = parsed.port
        except ValueError:
            _port = -1
        _host = parsed.hostname or ""
        if parsed.username or parsed.password or "@" in parsed.netloc \
                or _port is not None and not 1 <= _port <= 65535 \
                or ":" in parsed.netloc and _port is None \
                or not re.fullmatch(
                    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
                    r"(?:\.[A-Za-z0-9]"
                    r"(?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*",
                    _host) \
                or ("." not in _host
                    and _host.casefold() != "localhost"):
            raise ValueError(f"{where}.image_url must be a valid URL.")
        # Next118 A fresh: image host shape judged above, but
        # a fake punycode label (xn--a, xn--abc, xn---a --
        # not real IDNA punycode, the tenant-domain rule
        # next112/113) stored verbatim pre-wipe. An xn--
        # label must IDNA-decode to non-ASCII text and
        # round-trip; sound punycode, localhost, /media/
        # and blank lanes keep their pinned shapes.
        for _label in _host.split("."):
            if not _label.casefold().startswith("xn--"):
                continue
            try:
                _decoded_label = _label.casefold().encode(
                    "ascii").decode("idna")
            except (UnicodeError, ValueError):
                raise ValueError(
                    f"{where}.image_url must be a valid URL.")
            if not _decoded_label or not any(
                    ord(_c) > 127 for _c in _decoded_label) \
                    or _decoded_label.encode(
                        "idna").decode("ascii") \
                    != _label.casefold():
                raise ValueError(
                    f"{where}.image_url must be a valid URL.")
        # Next119 A fresh: image host shape/punycode judged
        # above, but the host TLD/length was never judged --
        # a numeric/one-letter/alphanumeric TLD (example.123,
        # example.c, example.a1), a garbage IP-like host
        # (999.999.999.999, 1.2.3.4.5, leading-zero octets
        # browsers read as octal) or a host past the 253-char
        # DNS cap stored verbatim pre-wipe, while the
        # tenant-domain rule (next110/111) refuses all three.
        # Refuse those; sound dotted hosts, sound punycode,
        # localhost, a plain valid IPv4 literal, /media/ and
        # blank lanes keep their pinned shapes.
        _labels = _host.split(".")
        _is_ipv4 = len(_labels) == 4 and all(
            _label.isdigit() and str(int(_label)) == _label
            and int(_label) <= 255 for _label in _labels)
        if len(_host) > 253 or (
                "." in _host and not _is_ipv4
                and not re.fullmatch(
                    r"[A-Za-z]{2,}|xn--[A-Za-z0-9-]{2,}",
                    _labels[-1], re.IGNORECASE)):
            raise ValueError(
                f"{where}.image_url must be a valid URL.")

    def _bool(row, field, where):
        if field in row and not isinstance(row[field], bool):
            raise ValueError(f"{where}.{field} must be a boolean.")

    def _int(row, field, where):
        if field not in row or row[field] in (None, ""):
            return
        value = row[field]
        # Next104 A residual: a padded digit string (" 1 ")
        # strip-canonicalised; export ints are exact (real ints
        # or exact digit strings). Padded refuses pre-wipe.
        if isinstance(value, str) and value != value.strip():
            raise ValueError(f"{where}.{field} must be an integer.")
        # Next105 A residual: a leading-zero digit string
        # ("007", "-0") canonicalised to an int never typed in
        # plain form; export ints are exact. Refuse pre-wipe.
        if isinstance(value, str):
            _digits = value[1:] if value[:1] == "-" else value
            if len(_digits) > 1 and _digits.startswith("0"):
                raise ValueError(
                    f"{where}.{field} must be an integer.")
            if value == "-0":
                raise ValueError(
                    f"{where}.{field} must be an integer.")
        if isinstance(value, bool) or not (
                isinstance(value, int)
                or (isinstance(value, str)
                    and value.lstrip("-").isascii()
                    and value.lstrip("-").isdigit()
                    and len(value.lstrip("-")) <= 19)):
            raise ValueError(f"{where}.{field} must be an integer.")
        # Next41 A carried: position/max_select bounds were not
        # swept -- a negative silently clamped at create and a
        # >int4 value only overflowed AFTER the menu wipe.
        # PositiveIntegerField range, refused before any delete.
        if not 0 <= int(value) <= 2147483647:
            raise ValueError(f"{where}.{field} is out of range.")

    def _money(row, field, where, *, allow_negative=False,
               max_abs="999999.99"):
        if field not in row:
            return
        value = row[field]
        # Heavy36 B: unicode/underscore digit spellings refuse.
        if isinstance(value, bool) or not isinstance(
                value, (int, float, str)) or (
                isinstance(value, str)
                and (not value.isascii() or "_" in value)):
            raise ValueError(f"{where}.{field} must be a number.")
        # Next66 A fresh: Decimal(str(...)) coerced respelled text
        # -- underscore (4_5), exponent (1e1), Arabic-Indic /
        # fullwidth digits -- so an imported price/delta landed at
        # an amount never typed in plain form. Plain decimal text
        # only for string money; JSON numbers unchanged.
        if isinstance(value, str):
            # Next104 A residual: padded money text (" 45.00 ")
            # strip-canonicalised; export money strings are
            # exact. Padded refuses pre-wipe.
            if value != value.strip():
                raise ValueError(
                    f"{where}.{field} must be a number.")
            _text = value
            _body = _text[1:] if _text[:1] in "+-" else _text
            if not _text.isascii() or _body.count(".") > 1 \
                    or not _body.replace(".", "", 1).isdigit():
                raise ValueError(f"{where}.{field} must be a number.")
            # Next106 A residual: leading-zero money text
            # ("007.00", "-0.00") canonicalised to an amount
            # never typed in plain form; _int refuses the same
            # respelling (next105 A) and export money strings
            # are exact. Refuse pre-wipe; the carried plain
            # forms (.5 / 5. / +99) stay.
            _int_part = _body.split(".", 1)[0]
            if len(_int_part) > 1 and _int_part.startswith("0"):
                raise ValueError(
                    f"{where}.{field} must be a number.")
            if _text[:1] == "-" and not _body.replace(
                    ".", "", 1).strip("0"):
                raise ValueError(
                    f"{where}.{field} must be a number.")
        try:
            amount = Decimal(str(value).strip())
        except (InvalidOperation, ValueError):
            raise ValueError(f"{where}.{field} must be a number.")
        if not amount.is_finite() or (amount < 0 and not allow_negative):
            raise ValueError(f"{where}.{field} must be a number.")
        # Next41 A carried: sub-cent/huge money was not swept -- a
        # sub-cent price rounded silently in numeric(8,2) and a
        # huge price only overflowed at create, after the wipe.
        # Bound first (quantize on a huge exponent can itself
        # raise), then exact 2dp.
        if abs(amount) > Decimal(max_abs):
            raise ValueError(f"{where}.{field} is out of range.")
        if amount != amount.quantize(Decimal("0.01")):
            raise ValueError(f"{where}.{field} must have at most 2 decimals.")

    # Next43 A carried: unknown profile keys were silently ignored by
    # the serializer lane (a typo'd key imported as a no-op profile
    # update, after the menu wipe). Refuse pre-wipe; the read-only
    # keys an export carries are serializer fields and pass.
    if profile_payload is not None:
        if not isinstance(profile_payload, dict):
            raise ValueError("'profile' must be an object.")
        _known_profile_keys = set(ProfileSerializer().fields)
        _unknown_profile_keys = sorted(
            str(key)[:80] for key in profile_payload
            if key not in _known_profile_keys)
        if _unknown_profile_keys:
            raise ValueError(
                "'profile' has unknown keys: "
                + ", ".join(_unknown_profile_keys) + ".")

    def _claim_slug(row, name_field, fallback_name, fallback_slug,
                    where, max_length, used):
        # Next43 A carried: duplicate slugs were silently uniquified
        # at create (mains -> mains-2) after the wipe, so imported
        # URLs differed from the payload with no refusal. Claim the
        # effective slug (explicit, else derived from the name/label
        # exactly as the import derives it); a repeat refuses.
        raw_slug = row.get("slug")
        raw_name = row.get(name_field)
        name = raw_name.strip() if isinstance(raw_name, str) else ""
        source = (raw_slug.strip()
                  if isinstance(raw_slug, str) and raw_slug.strip()
                  else (name or fallback_name))
        base = slugify(source) or fallback_slug
        base = base[:max_length].strip("-") or fallback_slug
        if base in used:
            raise ValueError(
                f"{where}.slug is duplicated in the import payload.")
        used.add(base)

    # Next44 A carried: unknown keys inside category/dish/option/
    # table rows were silently ignored (a typo'd ``prce`` imported
    # the dish at the default price after the wipe). Refuse pre-wipe;
    # the keys an export writes are the known set per row kind.
    def _unknown_row_keys(row, known, where):
        unknown = sorted(
            str(key)[:80] for key in row if key not in known)
        if unknown:
            raise ValueError(
                f"{where} has unknown keys: " + ", ".join(unknown) + ".")

    _category_keys = {
        "super_category", "name", "name_i18n", "slug", "description",
        "description_i18n", "image_url", "position", "is_published",
        "dishes",
    }
    _dish_keys = {
        "name", "name_i18n", "slug", "description",
        "description_i18n", "price", "currency", "image_url",
        "position", "is_published", "options",
        # Heavy34 union: heavy33-C export v3 shop fields are known
        # keys (validated by _settings_shop_dish_values/groups);
        # next44-A unknown-key refusal still catches typos.
        "allergens", "attributes", "availability_schedule",
        "cost_price", "gallery_urls", "is_available", "is_demo",
        "low_stock_threshold", "min_qty", "option_groups",
        "pack_min_qty", "pack_step_qty", "price_visibility",
        "selling_mode", "stock_auto_zeroed",
        "stock_on_confirmation", "stock_qty",
        "tags", "unit_step", "weight_tolerance_pct",
    }
    _option_keys = {
        "name", "name_i18n", "price_delta", "is_required",
        "max_select",
        # Heavy34 union: heavy33-C variant export keys (validated
        # by _settings_shop_option_values).
        "barcode", "brand", "group", "image_url", "is_available",
        "position", "price_absolute", "sku", "stock_qty",
        "unit_label",
    }
    _table_keys = {"label", "slug", "position", "is_active"}

    _category_slugs_seen: set[str] = set()
    _dish_slugs_seen: set[str] = set()
    for index, raw_category in enumerate(categories_payload or []):
        where = f"categories[{index}]"
        if not isinstance(raw_category, dict):
            raise ValueError(f"{where} must be an object.")
        _unknown_row_keys(raw_category, _category_keys, where)
        for field in ("slug", "image_url", "super_category"):
            _text(raw_category, field, where)
        _text(raw_category, "name", where)
        _text(raw_category, "description", where, multiline=True)
        _bounded_text(raw_category, "name", where, 150, strip=True)
        _bounded_text(raw_category, "description", where, 1000)
        _slug(raw_category, "slug", where, 160)
        _claim_slug(raw_category, "name", f"Category {index + 1}",
                    "category", where, 160, _category_slugs_seen)
        _slug(raw_category, "super_category", where, 160)
        _image_url(raw_category, where)
        _bool(raw_category, "is_published", where)
        _int(raw_category, "position", where)
        _coerce_i18n_dict(raw_category.get("name_i18n"),
                          field_name=f"{where}.name_i18n", max_length=150)
        _coerce_i18n_dict(raw_category.get("description_i18n"),
                          field_name=f"{where}.description_i18n",
                          max_length=1000, multiline=True)
        # Next40 A fresh: dishes=False/0/"" read as [] via `or []`,
        # so the wipe imported an empty category instead of refusing.
        dishes = raw_category.get("dishes")
        if dishes is None:
            dishes = []
        if not isinstance(dishes, list):
            raise ValueError(f"{where}.dishes must be a list.")
        for dish_index, raw_dish in enumerate(dishes):
            dwhere = f"{where}.dishes[{dish_index}]"
            if not isinstance(raw_dish, dict):
                raise ValueError(f"{dwhere} must be an object.")
            _unknown_row_keys(raw_dish, _dish_keys, dwhere)
            for field in ("slug", "image_url", "currency"):
                _text(raw_dish, field, dwhere)
            _text(raw_dish, "name", dwhere)
            _text(raw_dish, "description", dwhere, multiline=True)
            _bounded_text(raw_dish, "name", dwhere, 200, strip=True)
            _bounded_text(raw_dish, "description", dwhere, 1500)
            _slug(raw_dish, "slug", dwhere, 210)
            _claim_slug(raw_dish, "name",
                        f"Dish {index + 1}-{dish_index + 1}", "dish",
                        dwhere, 210, _dish_slugs_seen)
            _image_url(raw_dish, dwhere)
            # Next41 A fresh: a garbage currency ("MAD!"/"M") was
            # stored truncated to 8 chars; export carries a
            # 3-letter code (blank keeps the USD default).
            # Next105 A fresh: a padded currency (" MAD ")
            # strip-canonicalised like the padded slug/int/
            # money lanes (next104 A); export codes are exact.
            # Padded (incl. blank-space) refuses; the lowercase
            # respelling house shape stays.
            _raw_currency = raw_dish.get("currency") or ""
            if _raw_currency != _raw_currency.strip():
                raise ValueError(
                    f"{dwhere}.currency must be a 3-letter code.")
            _currency = _raw_currency.strip()
            if _currency and not (
                    len(_currency) == 3 and _currency.isascii()
                    and _currency.isalpha()):
                raise ValueError(f"{dwhere}.currency must be a 3-letter code.")
            _bool(raw_dish, "is_published", dwhere)
            _int(raw_dish, "position", dwhere)
            _money(raw_dish, "price", dwhere)
            _coerce_i18n_dict(raw_dish.get("name_i18n"),
                              field_name=f"{dwhere}.name_i18n",
                              max_length=200)
            _coerce_i18n_dict(raw_dish.get("description_i18n"),
                              field_name=f"{dwhere}.description_i18n",
                              max_length=1500, multiline=True)
            # Heavy33 C: shop fields/groups/variants strict pre-wipe.
            _settings_shop_dish_values(raw_dish, dwhere)
            _shop_groups = _settings_shop_groups(raw_dish, dwhere)
            options = raw_dish.get("options")
            if options is None:
                options = []
            if not isinstance(options, list):
                raise ValueError(f"{dwhere}.options must be a list.")
            for option_index, raw_option in enumerate(options):
                owhere = f"{dwhere}.options[{option_index}]"
                if not isinstance(raw_option, dict):
                    raise ValueError(f"{owhere} must be an object.")
                _unknown_row_keys(raw_option, _option_keys, owhere)
                _text(raw_option, "name", owhere)
                _bounded_text(raw_option, "name", owhere, 150, strip=True)
                _bool(raw_option, "is_required", owhere)
                _int(raw_option, "max_select", owhere)
                _money(raw_option, "price_delta", owhere,
                       allow_negative=True, max_abs="99999.99")
                _coerce_i18n_dict(raw_option.get("name_i18n"),
                                  field_name=f"{owhere}.name_i18n",
                                  max_length=150)
                _settings_shop_option_values(
                    raw_option, owhere, len(_shop_groups))
    _table_slugs_seen: set[str] = set()
    for index, raw_table in enumerate(table_links_payload or []):
        where = f"table_links[{index}]"
        if not isinstance(raw_table, dict):
            raise ValueError(f"{where} must be an object.")
        _unknown_row_keys(raw_table, _table_keys, where)
        for field in ("label", "slug"):
            _text(raw_table, field, where)
        _bounded_text(raw_table, "label", where, 40, strip=True)
        _slug(raw_table, "slug", where, 55)
        _claim_slug(raw_table, "label", f"Table {index + 1}", "table",
                    where, 55, _table_slugs_seen)
        _bool(raw_table, "is_active", where)
        _int(raw_table, "position", where)


def _apply_tenant_settings_import(*, tenant, payload, commit: bool = True):
    if not isinstance(payload, dict):
        raise ValueError("Import payload must be a JSON object.")
    # Next45 A carried: unknown top-level keys were silently ignored
    # (a typo'd ``categorie`` beside a valid ``profile`` imported the
    # profile only and reported success). Refuse pre-wipe; the export
    # keys are the known set, plus ``mode`` for the bare-body
    # fallback where the wrapper rides inside the payload.
    _unknown_top_keys = sorted(
        str(key)[:80] for key in payload
        if key not in {"version", "exported_at", "tenant", "profile",
                       "categories", "table_links", "mode"})
    if _unknown_top_keys:
        raise ValueError(
            "Import payload has unknown keys: "
            + ", ".join(_unknown_top_keys) + ".")

    # Next46 A carried: the header VALUES were not validated -- a
    # future-format export (version 999), a garbage tenant block or
    # a non-date exported_at imported silently and wiped the menu,
    # the mis-import the unknown-key refusals exist to prevent.
    # Refuse malformed header values pre-wipe; the values
    # themselves are never applied, so a foreign-tenant export
    # still imports (clone lane) and old/current versions pass.
    if "version" in payload:
        _version = payload["version"]
        if isinstance(_version, bool) or not isinstance(_version, int) \
                or not 1 <= _version <= TENANT_SETTINGS_EXPORT_VERSION:
            raise ValueError(
                "Import payload 'version' must be an export version "
                f"between 1 and {TENANT_SETTINGS_EXPORT_VERSION}.")
    if "exported_at" in payload:
        _exported_at = payload["exported_at"]
        _parsed_exported_at = None
        # Next106 A residual: a padded exported_at strip-
        # canonicalised and fromisoformat accepted respellings
        # no export writes (date-only, space separator, naive
        # no-offset, lowercase z, colon-less offset, short
        # fractional) before the wipe. Export stamps are
        # timezone.now().isoformat() exact (the Z shape pinned
        # next46 stays); anything else refuses pre-wipe.
        if isinstance(_exported_at, str) and re.fullmatch(
                r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}"
                r"(?:\.\d{6})?(?:Z|[+-]\d{2}:\d{2})",
                _exported_at):
            from datetime import datetime as _datetime

            try:
                _parsed_exported_at = _datetime.fromisoformat(
                    _exported_at.replace("Z", "+00:00"))
            except ValueError:
                _parsed_exported_at = None
        if _parsed_exported_at is not None:
            from datetime import timedelta as _timedelta

            if _parsed_exported_at > timezone.now() + _timedelta(
                    days=1):
                _parsed_exported_at = None
        if _parsed_exported_at is None:
            raise ValueError(
                "Import payload 'exported_at' must be an ISO datetime.")
    if "tenant" in payload:
        _tenant_block = payload["tenant"]
        if not isinstance(_tenant_block, dict):
            raise ValueError("Import payload 'tenant' must be an object.")
        _unknown_tenant_keys = sorted(
            str(key)[:80] for key in _tenant_block
            if key not in {"id", "name", "slug", "schema_name",
                           "is_active", "lifecycle_status", "plan_code",
                           "plan_name", "domains"})
        if _unknown_tenant_keys:
            raise ValueError(
                "Import payload 'tenant' has unknown keys: "
                + ", ".join(_unknown_tenant_keys) + ".")
        # Next107 A residual: header values beyond shape
        # imported silently pre-wipe -- negative/zero/huge
        # tenant.id, control text in name/slug/schema_name/
        # plan fields, a garbage lifecycle_status, whitespace
        # in slug-like fields, empty/duplicate domains. The
        # header is never applied (clone lane: sound foreign
        # values still import), but a header no export could
        # write is a mis-import and refuses pre-wipe.
        if "id" in _tenant_block and (
                isinstance(_tenant_block["id"], bool)
                or not isinstance(_tenant_block["id"], int)
                or not 1 <= _tenant_block["id"] <= 2 ** 63 - 1):
            raise ValueError("Import payload 'tenant.id' must be an integer.")
        for _field in ("name", "slug", "schema_name", "lifecycle_status",
                       "plan_code", "plan_name"):
            if _field in _tenant_block and not isinstance(
                    _tenant_block[_field], str):
                raise ValueError(
                    f"Import payload 'tenant.{_field}' must be text.")
            if _field in _tenant_block and any(
                    ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
                    for _c in _tenant_block[_field]):
                raise ValueError(
                    f"Import payload 'tenant.{_field}' must be plain text.")
        for _field in ("slug", "schema_name", "plan_code"):
            if _field in _tenant_block and any(
                    _c.isspace() for _c in _tenant_block[_field]):
                raise ValueError(
                    f"Import payload 'tenant.{_field}' must be plain text.")
        if "lifecycle_status" in _tenant_block and \
                _tenant_block["lifecycle_status"] not in (
                    "", "active", "suspended", "canceled"):
            raise ValueError(
                "Import payload 'tenant.lifecycle_status' must be "
                "a lifecycle status.")
        if "is_active" in _tenant_block and not isinstance(
                _tenant_block["is_active"], bool):
            raise ValueError(
                "Import payload 'tenant.is_active' must be a boolean.")
        if "domains" in _tenant_block and (
                not isinstance(_tenant_block["domains"], list)
                or any(not isinstance(domain, str)
                       for domain in _tenant_block["domains"])):
            raise ValueError(
                "Import payload 'tenant.domains' must be a list of text.")
        if "domains" in _tenant_block and (
                any(not domain or any(
                    _c.isspace() or ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
                    for _c in domain)
                    for domain in _tenant_block["domains"])
                or len(set(_tenant_block["domains"]))
                != len(_tenant_block["domains"])):
            raise ValueError(
                "Import payload 'tenant.domains' must be a list of text.")
        # Next108 A residual: header shape beyond next107 --
        # overlong text (name/slug/schema_name/plan fields past
        # their columns), slug/schema charset beyond whitespace
        # (export writes slugify output), empty name/slug/
        # schema_name, plan_code respelling (export writes the
        # external lowercase code; an unknown lowercase code
        # keeps the clone/future lane), and domain shape beyond
        # whitespace/duplicate (scheme/port/path/underscore/
        # empty or hyphen-edged labels, case-duplicate hosts).
        if "name" in _tenant_block and (
                not _tenant_block["name"].strip()
                or _tenant_block["name"]
                != _tenant_block["name"].strip()
                or len(_tenant_block["name"]) > 200):
            raise ValueError(
                "Import payload 'tenant.name' must be plain text.")
        for _field, _limit in (("slug", 50), ("schema_name", 63)):
            if _field in _tenant_block and (
                    len(_tenant_block[_field]) > _limit
                    or not re.fullmatch(
                        r"[a-z0-9][a-z0-9_-]*",
                        _tenant_block[_field])):
                raise ValueError(
                    f"Import payload 'tenant.{_field}' "
                    "must be plain text.")
        if "plan_code" in _tenant_block and _tenant_block["plan_code"] \
                and (len(_tenant_block["plan_code"]) > 50
                     or not re.fullmatch(
                         r"[a-z0-9][a-z0-9_-]*",
                         _tenant_block["plan_code"])):
            raise ValueError(
                "Import payload 'tenant.plan_code' must be plain text.")
        if "plan_name" in _tenant_block and (
                len(_tenant_block["plan_name"]) > 100
                or _tenant_block["plan_name"]
                != _tenant_block["plan_name"].strip()):
            raise ValueError(
                "Import payload 'tenant.plan_name' must be plain text.")
        if "domains" in _tenant_block and (
                any(len(domain) > 253 or not re.fullmatch(
                    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
                    r"(?:\.[A-Za-z0-9]"
                    r"(?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*", domain)
                    or domain.rsplit(".", 1)[-1].isdigit()
                    for domain in _tenant_block["domains"])
                or len({domain.casefold()
                        for domain in _tenant_block["domains"]})
                != len(_tenant_block["domains"])):
            raise ValueError(
                "Import payload 'tenant.domains' must be a list of text.")
        # Next111 A residual: IP/numeric-TLD domains judged
        # above (next110), but a single-label domain other
        # than the pinned localhost dev domain, and a dotted
        # domain whose TLD is one letter or alphanumeric
        # (example.c, example.a1 -- no such TLD; provisioning
        # writes slug.<suffix>, real TLDs are alpha >=2 or
        # xn-- punycode), still imported pre-wipe. Refuse
        # both; localhost/chez.localhost stay pinned.
        if "domains" in _tenant_block and any(
                ("." not in domain
                 and domain.casefold() != "localhost")
                or ("." in domain and not re.fullmatch(
                    r"[A-Za-z]{2,}|xn--[A-Za-z0-9-]{2,}",
                    domain.rsplit(".", 1)[-1], re.IGNORECASE))
                for domain in _tenant_block["domains"]):
            raise ValueError(
                "Import payload 'tenant.domains' must be a list of text.")
        # Next112 A residual: punycode TLD judged above
        # (next111), but a garbage xn-- label anywhere else
        # (xn--.example.com, xn--a-.example.com) and a
        # hyphen-edged punycode TLD (example.xn--a-) still
        # imported pre-wipe; no export writes an xn-- label
        # that is not real punycode (xn-- plus alnum groups
        # joined by single hyphens). Refuse both; sound
        # punycode labels and the localhost pin stay.
        if "domains" in _tenant_block and any(
                label.casefold().startswith("xn--")
                and not re.fullmatch(
                    r"xn--[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*",
                    label, re.IGNORECASE)
                for domain in _tenant_block["domains"]
                for label in domain.split(".")):
            raise ValueError(
                "Import payload 'tenant.domains' must be a list of text.")
        # Next113 A residual: xn-- label shape judged above
        # (next112), but a shape-valid label that is not real
        # punycode (xn--a, xn--abc, example.xn--a1 --
        # undecodable or non-round-trip) still imported
        # pre-wipe; no export writes an xn-- label that does
        # not IDNA-decode to non-ASCII text and round-trip.
        # Refuse those; sound punycode and the localhost pin
        # stay.
        def _punycode_label_ok(label):
            try:
                decoded = label.casefold().encode(
                    "ascii").decode("idna")
            except (UnicodeError, ValueError):
                return False
            return bool(decoded) and any(
                ord(_c) > 127 for _c in decoded) and \
                decoded.encode("idna").decode("ascii") \
                == label.casefold()

        if "domains" in _tenant_block and any(
                label.casefold().startswith("xn--")
                and not _punycode_label_ok(label)
                for domain in _tenant_block["domains"]
                for label in domain.split(".")):
            raise ValueError(
                "Import payload 'tenant.domains' must be a list of text.")
        # Next109 A residual: slug/schema start-char judged
        # above; a reserved slug/schema (provisioning's
        # RESERVED_SLUGS + the pg_ system namespace -- never a
        # real tenant, public/admin/menu would shadow platform
        # hosts/schemas) and an unbounded domains list
        # (provisioning creates exactly one primary domain)
        # still imported pre-wipe. Refuse both; near-reserved
        # names and 20 domains pass.
        _reserved_tenant_names = {
            "public", "www", "admin", "api", "app", "menu",
            "static", "media", "mail", "information_schema",
            "pg_catalog", "pg_toast",
        }
        for _field in ("slug", "schema_name"):
            if _field in _tenant_block and (
                    _tenant_block[_field]
                    in _reserved_tenant_names
                    or _tenant_block[_field].startswith("pg_")):
                raise ValueError(
                    f"Import payload 'tenant.{_field}' "
                    "must be plain text.")
        if "domains" in _tenant_block and \
                len(_tenant_block["domains"]) > 20:
            raise ValueError(
                "Import payload 'tenant.domains' must be a list of text.")

    profile_payload = payload.get("profile")
    categories_payload = _coerce_payload_list(payload.get("categories"), field_name="categories")
    table_links_payload = _coerce_payload_list(payload.get("table_links"), field_name="table_links")
    if profile_payload is None and categories_payload is None and table_links_payload is None:
        raise ValueError("Payload must include at least one of: profile, categories, table_links.")
    if profile_payload is not None and not isinstance(profile_payload, dict):
        raise ValueError("'profile' must be an object.")
    # Next14 A fresh: strict-validate before any delete/create below.
    _validate_settings_import_payload(categories_payload, table_links_payload,
                                      profile_payload)

    summary = {
        "profile_updated": False,
        "categories": 0,
        "dishes": 0,
        "options": 0,
        "option_groups": 0,
        "table_links": 0,
    }
    with schema_context(getattr(tenant, "schema_name", get_public_schema_name())):
        with transaction.atomic():
            if categories_payload is not None:
                # Run 8 G3a A2-13: the review modal must show the wipe — count the
                # existing menu BEFORE deleting it (inside this transaction, so the
                # dry-run counts are exact and the replace-mode counts are the
                # pre-import state).
                summary["replaces_menu"] = True
                summary["existing_menu"] = {
                    "categories": Category.objects.count(),
                    "dishes": Dish.objects.count(),
                    "options": DishOption.objects.count(),
                    "combos": ComboComponent.objects.count(),
                }
                # The import REPLACES the whole menu. Combo links go first: their component FK
                # is on_delete=PROTECT, so deleting the dishes while any combo exists raised
                # ProtectedError (surfaced as a misleading "duplicate slug" 409). The export
                # carries no combo structure, so imported dishes come back as plain dishes.
                ComboComponent.objects.all().delete()
                DishOption.objects.all().delete()
                Dish.objects.all().delete()
                Category.objects.all().delete()

                category_slugs: set[str] = set()
                dish_slugs: set[str] = set()
                # Category.super_category is NOT NULL (the old import omitted it, so every
                # categories import died on an IntegrityError reported as "duplicate slug").
                # Super categories are kept; a category goes under the one its payload names
                # (by slug) when this tenant has it, else under the shared default.
                super_categories = {sc.slug: sc for sc in SuperCategory.objects.all()}
                default_super_category = None
                for index, raw_category in enumerate(categories_payload, start=1):
                    if not isinstance(raw_category, dict):
                        raise ValueError(f"categories[{index - 1}] must be an object.")
                    super_category = super_categories.get(str(raw_category.get("super_category") or "").strip())
                    if super_category is None:
                        if default_super_category is None:
                            default_super_category = get_or_create_default_super_category()
                        super_category = default_super_category
                    category_name = str(raw_category.get("name", "")).strip() or f"Category {index}"
                    category_slug = _next_unique_slug(
                        raw_category.get("slug") or category_name,
                        fallback="category",
                        max_length=160,
                        used=category_slugs,
                    )
                    category = Category.objects.create(
                        super_category=super_category,
                        name=category_name[:150],
                        name_i18n=_coerce_i18n_dict(
                            raw_category.get("name_i18n"),
                            field_name=f"categories[{index - 1}].name_i18n",
                            max_length=150,
                        ),
                        slug=category_slug,
                        description=str(raw_category.get("description", "") or "")[:1000],
                        description_i18n=_coerce_i18n_dict(
                            raw_category.get("description_i18n"),
                            field_name=f"categories[{index - 1}].description_i18n",
                            max_length=1000, multiline=True,
                        ),
                        image_url=str(raw_category.get("image_url", "") or "")[:2000],
                        position=max(0, int(raw_category.get("position", index - 1) or 0)),
                        is_published=bool(raw_category.get("is_published", True)),
                    )
                    summary["categories"] += 1

                    dishes_payload = raw_category.get("dishes") or []
                    if not isinstance(dishes_payload, list):
                        raise ValueError(f"categories[{index - 1}].dishes must be a list.")
                    for dish_index, raw_dish in enumerate(dishes_payload, start=1):
                        if not isinstance(raw_dish, dict):
                            raise ValueError(f"categories[{index - 1}].dishes[{dish_index - 1}] must be an object.")
                        dish_name = str(raw_dish.get("name", "")).strip() or f"Dish {index}-{dish_index}"
                        dish_slug = _next_unique_slug(
                            raw_dish.get("slug") or dish_name,
                            fallback="dish",
                            max_length=210,
                            used=dish_slugs,
                        )
                        dish = Dish.objects.create(
                            **_settings_shop_dish_values(
                                raw_dish,
                                f"categories[{index - 1}].dishes[{dish_index - 1}]"),
                            category=category,
                            name=dish_name[:200],
                            name_i18n=_coerce_i18n_dict(
                                raw_dish.get("name_i18n"),
                                field_name=f"categories[{index - 1}].dishes[{dish_index - 1}].name_i18n",
                                max_length=200,
                            ),
                            slug=dish_slug,
                            description=str(raw_dish.get("description", "") or "")[:1500],
                            description_i18n=_coerce_i18n_dict(
                                raw_dish.get("description_i18n"),
                                field_name=f"categories[{index - 1}].dishes[{dish_index - 1}].description_i18n",
                                max_length=1500, multiline=True,
                            ),
                            price=raw_dish.get("price", "0"),
                            currency=(str(raw_dish.get("currency", "USD") or "USD").strip().upper() or "USD")[:8],
                            image_url=str(raw_dish.get("image_url", "") or "")[:2000],
                            position=max(0, int(raw_dish.get("position", dish_index - 1) or 0)),
                            is_published=bool(raw_dish.get("is_published", True)),
                        )
                        summary["dishes"] += 1

                        # Heavy33 C: recreate option groups so variants
                        # keep their size/colour structure (was flattened).
                        created_groups = [
                            OptionGroup.objects.create(dish=dish, **group_values)
                            for group_values in _settings_shop_groups(
                                raw_dish,
                                f"categories[{index - 1}].dishes[{dish_index - 1}]")
                        ]
                        summary["option_groups"] += len(created_groups)

                        options_payload = raw_dish.get("options") or []
                        if not isinstance(options_payload, list):
                            raise ValueError(
                                f"categories[{index - 1}].dishes[{dish_index - 1}].options must be a list."
                            )
                        for option_index, raw_option in enumerate(options_payload, start=1):
                            if not isinstance(raw_option, dict):
                                raise ValueError(
                                    "categories[{0}].dishes[{1}].options[{2}] must be an object.".format(
                                        index - 1,
                                        dish_index - 1,
                                        option_index - 1,
                                    )
                                )
                            option_name = str(raw_option.get("name", "")).strip() or f"Option {option_index}"
                            _opt_values, _group_index = \
                                _settings_shop_option_values(
                                    raw_option,
                                    "categories[{0}].dishes[{1}].options[{2}]".format(
                                        index - 1, dish_index - 1,
                                        option_index - 1),
                                    len(created_groups))
                            DishOption.objects.create(
                                **_opt_values,
                                group=(created_groups[_group_index]
                                       if _group_index is not None else None),
                                dish=dish,
                                name=option_name[:150],
                                name_i18n=_coerce_i18n_dict(
                                    raw_option.get("name_i18n"),
                                    field_name="categories[{0}].dishes[{1}].options[{2}].name_i18n".format(
                                        index - 1,
                                        dish_index - 1,
                                        option_index - 1,
                                    ),
                                    max_length=150,
                                ),
                                price_delta=raw_option.get("price_delta", "0"),
                                is_required=bool(raw_option.get("is_required", False)),
                                max_select=max(1, int(raw_option.get("max_select", 1) or 1)),
                            )
                            summary["options"] += 1

            if table_links_payload is not None:
                # Run 8 G3a A2-13: same wipe disclosure for table links.
                summary["replaces_tables"] = True
                summary["existing_table_links"] = TableLink.objects.count()
                TableLink.objects.all().delete()
                table_slugs: set[str] = set()
                for index, raw_table in enumerate(table_links_payload, start=1):
                    if not isinstance(raw_table, dict):
                        raise ValueError(f"table_links[{index - 1}] must be an object.")
                    label = str(raw_table.get("label", "")).strip() or f"Table {index}"
                    slug_value = _next_unique_slug(
                        raw_table.get("slug") or label,
                        fallback="table",
                        max_length=55,
                        used=table_slugs,
                    )
                    TableLink.objects.create(
                        label=label[:40],
                        slug=slug_value,
                        position=max(0, int(raw_table.get("position", index - 1) or 0)),
                        is_active=bool(raw_table.get("is_active", True)),
                    )
                    summary["table_links"] += 1

            if profile_payload is not None:
                profile, _ = Profile.objects.get_or_create(tenant_id=tenant.id)
                serializer = ProfileSerializer(instance=profile, data=profile_payload, partial=True)
                serializer.is_valid(raise_exception=True)
                serializer.save()
                summary["profile_updated"] = True

            if not commit:
                transaction.set_rollback(True)

    return summary


def _owner_reservation_counts(tenant_id, *, reminder_filter="", search="", from_date=None, to_date=None, booked_for_date=None):
    counts = {
        "total": 0,
        Lead.Status.NEW: 0,
        Lead.Status.CONTACTED: 0,
        Lead.Status.WON: 0,
        Lead.Status.LOST: 0,
        Lead.Status.NO_SHOW: 0,
        "overdue_new": 0,
    }
    counts["total"] = _owner_reservations_base_queryset(
        tenant_id,
        reminder_filter=reminder_filter,
        search=search,
        from_date=from_date,
        to_date=to_date,
        booked_for_date=booked_for_date,
    ).count()
    for status_code in (Lead.Status.NEW, Lead.Status.CONTACTED, Lead.Status.WON, Lead.Status.LOST, Lead.Status.NO_SHOW):
        counts[status_code] = _owner_reservations_base_queryset(
            tenant_id,
            status_filter=status_code,
            reminder_filter=reminder_filter,
            search=search,
            from_date=from_date,
            to_date=to_date,
            booked_for_date=booked_for_date,
        ).count()
    counts["overdue_new"] = (
        _owner_reservations_base_queryset(
            tenant_id,
            status_filter=Lead.Status.NEW,
            reminder_filter=reminder_filter,
            search=search,
            from_date=from_date,
            to_date=to_date,
            booked_for_date=booked_for_date,
        )
        .filter(created_at__lte=reservation_overdue_cutoff())
        .count()
    )
    return counts


def _log_reservation_timeline_event(
    *,
    lead,
    tenant,
    actor,
    action,
    note="",
    previous_status="",
    new_status="",
):
    actor_id = getattr(actor, "pk", None) if getattr(actor, "is_authenticated", False) else None
    ReservationTimelineEvent.objects.create(
        lead_id=getattr(lead, "id", None),
        tenant_id=getattr(tenant, "id", None),
        actor_id=actor_id,
        action=action,
        note=note,
        previous_status=previous_status or "",
        new_status=new_status or "",
    )


# Kept as the tested digit-strip utility (backend/tests/test_sales_view_helpers.py
# pins it: "+33 6-00 00 00 01" -> "33600000001", "0600000001" unchanged).
# The reminder builder below no longer uses it (B-15: normalize_e164 instead —
# a raw-digits "06…" link is dead on wa.me), but deleting it broke the full BE
# gate at collection (ImportError), which the targeted S1-I run never saw.
def _reservation_phone_digits(phone_value: str) -> str:
    # Heavy36-D: canonical decimal digits only (superscript dropped).
    from accounts.phone import ascii_phone_digits

    return ascii_phone_digits(phone_value or "")


def _build_whatsapp_reservation_reminder(*, lead, tenant):
    # B-15: normalize via accounts.phone.normalize_e164 (same rule as the wallet
    # transfers) instead of stripping to raw digits — a national "06…" lead used
    # to produce a dead wa.me/0612345678 link. Tenant default dial code is 212
    # (MAD); no per-tenant dial-code setting exists. Bare digits with no leading
    # 0 / + / 00 are refused (None) rather than guessed at.
    e164 = normalize_e164(getattr(lead, "phone", "") or "", "212")
    if not e164:
        return None
    phone_digits = e164[1:]  # wa.me takes digits without the leading "+"
    guest_name = (str(getattr(lead, "name", "") or "").strip() or "there")
    restaurant_name = (str(getattr(tenant, "name", "") or "").strip() or "our restaurant")
    message = (
        f"Hi {guest_name},\n"
        f"This is {restaurant_name}.\n"
        "We are following up on your table reservation request.\n"
        "Please reply with your preferred date and time so we can confirm your booking."
    )
    whatsapp_link = f"https://wa.me/{phone_digits}?text={quote_plus(message)}"
    return {
        "phone": phone_digits,
        "message": message,
        "whatsapp_link": whatsapp_link,
    }


class LeadViewSet(mixins.CreateModelMixin, mixins.ListModelMixin, mixins.DestroyModelMixin, viewsets.GenericViewSet):
    queryset = Lead.objects.filter(archived_at__isnull=True).order_by("-created_at")
    serializer_class = LeadSerializer
    # Throttle only the public lead-creation action — not the admin list/destroy.
    throttle_classes = [PublicLeadThrottle, UserLeadsThrottle]

    def get_permissions(self):
        if self.action == "create":
            return [AllowAny()]
        return [IsPlatformAdmin()]

    def get_queryset(self):
        # Next96 B (next95 residual): garbage ?status= was
        # stripped/lowered and filtered silently to an empty
        # admin list; ?source= was stripped into a match never
        # typed exact. Exact enum status / plain bounded
        # source text only (source is free-form stored text,
        # no choices), refused before any query. List-action
        # only: get_queryset is shared with create/destroy.
        # Absent/empty keeps the unfiltered list (FE sends
        # exact LEAD_STATUS_OPTIONS values or omits).
        _params = self.request.query_params
        _status = _params.get("status")
        _source = _params.get("source")
        if getattr(self, "action", None) == "list":
            if _status and _status not in (
                    "new", "contacted", "won", "lost", "no_show",
                    "paid", "provisioning", "live"):
                raise DRFValidationError(
                    {"detail": "Invalid status filter."})
            if _source and (
                    _source != _source.strip()
                    or len(_source) > 100
                    or any(ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
                           for _c in _source)):
                raise DRFValidationError(
                    {"detail": "Invalid source filter."})
            # Next97 B (next96 residual): ?tenant= was
            # strip/lower-coerced, so a respelled slug
            # silently matched or emptied the list (FE does
            # not send it). Exact slug text only.
            _tenant = _params.get("tenant")
            if _tenant and (
                    len(_tenant) > 50
                    or not re.fullmatch(
                        r"[a-z0-9]+(?:-[a-z0-9]+)*", _tenant)):
                raise DRFValidationError(
                    {"detail": "Invalid tenant filter."})
        queryset = _with_reservation_reminder_metrics(
            Lead.objects.filter(archived_at__isnull=True)
            .select_related("plan", "tenant")
            .order_by("-created_at")
        )
        if _source:
            queryset = queryset.filter(source=_source)
        else:
            # The provisioning/operations list must show genuine sales leads only.
            # Reservation/table bookings also create Lead rows but must never appear in
            # the "Awaiting provisioning" grid with a Provision button.
            from .sla import RESERVATION_SOURCES
            queryset = queryset.exclude(source__in=RESERVATION_SOURCES)
        tenant_slug = (self.request.query_params.get("tenant") or "").strip().lower()
        if tenant_slug:
            queryset = queryset.filter(tenant__slug=tenant_slug)
        if _status:
            queryset = queryset.filter(status=_status)
        return queryset

    def create(self, request, *args, **kwargs):
        # Next39 A fresh: a non-string table_slug str()-coerced to
        # "['table-1']" and silently lost/unknown-tabled the booking.
        if isinstance(request.data, dict):
            _ts = request.data.get("table_slug")
            if _ts is not None and not isinstance(_ts, str):
                return Response(
                    {"detail": "table_slug must be text.",
                     "code": "bad_table_slug"},
                    status=status.HTTP_400_BAD_REQUEST)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        tenant = getattr(request, "tenant", None)
        tenant_for_lead = None
        if tenant is not None and getattr(tenant, "schema_name", None) != get_public_schema_name():
            tenant_for_lead = tenant

        # ── Capacity guard + persist (serialized per-tenant) ──────────────────
        # When capacity management is enabled (max_covers_per_slot > 0) and the
        # incoming reservation has a booked_for time + party_size, verify there is
        # room in that slot BEFORE persisting — under a per-tenant row lock so two
        # simultaneous bookings can't both pass the check and oversell (TOCTOU).
        # Menu-only product has no reservations surface (owner route/API are
        # blocked): refuse the booking instead of storing it, emailing the
        # customer a confirmation, and pushing the owner to a blocked page.
        # Three products (19 Dec): P1 reservations go to owner WhatsApp
        # (capability reservations=False, refused here with that code);
        # P2/P3 keep the in-dashboard reservation flow.

        incoming_booked_for = serializer.validated_data.get("booked_for")
        incoming_party_size = int(serializer.validated_data.get("party_size") or 0)
        incoming_source = serializer.validated_data.get("source", "")
        _is_reservation = (
            tenant_for_lead is not None
            and incoming_source in RESERVATION_SOURCES
            and incoming_booked_for is not None
            and incoming_party_size > 0
        )

        # Reservations are a restaurant-only capability; shops (retail/grocery)
        # don't take table bookings. Defaults to allowed for restaurants (non-breaking).
        if _is_reservation:
            from tenancy.capabilities import tenant_capability_enabled
            if not tenant_capability_enabled(tenant_for_lead, "reservations"):
                from tenancy.menu_only import tenant_product_code
                _p1 = tenant_product_code(tenant_for_lead) == "menu_whatsapp"
                return Response(
                    {"detail": ("Reservations for this business are taken on "
                                "WhatsApp." if _p1 else
                                "Reservations are not available for this business."),
                     "code": "reservation_whatsapp_only" if _p1 else "reservations_unavailable"},
                    status=status.HTTP_403_FORBIDDEN,
                )

        # R10-06: a table_slug from the QR context (ReservationPage sends
        # cart.tableSlug) is resolved to a real, active table and stored as
        # the reservation's table (slug + label snapshot). Unknown/inactive
        # slug -> 400: the booking must not silently lose the table the guest
        # thought they booked. No table context -> no table stored (existing
        # behaviour preserved). Only reservation sources carry a table.
        _table_slug = str(request.data.get("table_slug") or "").strip().lower()
        _table = None
        if _is_reservation and _table_slug:
            with schema_context(tenant_for_lead.schema_name):
                _table = TableLink.objects.filter(slug=_table_slug, is_active=True).first()
            if _table is None:
                return Response(
                    {"detail": "Unknown table.", "code": "unknown_table"},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        from django.db import transaction as _txn
        with _txn.atomic():
            if _is_reservation:
                # Serialize concurrent bookings for this tenant on the public Tenant row,
                # so the capacity check + insert below are effectively atomic.
                # Lock failure must not silently drop serialisation: two
                # concurrent bookings could both pass capacity (19 Dec).
                from tenancy.models import Tenant as _T
                list(_T.objects.select_for_update().filter(pk=tenant_for_lead.id))
                _oversell = self._slot_would_oversell(
                    tenant_for_lead, incoming_booked_for, incoming_party_size
                )
                if _oversell is not None:
                    _st = (status.HTTP_503_SERVICE_UNAVAILABLE
                           if _oversell.get("detail") == "capacity_check_failed"
                           else status.HTTP_409_CONFLICT)
                    return Response(_oversell, status=_st)
            lead = serializer.save(status=Lead.Status.NEW, tenant=tenant_for_lead)
            if _table is not None:
                lead.table_slug = _table.slug
                lead.table_label = _table.label
                lead.save(update_fields=["table_slug", "table_label", "updated_at"])
        headers = self.get_success_headers(serializer.data)

        if tenant_for_lead is not None and lead.source in RESERVATION_SOURCES:
            # Issue an unguessable cancel token + email the customer a self-service
            # manage/cancel link (bookings are anonymous, so the token IS their key).
            try:
                lead.issue_cancel_token(save=True)
            except Exception:  # noqa: BLE001
                pass
            if lead.email and lead.cancel_token:
                try:
                    from sales.messaging import (
                        build_reservation_manage_url, send_reservation_confirmation_email,
                    )
                    send_reservation_confirmation_email(
                        tenant_for_lead, lead,
                        build_reservation_manage_url(tenant_for_lead, lead.cancel_token),
                    )
                except Exception:  # noqa: BLE001
                    pass

            # Auto-confirm: if the tenant has auto_confirm_reservations enabled,
            # immediately set status to "won" when the reservation is far enough in advance.
            try:
                from django_tenants.utils import schema_context as _schema_ctx
                with _schema_ctx(tenant_for_lead.schema_name):
                    from tenancy.models import Profile as _Profile
                    _profile = _Profile.objects.filter(tenant=tenant_for_lead).first()
                if _profile and getattr(_profile, "auto_confirm_reservations", False):
                    _min_hours = int(getattr(_profile, "auto_confirm_min_hours", 24) or 0)
                    _qualify = True
                    if _min_hours > 0 and lead.booked_for:
                        _cutoff = timezone.now() + timedelta(hours=_min_hours)
                        if lead.booked_for < _cutoff:
                            _qualify = False
                    elif _min_hours > 0 and not lead.booked_for:
                        # No booked_for set → don't auto-confirm (can't verify timing)
                        _qualify = False
                    if _qualify:
                        lead.status = Lead.Status.WON
                        lead.save(update_fields=["status", "updated_at"])
            except Exception:  # noqa: BLE001
                pass

            # Notify tenant owner of new reservation request — email + web push, so a
            # booking isn't missed if email lands in spam.
            try:
                from menu.views import _send_owner_new_reservation_email
                _send_owner_new_reservation_email(tenant_for_lead, lead)
            except Exception:  # noqa: BLE001
                pass
            try:
                from accounts.tasks import enqueue, web_push_tenant
                _when = ""
                if lead.booked_for:
                    try:
                        _when = lead.booked_for.strftime(" %d %b %H:%M")
                    except Exception:  # noqa: BLE001
                        _when = ""
                enqueue(
                    web_push_tenant, tenant_for_lead.schema_name,
                    "New reservation",
                    f"{lead.name or 'A guest'} · party of {lead.party_size or 1}{_when}",
                    "/owner/reservations",
                )
            except Exception:  # noqa: BLE001
                pass

        return Response(self.get_serializer(lead).data, status=status.HTTP_201_CREATED, headers=headers)

    def destroy(self, request, *args, **kwargs):
        lead = self.get_object()
        if lead.archived_at is None:
            lead.archived_at = timezone.now()
            lead.save(update_fields=["archived_at", "updated_at"])
            log_admin_action(
                action=AdminAuditLog.Actions.LEAD_ARCHIVED,
                request=request,
                lead=lead,
                target_repr=f"lead:{lead.id}",
                metadata={"lead_status": lead.status},
            )
        return Response(status=status.HTTP_204_NO_CONTENT)

    def _slot_would_oversell(self, tenant_for_lead, booked_for, party_size):
        """Return a 409 payload dict if this booking would exceed the slot's capacity,
        else None. FAIL CLOSED on error (capacity_check_failed -> 503). The slot
        boundary is floored in the RESTAURANT's local timezone to match SlotAvailabilityView.
        """
        try:
            from django.db.models import Sum as _Sum
            from django_tenants.utils import schema_context as _schema_ctx

            with _schema_ctx(tenant_for_lead.schema_name):
                from tenancy.models import Profile as _Profile
                _profile = _Profile.objects.filter(tenant=tenant_for_lead).first()
                _max_covers = int(getattr(_profile, "max_covers_per_slot", 0) or 0)
                _slot_minutes = int(getattr(_profile, "slot_duration_minutes", 60) or 60) or 60
            if _max_covers <= 0:
                return None

            # Same tenant-timezone resolver SlotAvailabilityView uses to build the grid —
            # shared so the displayed slots and this capacity flooring can't drift.
            from tenancy.openstate import tenant_timezone
            _local = tenant_timezone(_profile)

            _bf = booked_for.astimezone(_local)
            _mins = _bf.hour * 60 + _bf.minute
            _start = (_mins // _slot_minutes) * _slot_minutes
            _slot_start = _bf.replace(hour=_start // 60, minute=_start % 60, second=0, microsecond=0)
            _slot_end = _slot_start + timedelta(minutes=_slot_minutes)

            _active = {Lead.Status.NEW, Lead.Status.CONTACTED, Lead.Status.WON}
            _used = (
                Lead.objects.filter(
                    tenant_id=tenant_for_lead.id,
                    booked_for__gte=_slot_start,
                    booked_for__lt=_slot_end,
                    status__in=_active,
                ).aggregate(total=_Sum("party_size"))["total"]
            ) or 0
            if _used + party_size > _max_covers:
                return {
                    "detail": "fully_booked",
                    "booked_for": _slot_start.isoformat(),
                    "used": _used,
                    "max": _max_covers,
                }
            return None
        except Exception:  # noqa: BLE001
            # Fail closed: overselling a capped slot breaks trust at the door.
            return {"detail": "capacity_check_failed"}


class ProvisionLeadViewSet(mixins.UpdateModelMixin, viewsets.GenericViewSet):
    queryset = Lead.objects.all()
    serializer_class = LeadSerializer
    permission_classes = [IsPlatformAdmin]

    def update(self, request, *args, **kwargs):
        # Next39 A carried: a non-object body crashed data.get (500)
        # here, and non-string domain_suffix/requested_slug passed
        # straight into provisioning. Refuse before any work.
        if not isinstance(request.data, dict):
            return Response({"detail": "Request body must be an object."},
                            status=status.HTTP_400_BAD_REQUEST)
        for _key in ("domain_suffix", "requested_slug"):
            _val = request.data.get(_key)
            if _val is not None and not isinstance(_val, str):
                return Response(
                    {"detail": f"{_key} must be text.",
                     "code": f"bad_{_key}"},
                    status=status.HTTP_400_BAD_REQUEST)
        lead = None
        try:
            lead = self.get_object()
            domain_suffix = request.data.get("domain_suffix", "localhost")
            requested_slug = request.data.get("requested_slug")
            result = provision_lead(lead, domain_suffix=domain_suffix, requested_slug=requested_slug)
            log_admin_action(
                action=AdminAuditLog.Actions.LEAD_PROVISIONED,
                request=request,
                tenant=result.tenant,
                lead=lead,
                target_repr=f"tenant:{result.tenant.slug}",
                metadata={
                    "status": "success",
                    "tenant_url": result.tenant_url,
                    "workspace_url": result.workspace_url,
                },
            )
            onboarding_url = build_onboarding_url(result.tenant)
            public_menu_url = build_public_menu_url(result.tenant)
            return Response(
                {
                    "detail": "Provisioned",
                    "tenant": result.tenant.slug,
                    "tenant_url": result.tenant_url,
                    "workspace_url": result.workspace_url,
                    "onboarding_url": onboarding_url,
                    "signin_url": result.signin_url,
                    "public_menu_url": public_menu_url,
                    "owner_next_steps": build_owner_checklist(
                        result.workspace_url,
                        result.signin_url,
                        result.activation_url,
                        onboarding_url,
                        public_menu_url,
                    ),
                    "django_admin_url": result.admin_url,
                    "admin_url": result.admin_url,
                    "activation_url": result.activation_url,
                    "activation_token": result.activation_token.token,
                    "job_id": result.job.id,
                    "whatsapp_link": result.whatsapp_link,
                    "whatsapp_message_template": result.whatsapp_message_template,
                }
            )
        except ValueError as exc:
            log_admin_action(
                action=AdminAuditLog.Actions.LEAD_PROVISIONED,
                request=request,
                lead=lead,
                target_repr=f"lead:{lead.id}",
                metadata={"status": "failed", "reason": str(exc)},
            )
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:
            logger.exception("Unexpected lead provisioning failure", extra={"lead_id": getattr(lead, "id", None)})
            log_admin_action(
                action=AdminAuditLog.Actions.LEAD_PROVISIONED,
                request=request,
                lead=lead,
                target_repr=f"lead:{getattr(lead, 'id', 'unknown')}",
                metadata={"status": "failed", "reason": str(exc), "error_type": exc.__class__.__name__},
            )
            return Response(
                {"detail": "Provisioning failed unexpectedly.", "error": str(exc)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


class ProvisioningJobViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    queryset = ProvisioningJob.objects.order_by("-created_at")
    serializer_class = ProvisioningJobSerializer
    permission_classes = [IsPlatformAdmin]

    def list(self, request, *args, **kwargs):
        # Next98 B: provisioning limit fallback verified
        # pinned deliberate (test_non_numeric_limit_uses_
        # default) in integrate chunk4 -- kept, unlike the
        # audit/tenant/reservation paging belts below.
        limit = _parse_positive_int(
            request.query_params.get("limit"),
            default=100,
            min_value=1,
            max_value=500,
        )
        # A2-47: the list is capped at `limit` and the console metric showed the
        # capped length as the total. Keep the bare-array shape, but expose the
        # true total in a header so the console can say "showing 100 of N".
        total = self.get_queryset().count()
        queryset = self.get_queryset()[:limit]
        data = self.get_serializer(queryset, many=True).data
        response = Response(data)
        response["X-Total-Count"] = str(total)
        return response


class AdminAuditLogViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    queryset = AdminAuditLog.objects.select_related("actor", "tenant", "lead").order_by("-created_at")
    serializer_class = AdminAuditLogSerializer
    permission_classes = [IsPlatformAdmin]

    def list(self, request, *args, **kwargs):
        # Next97 B fresh: ?action=/?tenant= were strip/lower
        # coerced and ?q= truncated at 120 (FE trims its
        # inputs and sends exact values). Exact plain text
        # only, refused before any query.
        action_filter = request.query_params.get("action") or ""
        if action_filter and (
                len(action_filter) > 64
                or not re.fullmatch(r"[a-z0-9_]+", action_filter)):
            return Response({"detail": "Invalid action filter."}, status=status.HTTP_400_BAD_REQUEST)
        tenant_slug = request.query_params.get("tenant") or ""
        if tenant_slug and (
                len(tenant_slug) > 50
                or not re.fullmatch(
                    r"[a-z0-9]+(?:-[a-z0-9]+)*", tenant_slug)):
            return Response({"detail": "Invalid tenant filter."}, status=status.HTTP_400_BAD_REQUEST)
        search = request.query_params.get("q") or ""
        if search and (
                search != search.strip()
                or len(search) > 120
                or any(ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
                       for _c in search)):
            return Response({"detail": "Invalid search filter."}, status=status.HTTP_400_BAD_REQUEST)
        _belt = _pagination_belt(request, "page", "page_size")
        if _belt is not None:
            return _belt
        queryset = self.get_queryset()
        if action_filter:
            queryset = queryset.filter(action=action_filter)
        if tenant_slug:
            queryset = queryset.filter(tenant__slug=tenant_slug)
        if search:
            term = search
            queryset = queryset.filter(
                Q(action__icontains=term)
                | Q(target_repr__icontains=term)
                | Q(actor__username__icontains=term)
                | Q(tenant__slug__icontains=term)
                | Q(lead__name__icontains=term)
            )

        page_size = _parse_positive_int(
            request.query_params.get("page_size"),
            default=DEFAULT_ADMIN_AUDIT_PAGE_SIZE,
            min_value=1,
            max_value=MAX_ADMIN_AUDIT_PAGE_SIZE,
        )
        page = _parse_positive_int(
            request.query_params.get("page"),
            default=1,
            min_value=1,
        )

        total = queryset.count()
        total_pages = max(1, ceil(total / page_size)) if total else 1
        if page > total_pages:
            page = total_pages

        offset = (page - 1) * page_size
        rows = queryset[offset : offset + page_size]
        data = self.get_serializer(rows, many=True).data
        return Response(
            {
                "results": data,
                "pagination": {
                    "page": page,
                    "page_size": page_size,
                    "total": total,
                    "total_pages": total_pages,
                    "has_next": page < total_pages,
                    "has_prev": page > 1,
                },
            }
        )


class AdminTenantListView(APIView):
    permission_classes = [IsPlatformAdmin]

    def get(self, request):
        # Next98 B fresh: ?status= strip/lower, ?q= strip/
        # truncate (FE sends exact values, trimmed search).
        status_filter = request.query_params.get("status") or ""
        if status_filter and status_filter not in {
            Tenant.LifecycleStatus.ACTIVE,
            Tenant.LifecycleStatus.SUSPENDED,
            Tenant.LifecycleStatus.CANCELED,
        }:
            return Response({"detail": "Invalid status filter."}, status=status.HTTP_400_BAD_REQUEST)
        _belt = _search_belt(request) or _pagination_belt(
            request, "page", "page_size")
        if _belt is not None:
            return _belt
        search = request.query_params.get("q") or ""
        page = _parse_positive_int(
            request.query_params.get("page"),
            default=1,
            min_value=1,
        )
        page_size = _parse_positive_int(
            request.query_params.get("page_size"),
            default=DEFAULT_ADMIN_TENANT_PAGE_SIZE,
            min_value=1,
            max_value=MAX_ADMIN_TENANT_PAGE_SIZE,
        )

        with schema_context(get_public_schema_name()):
            from .models import Subscription
            primary_domain_rows = Domain.objects.filter(tenant_id=OuterRef("pk"), is_primary=True).order_by("id")
            fallback_domain_rows = Domain.objects.filter(tenant_id=OuterRef("pk")).order_by("id")
            # Latest live subscription (trialing included): a trialing
            # tenant showed no end date, and -start_date could pick a
            # stale row over the subscription billing actually uses
            # (latest by -created_at/-id, sales.billing).
            active_sub_end_date = Subscription.objects.filter(
                tenant_id=OuterRef("pk"), status__in=("active", "trialing")
            ).order_by("-created_at", "-id").values("end_date")[:1]
            queryset = (
                Tenant.objects.select_related("plan", "owner")
                .annotate(
                    primary_domain_value=Coalesce(
                        Subquery(primary_domain_rows.values("domain")[:1]),
                        Subquery(fallback_domain_rows.values("domain")[:1]),
                        Value(""),
                    ),
                    owner_username_value=Coalesce(F("owner__username"), Value("")),
                    plan_code_value=Coalesce(F("plan__code"), Value("")),
                    plan_name_value=Coalesce(F("plan__name"), Value("")),
                    subscription_end_date=Subquery(active_sub_end_date),
                )
                .order_by("slug")
            )
            queryset = queryset.exclude(schema_name=get_public_schema_name())
            if status_filter:
                queryset = queryset.filter(lifecycle_status=status_filter)
            if search:
                term = search
                queryset = queryset.filter(
                    Q(name__icontains=term)
                    | Q(slug__icontains=term)
                    | Q(schema_name__icontains=term)
                    | Q(owner__username__icontains=term)
                    | Q(domains__domain__icontains=term)
                ).distinct()

            total = queryset.count()
            total_pages = max(1, ceil(total / page_size)) if total else 1
            if page > total_pages:
                page = total_pages
            offset = (page - 1) * page_size
            rows = list(
                queryset[offset : offset + page_size].values(
                    "id",
                    "name",
                    "slug",
                    "schema_name",
                    "is_active",
                    "lifecycle_status",
                    "suspended_at",
                    "canceled_at",
                    "canceled_reason",
                    "payment_overdue_since",
                    "owner_username_value",
                    "plan_code_value",
                    "plan_name_value",
                    "primary_domain_value",
                    "float_balance",
                    "subscription_end_date",
                )
            )
            data = [
                {
                    "id": row["id"],
                    "name": row["name"],
                    "slug": row["slug"],
                    "schema_name": row["schema_name"],
                    "is_active": row["is_active"],
                    "lifecycle_status": row["lifecycle_status"],
                    "suspended_at": row["suspended_at"],
                    "canceled_at": row["canceled_at"],
                    "canceled_reason": row["canceled_reason"] or "",
                    "payment_overdue_since": (
                        row["payment_overdue_since"].isoformat()
                        if row.get("payment_overdue_since") else None
                    ),
                    "owner_username": row["owner_username_value"] or "",
                    "plan_code": external_plan_code(row["plan_code_value"] or ""),
                    "plan_name": plan_display_name(row["plan_code_value"] or "", fallback=row["plan_name_value"] or ""),
                    "primary_domain": plain_stored_host(row["primary_domain_value"]),  # next130 A
                    "float_balance": str(row["float_balance"]),
                    # Renewal / period-end date: end_date of the tenant's active subscription.
                    # None means the subscription has no fixed end (rolling / open-ended).
                    "subscription_end_date": (
                        row["subscription_end_date"].isoformat()
                        if row.get("subscription_end_date") else None
                    ),
                }
                for row in rows
            ]

        return Response(
            {
                "results": data,
                "pagination": {
                    "page": page,
                    "page_size": page_size,
                    "total": total,
                    "total_pages": total_pages,
                    "has_next": page < total_pages,
                    "has_prev": page > 1,
                },
            }
        )


class AdminTenantLifecycleView(APIView):
    permission_classes = [IsPlatformAdmin]

    def put(self, request, tenant_id):
        serializer = TenantLifecycleUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        action = serializer.validated_data["action"]
        reason = serializer.validated_data.get("reason", "")

        with schema_context(get_public_schema_name()):
            tenant = get_object_or_404(Tenant.objects.select_related("plan", "owner").prefetch_related("domains"), pk=tenant_id)
            if getattr(tenant, "schema_name", "") == get_public_schema_name():
                return Response({"detail": "Public tenant lifecycle cannot be changed."}, status=status.HTTP_400_BAD_REQUEST)

            update_fields = []
            now = timezone.now()
            if action == "suspend":
                if tenant.lifecycle_status == Tenant.LifecycleStatus.CANCELED:
                    return Response(
                        {"detail": "Canceled tenant cannot be suspended. Reactivate first if needed."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                # Next12 A: materialise arrears up to the hard stop
                # first (cancel parity) -- accrual stops while
                # hard-suspended and reactivation shifts the anchor,
                # so an elapsed period never invoiced before the stop
                # would be lost. Best-effort + logged.
                try:
                    from .billing import sync_tenant_billing

                    sync_tenant_billing(tenant)
                except Exception:
                    logger.exception(
                        "lifecycle suspend: pre-suspend billing sync "
                        "failed tenant_id=%s slug=%s",
                        tenant.id, tenant.slug,
                    )
                tenant.is_active = False
                tenant.lifecycle_status = Tenant.LifecycleStatus.SUSPENDED
                tenant.suspended_at = now
                update_fields = ["is_active", "lifecycle_status", "suspended_at"]
                detail = "Tenant suspended."
                audit_action = AdminAuditLog.Actions.TENANT_DEACTIVATED
            elif action == "reactivate":
                if (tenant.lifecycle_status == Tenant.LifecycleStatus.CANCELED
                        or (tenant.lifecycle_status
                            == Tenant.LifecycleStatus.SUSPENDED
                            and not tenant.is_active)):
                    # Billing stopped accruing while canceled / hard-
                    # suspended (next12 A); shift the anchor so
                    # reactivation never back-bills the gap
                    # (pre-stop arrears stay due). A billing suspension
                    # (is_active=True) accrued throughout: no shift.
                    from .billing import shift_billing_anchor_after_cancel

                    shift_billing_anchor_after_cancel(tenant)
                tenant.is_active = True
                tenant.lifecycle_status = Tenant.LifecycleStatus.ACTIVE
                tenant.suspended_at = None
                tenant.canceled_at = None
                tenant.canceled_reason = ""
                # Next8 A: only clear the grace marker when no arrears
                # are due. Erasing it on every admin override reset
                # the overdue-age clock while the debt stood (sync
                # re-stamped it as today), hiding how long the tenant
                # had actually been in arrears.
                from .models import SubscriptionInvoice as _SubInv

                try:
                    _arrears_due = _SubInv.objects.filter(
                        tenant_id=tenant.id,
                        due_date__lte=timezone.localdate(),
                    ).exclude(
                        status__in=(
                            _SubInv.Status.PAID, _SubInv.Status.VOID)
                    ).exists()
                except Exception:
                    # Unreadable ledger: keep the marker (fail-safe,
                    # never reset the clock on a guess).
                    _arrears_due = getattr(tenant, "payment_overdue_since", None) is not None
                if not _arrears_due:
                    tenant.payment_overdue_since = None
                update_fields = ["is_active", "lifecycle_status", "suspended_at", "canceled_at", "canceled_reason", "payment_overdue_since"]
                detail = "Tenant reactivated."
                audit_action = AdminAuditLog.Actions.TENANT_REACTIVATED
            else:
                if tenant.lifecycle_status != Tenant.LifecycleStatus.CANCELED:
                    # Materialise arrears up to the cancel date first
                    # (21 Dec next3 A): sync skips canceled tenants and
                    # reactivation shifts the anchor, so an elapsed
                    # period never invoiced before cancel was lost
                    # forever. Best-effort + logged: cancel must still
                    # stop the tenant if billing sync is broken.
                    try:
                        from .billing import sync_tenant_billing

                        sync_tenant_billing(tenant)
                    except Exception:
                        logger.exception(
                            "lifecycle cancel: pre-cancel billing sync "
                            "failed tenant_id=%s slug=%s",
                            tenant.id, tenant.slug,
                        )
                tenant.is_active = False
                tenant.lifecycle_status = Tenant.LifecycleStatus.CANCELED
                tenant.canceled_at = now
                tenant.canceled_reason = reason
                tenant.suspended_at = None
                update_fields = ["is_active", "lifecycle_status", "canceled_at", "canceled_reason", "suspended_at"]
                detail = "Tenant canceled."
                audit_action = AdminAuditLog.Actions.TENANT_DEACTIVATED

            # Never (re)build the tenant schema on a lifecycle flip:
            # a freshly fetched Tenant has auto_create_schema=True, so
            # save() would try to create a missing schema (and its
            # concurrent-index migrations) inside this request.
            tenant.auto_create_schema = False
            tenant.save(update_fields=update_fields)
            if action == "reactivate":
                # Next13 A carried (reactivate override window): the
                # flip to ACTIVE never let a tenant with suspended
                # arrears trade -- the guard's next sync re-suspended
                # it, so the override only flickered the marketplace
                # listing and the admin response/audit claimed ACTIVE.
                # Sync now and answer with the truthful state: hard
                # stop lifted, billing suspension stands until the
                # arrears are settled. Best-effort + logged, like the
                # pre-suspend/pre-cancel syncs.
                try:
                    from .billing import sync_tenant_billing

                    sync_tenant_billing(tenant)
                    tenant.refresh_from_db(fields=[
                        "is_active", "lifecycle_status", "suspended_at",
                        "payment_overdue_since"])
                    if (tenant.lifecycle_status
                            == Tenant.LifecycleStatus.SUSPENDED):
                        detail = (
                            "Tenant reactivated; billing suspension "
                            "remains until arrears are settled.")
                except Exception:
                    logger.exception(
                        "lifecycle reactivate: billing sync failed "
                        "tenant_id=%s slug=%s", tenant.id, tenant.slug)
            if action not in ("suspend", "reactivate"):
                # Cancel clears pending tier intents (22 Dec next5 A):
                # a pending upgrade / scheduled downgrade must not
                # survive into a later reactivation.
                try:
                    from .billing import cancel_pending_tier_intents

                    cancel_pending_tier_intents(tenant)
                except Exception:
                    logger.exception(
                        "lifecycle cancel: clearing pending tier intents "
                        "failed tenant_id=%s slug=%s",
                        tenant.id, tenant.slug,
                    )
            # All three actions flip lifecycle_status across the active<->non-active
            # line, which is the public marketplace/directory membership filter
            # (tenant__lifecycle_status="active"). Bust the GLOBAL public-list cache so
            # a just-suspended tenant stops being orderable (and a reactivated one
            # reappears) immediately instead of after the 90s TTL. Best-effort + lazy
            # import (sales is a shared/public app; avoids any import cycle).
            try:
                from accounts.views import _bust_public_list_cache
                _bust_public_list_cache()
            except Exception:
                pass
            log_admin_action(
                action=audit_action,
                request=request,
                actor=request.user,
                tenant=tenant,
                target_repr=f"tenant:{tenant.slug}",
                metadata={
                    "tenant_name": tenant.name,
                    "lifecycle_action": action,
                    "lifecycle_status": tenant.lifecycle_status,
                    "reason": reason,
                },
            )
            payload = AdminTenantSerializer(tenant).data

        return Response({"detail": detail, "tenant": payload}, status=status.HTTP_200_OK)


def _strict_admin_delivery_decimal(raw, maximum):
    """Decimal in [0, maximum] or None when garbage/sub-cent.

    Next61 A fresh: the admin delivery PATCH quantize()d raw input,
    so sub-cent fees/commissions (10.005 -> 10.00, marketplace
    fraction 0.105 -> 0.10/0.11) were silently repriced -- the
    sub-cent family next60 closed at the promo door. Decimal()
    also accepted underscore / non-ASCII digit text. Refuse.
    """
    from decimal import Decimal as _Dec, InvalidOperation

    if isinstance(raw, bool) or isinstance(raw, (list, dict)) \
            or raw is None:
        return None
    # Next69 A fresh: the underscore/non-ASCII check still let
    # exponent text (1e1, 1.05e1) through Decimal(), setting an
    # admin delivery fee / commission at a value never typed in
    # plain form. Plain decimal text only for string values;
    # JSON numbers unchanged.
    # Heavy50 B: the next69 count-dot guard still accepted
    # ".5"/"10." shorthand -- plain decimal text only (house
    # regex), strict superset of the next69 refusals.
    if isinstance(raw, str):
        if not re.fullmatch(r"[+-]?[0-9]+(\.[0-9]+)?", raw.strip()):
            return None
    try:
        parsed = _Dec(str(raw))
        val = parsed.quantize(_Dec("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not val.is_finite() or parsed != val \
            or val < 0 or val > maximum:
        return None
    return val


class AdminTenantDeliveryView(APIView):
    """GET/PATCH /api/admin-tenants/<tenant_id>/delivery/

    Platform admin reads/sets a restaurant's delivery PRICING + platform-network
    enrollment. The delivery platform is separate, so this is admin-only — the
    restaurant owner can no longer edit pricing (the owner profile serializer marks
    these fields read-only). The owner keeps the operational `delivery_enabled`
    on/off toggle from their dashboard.
    """

    permission_classes = [IsPlatformAdmin]

    _DECIMAL_FIELDS = (
        "delivery_fee", "delivery_base_fee", "delivery_per_km",
        "delivery_free_over", "delivery_minimum_order",
    )

    # Fields whose old -> new values go into the audit row. All numeric/boolean
    # (no PII). delivery_zone_description is free text, so only its NAME is
    # recorded (via changed_fields), never its value.
    _AUDITED_VALUE_FIELDS = _DECIMAL_FIELDS + (
        "delivery_radius_km", "delivery_commission_pct",
        "marketplace_commission_pct", "platform_delivery_enabled",
    )

    @staticmethod
    def _audit_value(v):
        # Decimal isn't JSON-serializable — an unserializable value would make
        # log_admin_action swallow the error and silently drop the audit row.
        if v is None or isinstance(v, (bool, int, float)):
            return v
        return str(v)

    @staticmethod
    def _serialize(profile):
        def _s(v):
            return str(v) if v is not None else None
        return {
            "delivery_enabled": bool(profile.delivery_enabled),
            "platform_delivery_enabled": bool(profile.platform_delivery_enabled),
            "delivery_fee": _s(profile.delivery_fee),
            "delivery_base_fee": _s(profile.delivery_base_fee),
            "delivery_per_km": _s(profile.delivery_per_km),
            "delivery_free_over": _s(profile.delivery_free_over),
            "delivery_minimum_order": _s(profile.delivery_minimum_order),
            "delivery_radius_km": profile.delivery_radius_km,
            "delivery_zone_description": profile.delivery_zone_description or "",
            "delivery_commission_pct": _s(getattr(profile, "delivery_commission_pct", 0)),
            # A5: the platform's marketplace take rate (fraction, 0.10 = 10%). Like
            # delivery_commission_pct this is a PLATFORM revenue knob — admin-only,
            # never exposed on the owner ProfileSerializer.
            "marketplace_commission_pct": _s(getattr(profile, "marketplace_commission_pct", None)),
        }

    def _resolve_tenant(self, tenant_id):
        with schema_context(get_public_schema_name()):
            return get_object_or_404(Tenant.objects.all(), pk=tenant_id)

    def get(self, request, tenant_id):
        tenant = self._resolve_tenant(tenant_id)
        from tenancy.models import Profile
        with schema_context(tenant.schema_name):
            profile = Profile.objects.filter(tenant=tenant).first()
            if profile is None:
                return Response({"detail": "Profile not found."}, status=status.HTTP_404_NOT_FOUND)
            data = self._serialize(profile)
        return Response({
            "tenant": {"id": tenant.id, "slug": tenant.slug, "name": tenant.name},
            "delivery": data,
        })

    def patch(self, request, tenant_id):
        from decimal import Decimal as _Dec
        from tenancy.models import Profile

        # Next39 A carried: a non-object body crashed `f in body` /
        # body[f] below (500) instead of a clean 400.
        if request.data is not None and not isinstance(request.data, dict):
            return Response({"detail": "Request body must be an object."},
                            status=status.HTTP_400_BAD_REQUEST)
        tenant = self._resolve_tenant(tenant_id)
        body = request.data or {}
        with schema_context(tenant.schema_name):
            profile = Profile.objects.filter(tenant=tenant).first()
            if profile is None:
                return Response({"detail": "Profile not found."}, status=status.HTTP_404_NOT_FOUND)

            # Snapshot before mutating so the audit row can record old -> new.
            before = {f: getattr(profile, f, None) for f in self._AUDITED_VALUE_FIELDS}

            # Gap 15 Dec: bound to each column's max_digits — a huge
            # fee previously overflowed at save (500), and a bool
            # parsed as Decimal("True")-error only by luck of str().
            _DECIMAL_MAX = {
                "delivery_fee": _Dec("999999.99"),
                "delivery_base_fee": _Dec("999999.99"),
                "delivery_per_km": _Dec("999999.99"),
                "delivery_free_over": _Dec("99999999.99"),
                "delivery_minimum_order": _Dec("999999.99"),
            }
            update_fields = []
            for f in self._DECIMAL_FIELDS:
                if f in body:
                    # Next61 A: sub-cent/garbage refuses, never rounds.
                    val = _strict_admin_delivery_decimal(
                        body[f], _DECIMAL_MAX[f])
                    if val is None:
                        return Response({"detail": f"Invalid value for {f}.", "code": "invalid"}, status=status.HTTP_400_BAD_REQUEST)
                    setattr(profile, f, val)
                    update_fields.append(f)

            if "delivery_radius_km" in body:
                raw = body["delivery_radius_km"]
                if raw in (None, "", "null"):
                    profile.delivery_radius_km = None
                else:
                    # Next62 A: plain numbers only (float() coerced
                    # underscore/non-ASCII/exponent text).
                    from tenancy.delivery_pricing import (
                        _strict_delivery_radius_km)
                    rv = _strict_delivery_radius_km(raw)
                    if rv is None:
                        return Response({"detail": "Invalid delivery_radius_km.", "code": "invalid"}, status=status.HTTP_400_BAD_REQUEST)
                    profile.delivery_radius_km = rv
                update_fields.append("delivery_radius_km")

            if "delivery_commission_pct" in body:
                # Platform's cut of the delivery fee, 0–100%. Default 0 → driver keeps 100%.
                pct = _strict_admin_delivery_decimal(
                    body["delivery_commission_pct"], _Dec("100"))
                if pct is None:
                    return Response({"detail": "Invalid delivery_commission_pct (0–100).", "code": "invalid"}, status=status.HTTP_400_BAD_REQUEST)
                profile.delivery_commission_pct = pct
                update_fields.append("delivery_commission_pct")

            if "marketplace_commission_pct" in body:
                # A5: the platform's marketplace take rate, a FRACTION in [0, 1]
                # (0.10 = 10%). Admin-only — owners cannot set their own platform
                # commission.
                mpct = _strict_admin_delivery_decimal(
                    body["marketplace_commission_pct"], _Dec("1"))
                if mpct is None:
                    return Response({"detail": "Invalid marketplace_commission_pct (0–1).", "code": "invalid"}, status=status.HTTP_400_BAD_REQUEST)
                profile.marketplace_commission_pct = mpct
                update_fields.append("marketplace_commission_pct")

            if "platform_delivery_enabled" in body:
                # Next13 A fresh: bool("false") enrolled the tenant in
                # the platform delivery network. Strict boolean only.
                if not isinstance(body["platform_delivery_enabled"], bool):
                    return Response({"detail": "platform_delivery_enabled must be a boolean.", "code": "invalid"}, status=status.HTTP_400_BAD_REQUEST)
                profile.platform_delivery_enabled = body["platform_delivery_enabled"]
                update_fields.append("platform_delivery_enabled")

            if "delivery_zone_description" in body:
                # Next13 A fresh: a list stored as "['medina']".
                _zone = body["delivery_zone_description"]
                if _zone is not None and not isinstance(_zone, str):
                    return Response({"detail": "delivery_zone_description must be text.", "code": "invalid"}, status=status.HTTP_400_BAD_REQUEST)
                # Next61 A: refuse overlong, never truncate the
                # customer-facing zone text at the column bound.
                if _zone is not None and len(_zone) > 200:
                    return Response({"detail": "delivery_zone_description must be 200 characters or fewer.", "code": "invalid"}, status=status.HTTP_400_BAD_REQUEST)
                # Next97 A fresh: control characters stored in
                # the customer-facing zone text unchecked.
                if _zone is not None and any(
                        ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff
                        for _c in _zone):
                    return Response({"detail": "delivery_zone_description must be plain text.", "code": "invalid"}, status=status.HTTP_400_BAD_REQUEST)
                profile.delivery_zone_description = _zone or ""
                update_fields.append("delivery_zone_description")

            if update_fields:
                # Profile has NO updated_at field — appending it makes save() raise
                # ValueError and 500 the whole PATCH (the exact trap documented in the
                # menu template-apply path). Save only the real changed fields.
                profile.save(update_fields=update_fields)
                # delivery_fee / delivery_minimum_order (and platform_delivery_enabled)
                # are listing-relevant fields serialized straight into the public
                # marketplace card (accounts/views.py MarketplaceView). They are
                # read-only on ProfileSerializer, so this admin PATCH is their ONLY
                # writer — bust the GLOBAL public-list cache so the listing card stops
                # showing the stale fee/minimum immediately instead of after the 90s
                # TTL. Gated on update_fields so a no-op PATCH doesn't invalidate
                # everyone's listing. Best-effort + lazy import (avoids import cycle).
                try:
                    from accounts.views import _bust_public_list_cache
                    _bust_public_list_cache()
                except Exception:
                    pass
            data = self._serialize(profile)

        if update_fields:
            # This endpoint is the ONLY writer of the platform's own revenue share
            # (delivery_commission_pct / marketplace_commission_pct) and of what the
            # tenant's customers are charged for delivery — audit who changed what.
            # `changes` holds old -> new only for values that actually differ (the
            # admin form PATCHes every field on each save). AdminAuditLog is a
            # shared (public-schema) model, so write it there, like the sibling
            # lifecycle/settings views.
            changes = {
                f: {"old": self._audit_value(before[f]), "new": self._audit_value(getattr(profile, f, None))}
                for f in update_fields
                if f in before and before[f] != getattr(profile, f, None)
            }
            with schema_context(get_public_schema_name()):
                log_admin_action(
                    action=AdminAuditLog.Actions.TENANT_DELIVERY_PRICING_UPDATED,
                    request=request,
                    actor=request.user,
                    tenant=tenant,
                    target_repr=f"tenant:{tenant.slug}",
                    metadata={"changed_fields": update_fields, "changes": changes},
                )

        return Response({"detail": "Delivery settings updated.", "delivery": data})


class AdminTenantTimelineView(APIView):
    permission_classes = [IsPlatformAdmin]

    def get(self, request, tenant_id):
        _belt = _pagination_belt(request, "page", "page_size")
        if _belt is not None:
            return _belt
        page = _parse_positive_int(
            request.query_params.get("page"),
            default=1,
            min_value=1,
        )
        page_size = _parse_positive_int(
            request.query_params.get("page_size"),
            default=DEFAULT_ADMIN_TENANT_TIMELINE_PAGE_SIZE,
            min_value=1,
            max_value=MAX_ADMIN_TENANT_TIMELINE_PAGE_SIZE,
        )

        with schema_context(get_public_schema_name()):
            tenant = get_object_or_404(Tenant.objects.only("id", "slug", "schema_name"), pk=tenant_id)
            if getattr(tenant, "schema_name", "") == get_public_schema_name():
                return Response({"detail": "Public tenant does not have admin timeline."}, status=status.HTTP_400_BAD_REQUEST)

            queryset = AdminAuditLog.objects.select_related("actor", "tenant", "lead").filter(tenant_id=tenant.id).order_by("-created_at")
            total = queryset.count()
            total_pages = max(1, ceil(total / page_size)) if total else 1
            if page > total_pages:
                page = total_pages

            offset = (page - 1) * page_size
            rows = queryset[offset : offset + page_size]
            data = AdminAuditLogSerializer(rows, many=True).data

        return Response(
            {
                "results": data,
                "pagination": {
                    "page": page,
                    "page_size": page_size,
                    "total": total,
                    "total_pages": total_pages,
                    "has_next": page < total_pages,
                    "has_prev": page > 1,
                },
            }
        )


class AdminTenantSettingsExportView(APIView):
    permission_classes = [IsPlatformAdmin]

    def get(self, request, tenant_id):
        with schema_context(get_public_schema_name()):
            tenant = get_object_or_404(Tenant.objects.select_related("plan").prefetch_related("domains"), pk=tenant_id)
            if getattr(tenant, "schema_name", "") == get_public_schema_name():
                return Response({"detail": "Public tenant settings export is not supported."}, status=status.HTTP_400_BAD_REQUEST)
            payload = _build_tenant_settings_export_payload(tenant)
            log_admin_action(
                action=AdminAuditLog.Actions.TENANT_SETTINGS_EXPORTED,
                request=request,
                actor=request.user,
                tenant=tenant,
                target_repr=f"tenant:{tenant.slug}",
                metadata={
                    "categories": len(payload.get("categories") or []),
                    "table_links": len(payload.get("table_links") or []),
                    "has_profile": bool(payload.get("profile")),
                },
            )
        return Response(payload, status=status.HTTP_200_OK)


class AdminTenantSettingsImportView(APIView):
    permission_classes = [IsPlatformAdmin]

    def post(self, request, tenant_id):
        # Next40 A carried+fresh: a non-object body was read as {}
        # and dropped silently, and a falsy garbage mode
        # (False/0/"") defaulted to the destructive "replace"
        # import. Refuse both before any tenant lookup or wipe;
        # only a missing mode keeps the replace default.
        if not isinstance(request.data, dict):
            return Response(
                {"detail": "Request body must be an object.",
                 "code": "bad_body"},
                status=status.HTTP_400_BAD_REQUEST)
        body = request.data
        _mode_raw = body.get("mode", "replace")
        # Next97 A fresh: mode was strip/lower-coerced, so a
        # respelled " REPLACE " ran the destructive replace
        # import (FE sends exact dry_run/replace). Exact mode
        # text only; a missing mode keeps the replace default.
        mode = _mode_raw if isinstance(_mode_raw, str) else ""
        if mode not in {"replace", "dry_run"}:
            return Response(
                {"detail": "Unsupported mode. Use replace or dry_run.",
                 "code": "bad_mode"},
                status=status.HTTP_400_BAD_REQUEST)

        payload = body.get("payload")
        if payload is None:
            payload = body
        else:
            # Next45 A carried: keys beside the mode/payload wrapper
            # were silently ignored (a section pasted outside the
            # payload never imported). Refuse before tenant lookup.
            _unknown_wrapper_keys = sorted(
                str(key)[:80] for key in body
                if key not in {"mode", "payload"})
            if _unknown_wrapper_keys:
                return Response(
                    {"detail": "Request body has unknown keys: "
                               + ", ".join(_unknown_wrapper_keys) + ".",
                     "code": "bad_body"},
                    status=status.HTTP_400_BAD_REQUEST)

        with schema_context(get_public_schema_name()):
            tenant = get_object_or_404(Tenant.objects.select_related("plan").prefetch_related("domains"), pk=tenant_id)
            if getattr(tenant, "schema_name", "") == get_public_schema_name():
                return Response({"detail": "Public tenant settings import is not supported."}, status=status.HTTP_400_BAD_REQUEST)

            try:
                summary = _apply_tenant_settings_import(tenant=tenant, payload=payload, commit=(mode == "replace"))
            except ValueError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            except DRFValidationError as exc:
                detail = exc.detail if isinstance(exc.detail, dict) else {"detail": exc.detail}
                return Response(detail, status=status.HTTP_400_BAD_REQUEST)
            except (TypeError, serializers.ValidationError) as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            except IntegrityError as exc:
                logger.warning("Settings import IntegrityError tenant=%s: %s", tenant_id, exc)
                return Response(
                    {"detail": "Import failed due to a data conflict (duplicate slug or constraint violation)."},
                    status=status.HTTP_409_CONFLICT,
                )

            log_admin_action(
                action=(
                    AdminAuditLog.Actions.TENANT_SETTINGS_IMPORTED
                    if mode == "replace"
                    else AdminAuditLog.Actions.TENANT_SETTINGS_IMPORT_DRY_RUN
                ),
                request=request,
                actor=request.user,
                tenant=tenant,
                target_repr=f"tenant:{tenant.slug}",
                metadata={
                    "mode": mode,
                    **summary,
                },
            )

        detail = (
            "Tenant settings imported."
            if mode == "replace"
            else "Dry-run passed. No changes were saved."
        )
        return Response({"detail": detail, "mode": mode, "summary": summary}, status=status.HTTP_200_OK)


class AdminPlanFeatureFlagListView(APIView):
    permission_classes = [IsPlatformAdmin]

    def get(self, request):
        with schema_context(get_public_schema_name()):
            plans = list(Plan.objects.order_by("name", "id"))
            plan_ids = [int(plan.id) for plan in plans]
            flag_rows = list(FeatureFlag.objects.filter(plan_id__in=plan_ids).order_by("plan_id", "key", "id"))

            flags_by_plan = {}
            for row in flag_rows:
                flags_by_plan.setdefault(int(getattr(row, "plan_id", 0)), []).append(row)

            data = [
                AdminPlanFeatureFlagPlanSerializer.from_plan(plan, flags=flags_by_plan.get(int(plan.id), []))
                for plan in plans
            ]

        return Response(
            {
                "catalog": plan_feature_flag_catalog(),
                "plans": data,
            },
            status=status.HTTP_200_OK,
        )


class AdminPlanFeatureFlagUpdateView(APIView):
    permission_classes = [IsPlatformAdmin]

    def put(self, request, plan_code):
        serializer = AdminPlanFeatureFlagUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        canonical_code = canonical_plan_code(plan_code)
        if not canonical_code:
            return Response({"detail": "Plan code is required."}, status=status.HTTP_400_BAD_REQUEST)

        with schema_context(get_public_schema_name()):
            plan = get_object_or_404(Plan, code=canonical_code)
            updated_keys = []
            for item in serializer.validated_data["feature_flags"]:
                key = item["key"]
                FeatureFlag.objects.update_or_create(
                    plan=plan,
                    key=key,
                    defaults={
                        "enabled": bool(item.get("enabled", False)),
                        "config": item.get("config"),
                    },
                )
                updated_keys.append(key)

            current_flags = list(FeatureFlag.objects.filter(plan_id=plan.id).order_by("key", "id"))
            payload = AdminPlanFeatureFlagPlanSerializer.from_plan(plan, flags=current_flags)
            log_admin_action(
                action=AdminAuditLog.Actions.PLAN_FEATURE_FLAGS_UPDATED,
                request=request,
                actor=request.user,
                target_repr=f"plan:{plan.code}",
                metadata={
                    "plan_code": plan.code,
                    "updated_keys": updated_keys,
                },
            )

        return Response(
            {
                "detail": "Plan feature flags updated.",
                "plan": payload,
            },
            status=status.HTTP_200_OK,
        )


class LeadProvisionPreviewView(APIView):
    permission_classes = [IsPlatformAdmin]

    def get(self, request, lead_id):
        lead = get_object_or_404(Lead, pk=lead_id)
        domain_suffix = request.query_params.get("domain_suffix", "localhost")
        requested_slug = request.query_params.get("requested_slug")
        try:
            return Response(preview_lead_provision(lead, domain_suffix=domain_suffix, requested_slug=requested_slug))
        except ValueError as exc:
            # Next50 A: overlong requested_slug is a clean 400,
            # not a 500 from the preview service.
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)


class LeadResendActivationView(APIView):
    permission_classes = [IsPlatformAdmin]

    def post(self, request, lead_id):
        lead = get_object_or_404(Lead, pk=lead_id)
        try:
            result = resend_activation_for_lead(lead)
        except OwnerAlreadyActivatedError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:
            logger.exception("Unexpected activation resend failure", extra={"lead_id": lead.id})
            return Response(
                {"detail": "Activation resend failed unexpectedly.", "error": str(exc)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        log_admin_action(
            action=AdminAuditLog.Actions.ACTIVATION_RESENT,
            request=request,
            tenant=result.tenant,
            lead=lead,
            target_repr=f"tenant:{result.tenant.slug}",
            # Audit rows are persisted + listed in the console: never the raw token.
            metadata={"activation_url": mask_token_in(result.activation_url, result.activation_token.token)},
        )
        onboarding_url = build_onboarding_url(result.tenant)
        public_menu_url = build_public_menu_url(result.tenant)
        return Response(
            {
                "detail": "Activation resent",
                "tenant": result.tenant.slug,
                "tenant_url": result.tenant_url,
                "workspace_url": result.workspace_url,
                "onboarding_url": onboarding_url,
                "signin_url": result.signin_url,
                "public_menu_url": public_menu_url,
                "owner_next_steps": build_owner_checklist(
                    result.workspace_url,
                    result.signin_url,
                    result.activation_url,
                    onboarding_url,
                    public_menu_url,
                ),
                "django_admin_url": result.admin_url,
                "admin_url": result.admin_url,
                "activation_url": result.activation_url,
                "activation_token": result.activation_token.token,
                "whatsapp_link": result.whatsapp_link,
                "whatsapp_message_template": result.whatsapp_message_template,
            }
        )


class SelfServiceResendActivationView(APIView):
    """B1: public, self-service activation resend keyed by email.

    LeadResendActivationView above is IsPlatformAdmin-only, so an owner whose
    24h single-use activation token expires had no way to get a fresh one
    without contacting support. This endpoint lets them request one directly.

    Security:
      - ALWAYS returns the same generic 200, whether or not the email matches
        a real, not-yet-activated account — prevents account enumeration.
      - Rate-limited per IP (reuses PublicLeadThrottle / "public_leads" scope,
        the same throttle the public lead-capture endpoint uses) AND per email
        address (sales.services.activation_resend_allowed — 3/hour; over the cap
        nothing is sent but the response stays the same generic 200).
      - Only a never-activated, active tenant OWNER gets a link — an account
        that has signed in or enrolled MFA is never re-activatable (that would
        be an MFA-less password reset); see sales.models.account_is_activated.
    """

    permission_classes = [AllowAny]
    throttle_classes = [PublicLeadThrottle]

    GENERIC_DETAIL = "If an account with that email needs activation, we've sent a new link."

    def post(self, request):
        # Next39 A carried: a non-object body crashed data.get (500),
        # breaking the generic anti-enumeration response. Stay generic.
        if not isinstance(request.data, dict):
            return Response({"detail": self.GENERIC_DETAIL},
                            status=status.HTTP_200_OK)
        _email_raw = request.data.get("email", "")
        email = _email_raw.strip() if isinstance(_email_raw, str) else ""
        if not email:
            return Response({"detail": self.GENERIC_DETAIL}, status=status.HTTP_200_OK)
        try:
            resend_activation_for_email(email)
        except Exception:
            # Never leak whether the lookup/resend failed vs. found-nothing —
            # log for ops visibility but keep the response generic either way.
            logger.exception("Self-service activation resend failed unexpectedly")
        return Response({"detail": self.GENERIC_DETAIL}, status=status.HTTP_200_OK)


class LeadOnboardingPackageView(APIView):
    permission_classes = [IsPlatformAdmin]

    def get(self, request, lead_id):
        lead = get_object_or_404(Lead, pk=lead_id)
        refresh_token = request.query_params.get("refresh_token") in {"1", "true", "yes"}
        try:
            result = onboarding_package_for_lead(lead, refresh_token=refresh_token)
        except OwnerAlreadyActivatedError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:
            logger.exception(
                "Unexpected onboarding package failure",
                extra={"lead_id": lead.id, "refresh_token": refresh_token},
            )
            return Response(
                {"detail": "Onboarding package failed unexpectedly.", "error": str(exc)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        log_admin_action(
            action=AdminAuditLog.Actions.ONBOARDING_PACKAGE_SENT,
            request=request,
            tenant=result.tenant,
            lead=lead,
            target_repr=f"tenant:{result.tenant.slug}",
            metadata={
                "refresh_token": refresh_token,
                "activation_url": mask_token_in(result.activation_url, result.activation_token.token),
            },
        )
        onboarding_url = build_onboarding_url(result.tenant)
        public_menu_url = build_public_menu_url(result.tenant)
        return Response(
            {
                "detail": "Onboarding package ready",
                "tenant": result.tenant.slug,
                "tenant_url": result.tenant_url,
                "workspace_url": result.workspace_url,
                "onboarding_url": onboarding_url,
                "signin_url": result.signin_url,
                "public_menu_url": public_menu_url,
                "owner_next_steps": build_owner_checklist(
                    result.workspace_url,
                    result.signin_url,
                    result.activation_url,
                    onboarding_url,
                    public_menu_url,
                ),
                "django_admin_url": result.admin_url,
                "admin_url": result.admin_url,
                "activation_url": result.activation_url,
                "activation_token": result.activation_token.token,
                "whatsapp_link": result.whatsapp_link,
                "whatsapp_message_template": result.whatsapp_message_template,
            }
        )


class AdminReservationAlertsView(APIView):
    permission_classes = [IsPlatformAdmin]

    def get(self, request):
        # Next97 B fresh: ?state=/?tenant= were strip/lower
        # coerced (FE sends exact state values, no tenant).
        # Exact enum / slug text only, before any query.
        state_filter = request.query_params.get("state") or "all"
        if state_filter not in {"all", "overdue", "due_soon"}:
            return Response({"detail": "Invalid state filter."}, status=status.HTTP_400_BAD_REQUEST)
        tenant_slug = request.query_params.get("tenant") or ""
        if tenant_slug and (
                len(tenant_slug) > 50
                or not re.fullmatch(
                    r"[a-z0-9]+(?:-[a-z0-9]+)*", tenant_slug)):
            return Response({"detail": "Invalid tenant filter."}, status=status.HTTP_400_BAD_REQUEST)
        _belt = _pagination_belt(request, "limit")
        if _belt is not None:
            return _belt
        limit = _parse_positive_int(request.query_params.get("limit"), default=30, min_value=1, max_value=200)

        with schema_context(get_public_schema_name()):
            now = timezone.now()
            overdue_cutoff = reservation_overdue_cutoff(now=now)
            due_soon_cutoff = reservation_due_soon_cutoff(now=now)

            base_scope = Lead.objects.filter(
                source__in=RESERVATION_SOURCES,
                status=Lead.Status.NEW,
                archived_at__isnull=True,
            )
            if tenant_slug:
                base_scope = base_scope.filter(tenant__slug=tenant_slug)

            # The overdue/due-soon counts are plain counts — run them on the lean scope
            # (no reminder-metrics annotation). Only the serialized rows need the annotation.
            overdue_count = base_scope.filter(created_at__lte=overdue_cutoff).count()
            due_soon_count = base_scope.filter(
                created_at__gt=overdue_cutoff, created_at__lte=due_soon_cutoff
            ).count()

            annotated_scope = _with_reservation_reminder_metrics(
                base_scope.select_related("tenant", "plan")
            )
            if state_filter == "overdue":
                rows = annotated_scope.filter(created_at__lte=overdue_cutoff).order_by("created_at")
            elif state_filter == "due_soon":
                rows = annotated_scope.filter(
                    created_at__gt=overdue_cutoff, created_at__lte=due_soon_cutoff
                ).order_by("created_at")
            else:
                rows = annotated_scope.filter(created_at__lte=due_soon_cutoff).order_by("created_at")

            results = LeadSerializer(rows[:limit], many=True, context={"_reservation_sla_now": now}).data

        return Response(
            {
                "generated_at": now,
                "filters": {
                    "state": state_filter,
                    "tenant": tenant_slug,
                    "limit": limit,
                },
                "thresholds": {
                    "overdue_minutes": reservation_sla_minutes(),
                    "due_soon_minutes": reservation_due_soon_minutes(),
                },
                "counts": {
                    "overdue": overdue_count,
                    "due_soon": due_soon_count,
                    "total_alerts": overdue_count + due_soon_count,
                },
                "results": results,
            }
        )


def _reservations_unavailable_response(tenant):
    """403 response when the tenant has no reservations capability
    (store types at any tier), else None. Store tier truth 24 Dec:
    bulk/timeline/reminder owner views were ungated while list/
    detail/patch/export already refused shops."""
    from tenancy.capabilities import tenant_capability_enabled
    if tenant_capability_enabled(tenant, "reservations"):
        return None
    return Response(
        {"detail": "Reservations are not available for this business.",
         "code": "reservations_unavailable"},
        status=status.HTTP_403_FORBIDDEN,
    )


class OwnerReservationListView(APIView):
    permission_classes = [IsAuthenticated, IsTenantEditor]

    def get(self, request):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)
        # Defense-in-depth: a shop tenant (no reservations capability) must not reach
        # the owner reservation endpoints by direct API call, mirroring the create-path gate.
        from tenancy.capabilities import tenant_capability_enabled
        if not tenant_capability_enabled(tenant, "reservations"):
            return Response(
                {"detail": "Reservations are not available for this business.",
                 "code": "reservations_unavailable"},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Next98 B fresh: exact enum/search text only
        # (FE sends exact values, trimmed search).
        status_filter = request.query_params.get("status") or ""
        if status_filter and status_filter not in OWNER_RESERVATION_STATUSES:
            return Response({"detail": "Invalid status filter."}, status=status.HTTP_400_BAD_REQUEST)
        reminder_filter = request.query_params.get("reminder_status") or ""
        if reminder_filter and reminder_filter not in OWNER_REMINDER_STATUSES:
            return Response({"detail": "Invalid reminder_status filter."}, status=status.HTTP_400_BAD_REQUEST)
        _belt = _search_belt(request)
        if _belt is not None:
            return _belt
        search = request.query_params.get("q") or ""
        from_date_raw = request.query_params.get("from")
        to_date_raw = request.query_params.get("to")
        booked_for_date_raw = request.query_params.get("booked_for_date")
        booked_for_from_raw = request.query_params.get("booked_for_from")
        booked_for_to_raw = request.query_params.get("booked_for_to")
        from_date = _parse_iso_date(from_date_raw or "")
        to_date = _parse_iso_date(to_date_raw or "")
        booked_for_date = _parse_iso_date(booked_for_date_raw or "")
        booked_for_from = _parse_iso_date(booked_for_from_raw or "")
        booked_for_to = _parse_iso_date(booked_for_to_raw or "")
        if from_date_raw and from_date is None:
            return Response({"detail": "Invalid 'from' date. Use YYYY-MM-DD."}, status=status.HTTP_400_BAD_REQUEST)
        if to_date_raw and to_date is None:
            return Response({"detail": "Invalid 'to' date. Use YYYY-MM-DD."}, status=status.HTTP_400_BAD_REQUEST)
        if booked_for_date_raw and booked_for_date is None:
            return Response({"detail": "Invalid 'booked_for_date'. Use YYYY-MM-DD."}, status=status.HTTP_400_BAD_REQUEST)
        if booked_for_from_raw and booked_for_from is None:
            return Response({"detail": "Invalid 'booked_for_from'. Use YYYY-MM-DD."}, status=status.HTTP_400_BAD_REQUEST)
        if booked_for_to_raw and booked_for_to is None:
            return Response({"detail": "Invalid 'booked_for_to'. Use YYYY-MM-DD."}, status=status.HTTP_400_BAD_REQUEST)
        if from_date and to_date and from_date > to_date:
            return Response({"detail": "'from' date cannot be after 'to' date."}, status=status.HTTP_400_BAD_REQUEST)
        if booked_for_from and booked_for_to and booked_for_from > booked_for_to:
            return Response({"detail": "'booked_for_from' cannot be after 'booked_for_to'."}, status=status.HTTP_400_BAD_REQUEST)
        _belt = _pagination_belt(request, "page", "page_size")
        if _belt is not None:
            return _belt
        page = _parse_positive_int(
            request.query_params.get("page"),
            default=1,
            min_value=1,
        )
        page_size = _parse_positive_int(
            request.query_params.get("page_size"),
            default=DEFAULT_OWNER_RESERVATION_PAGE_SIZE,
            min_value=1,
            max_value=MAX_OWNER_RESERVATION_PAGE_SIZE,
        )

        with schema_context(get_public_schema_name()):
            # Annotated queryset only feeds the serialized page rows (which render the
            # reminder metrics); the pagination total is a plain count, so run it on the
            # lean queryset (identical filters, no reminder-metrics annotation).
            queryset = _owner_reservations_queryset(
                tenant.id,
                status_filter=status_filter,
                reminder_filter=reminder_filter,
                search=search,
                from_date=from_date,
                to_date=to_date,
                booked_for_date=booked_for_date,
                booked_for_from=booked_for_from,
                booked_for_to=booked_for_to,
            )
            total = _owner_reservations_base_queryset(
                tenant.id,
                status_filter=status_filter,
                reminder_filter=reminder_filter,
                search=search,
                from_date=from_date,
                to_date=to_date,
                booked_for_date=booked_for_date,
                booked_for_from=booked_for_from,
                booked_for_to=booked_for_to,
            ).count()
            pages = max(1, ceil(total / page_size)) if total else 1
            page = min(page, pages)
            start = (page - 1) * page_size
            end = start + page_size
            rows = queryset.order_by("-created_at")[start:end]
            data = OwnerReservationSerializer(rows, many=True).data
            counts = _owner_reservation_counts(
                tenant.id,
                reminder_filter=reminder_filter,
                search=search,
                from_date=from_date,
                to_date=to_date,
                booked_for_date=booked_for_date,
            )
        return Response(
            {
                "results": data,
                "pagination": {
                    "page": page,
                    "page_size": page_size,
                    "total": total,
                    "pages": pages,
                    "has_next": page < pages,
                    "has_prev": page > 1,
                },
                "counts": {
                    "total": counts["total"],
                    "new": counts[Lead.Status.NEW],
                    "overdue_new": counts["overdue_new"],
                    "contacted": counts[Lead.Status.CONTACTED],
                    "won": counts[Lead.Status.WON],
                    "lost": counts[Lead.Status.LOST],
                    "no_show": counts[Lead.Status.NO_SHOW],
                },
            }
        )


class OwnerReservationDetailView(APIView):
    permission_classes = [IsAuthenticated, IsTenantEditor]

    def put(self, request, lead_id):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)
        from tenancy.capabilities import tenant_capability_enabled
        if not tenant_capability_enabled(tenant, "reservations"):
            return Response(
                {"detail": "Reservations are not available for this business.",
                 "code": "reservations_unavailable"},
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = OwnerReservationUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with schema_context(get_public_schema_name()):
            lead = get_object_or_404(
                Lead,
                pk=lead_id,
                tenant_id=tenant.id,
                source__in=RESERVATION_SOURCES,
                archived_at__isnull=True,
            )
            previous_status = lead.status
            target_status = serializer.validated_data["status"]
            if not Lead.allows_reservation_transition(previous_status, target_status):
                return Response(
                    {
                        "detail": f"Cannot change reservation status from {previous_status} to {target_status}.",
                        "code": "invalid_transition",
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            lead.status = target_status
            lead.save(update_fields=["status", "updated_at"])
            if previous_status != lead.status:
                _log_reservation_timeline_event(
                    lead=lead,
                    tenant=tenant,
                    actor=request.user,
                    action=ReservationTimelineEvent.Actions.STATUS_CHANGE,
                    previous_status=previous_status,
                    new_status=lead.status,
                    note=f"Status updated from {previous_status} to {lead.status}.",
                )
            payload = OwnerReservationSerializer(lead).data

        # Send confirmation email when owner marks a reservation as "won" (confirmed).
        if lead.status == Lead.Status.WON and previous_status != Lead.Status.WON and lead.email and lead.cancel_token_hash:
            try:
                from sales.messaging import build_reservation_manage_url, send_reservation_confirmed_email
                # Heavy27-D rotation-on-resend: the confirmed email carries a
                # FRESH manage link; the booking-time link is revoked.
                # Heavy28-D: a failed send CAS-restores the previous
                # hash so the booking-time link is not killed for nothing.
                _prev_hash = lead.cancel_token_hash
                with schema_context(get_public_schema_name()):
                    lead.issue_cancel_token(save=True)
                _sent = send_reservation_confirmed_email(
                    tenant, lead,
                    build_reservation_manage_url(tenant, lead.cancel_token),
                )
                if not _sent and _prev_hash:
                    with schema_context(get_public_schema_name()):
                        Lead.objects.filter(
                            pk=lead.pk,
                            cancel_token_hash=lead.cancel_token_hash,
                        ).update(cancel_token_hash=_prev_hash)
            except Exception:
                pass

        return Response(payload)

    def patch(self, request, lead_id):
        """PATCH /api/owner/reservations/<id>/ — update booked_for for drag-to-reschedule,
        and/or assign (or clear) the table (R10-06).

        Either field may be sent alone. The booked_for path is unchanged
        (same serializer rules, same save fields, same timeline note) so the
        reschedule tests keep passing verbatim. A table assignment resolves
        the slug against the tenant's active tables -- the Lead lookup below
        runs in the public schema, but TableLink lives in the tenant schema,
        so the resolution runs in its own tenant-schema block first.
        Unknown slug -> 400 unknown_table; "" / null clears the assignment.
        """
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)
        from tenancy.capabilities import tenant_capability_enabled
        if not tenant_capability_enabled(tenant, "reservations"):
            return Response(
                {"detail": "Reservations are not available for this business.",
                 "code": "reservations_unavailable"},
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = OwnerReservationPatchSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        # R10-06: resolve the table first (tenant schema), before the Lead
        # lookup (public schema) below.
        _table = None
        _table_provided = "table_slug" in serializer.validated_data
        if _table_provided:
            _slug = serializer.validated_data.get("table_slug") or ""
            if _slug:
                with schema_context(tenant.schema_name):
                    _table = TableLink.objects.filter(slug=_slug, is_active=True).first()
                if _table is None:
                    return Response(
                        {"detail": "Unknown table.", "code": "unknown_table"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

        with schema_context(get_public_schema_name()):
            lead = get_object_or_404(
                Lead,
                pk=lead_id,
                tenant_id=tenant.id,
                source__in=RESERVATION_SOURCES,
                archived_at__isnull=True,
            )
            previous_booked_for = lead.booked_for
            previous_table_slug = getattr(lead, "table_slug", "") or ""
            update_fields = []
            note_parts = []
            if "booked_for" in serializer.validated_data:
                lead.booked_for = serializer.validated_data["booked_for"]
                update_fields.append("booked_for")
                if lead.booked_for != previous_booked_for:
                    note_parts.append(
                        f"Reservation time changed from {previous_booked_for} to {lead.booked_for}."
                    )
            if _table_provided:
                lead.table_slug = _table.slug if _table else ""
                lead.table_label = _table.label if _table else ""
                update_fields.extend(["table_slug", "table_label"])
                if lead.table_slug != previous_table_slug:
                    if _table:
                        note_parts.append(f"Table assigned: {_table.label}.")
                    else:
                        note_parts.append("Table assignment cleared.")
            update_fields.append("updated_at")
            lead.save(update_fields=update_fields)
            if note_parts:
                _log_reservation_timeline_event(
                    lead=lead,
                    tenant=tenant,
                    actor=request.user,
                    action=ReservationTimelineEvent.Actions.NOTE,
                    note=" ".join(note_parts),
                )
            payload = OwnerReservationSerializer(lead).data

        return Response(payload)


class OwnerReservationBulkStatusView(APIView):
    permission_classes = [IsAuthenticated, IsTenantEditor]

    def post(self, request):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)
        _blocked = _reservations_unavailable_response(tenant)
        if _blocked is not None:
            return _blocked

        serializer = OwnerReservationBulkUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ids = serializer.validated_data["ids"]
        status_value = serializer.validated_data["status"]

        with schema_context(get_public_schema_name()):
            queryset = Lead.objects.filter(
                id__in=ids,
                tenant_id=tenant.id,
                source__in=RESERVATION_SOURCES,
                archived_at__isnull=True,
            )
            leads = list(queryset.only("id", "status", "email", "cancel_token_hash"))
            invalid_ids = sorted(
                lead.id
                for lead in leads
                if not Lead.allows_reservation_transition(lead.status, status_value)
            )
            if invalid_ids:
                return Response(
                    {
                        "detail": f"Cannot change {len(invalid_ids)} reservation(s) to {status_value} from their current status.",
                        "code": "invalid_transition",
                        "invalid_ids": invalid_ids,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            found_ids = [lead.id for lead in leads]
            found_set = set(found_ids)
            missing_ids = sorted([item for item in ids if item not in found_set])
            changed_ids = [lead.id for lead in leads if lead.status != status_value]
            timestamp = timezone.now()
            updated_count = queryset.filter(id__in=changed_ids).update(status=status_value, updated_at=timestamp)
            if changed_ids:
                actor_id = getattr(request.user, "pk", None) if getattr(request.user, "is_authenticated", False) else None
                events = []
                for lead in leads:
                    if lead.id not in changed_ids:
                        continue
                    events.append(
                        ReservationTimelineEvent(
                            lead_id=lead.id,
                            tenant_id=getattr(tenant, "id", None),
                            actor_id=actor_id,
                            action=ReservationTimelineEvent.Actions.BULK_STATUS_CHANGE,
                            note=f"Bulk status update from {lead.status} to {status_value}.",
                            previous_status=lead.status,
                            new_status=status_value,
                        )
                    )
                ReservationTimelineEvent.objects.bulk_create(events)

        # Bulk parity with the single-item confirm (OwnerReservationDetailView.put): email
        # each customer whose reservation transitioned TO "won" (confirmed). Dispatched
        # async via enqueue so confirming a big batch doesn't block the request on
        # sequential SMTP sends. changed_ids (with status_value==WON) is exactly the
        # not-yet-won → won transition set.
        if status_value == Lead.Status.WON and changed_ids:
            from accounts.tasks import enqueue, reservation_confirmed_email
            changed_set = set(changed_ids)
            for lead in leads:
                if lead.id in changed_set and (getattr(lead, "email", "") or "").strip() and lead.cancel_token_hash:
                    enqueue(reservation_confirmed_email, lead.id, tenant.id)

        return Response(
            {
                "updated_count": updated_count,
                "status": status_value,
                "ids": sorted(found_ids),
                "missing_ids": missing_ids,
            }
        )


class OwnerReservationBulkReminderView(APIView):
    permission_classes = [IsAuthenticated, IsTenantEditor]

    def post(self, request):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)
        _blocked = _reservations_unavailable_response(tenant)
        if _blocked is not None:
            return _blocked

        serializer = OwnerReservationBulkReminderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        ids = serializer.validated_data["ids"]
        require_failed_last_reminder = serializer.validated_data.get("require_failed_last_reminder", False)

        with schema_context(get_public_schema_name()):
            queryset = Lead.objects.filter(
                id__in=ids,
                tenant_id=tenant.id,
                source__in=RESERVATION_SOURCES,
                archived_at__isnull=True,
            )
            leads = list(_with_reservation_reminder_metrics(queryset))
            found_ids = [lead.id for lead in leads]
            found_set = set(found_ids)
            missing_ids = sorted([item for item in ids if item not in found_set])
            skipped_unavailable_ids = []
            skipped_no_phone_ids = []
            skipped_not_failed_ids = []
            results = []

            for lead in leads:
                if lead.status == Lead.Status.LOST:
                    skipped_unavailable_ids.append(lead.id)
                    continue
                if require_failed_last_reminder and getattr(lead, "last_reminder_status", "") != ReservationReminder.Statuses.FAILED:
                    skipped_not_failed_ids.append(lead.id)
                    continue
                payload = _build_whatsapp_reservation_reminder(lead=lead, tenant=tenant)
                if payload is None:
                    skipped_no_phone_ids.append(lead.id)
                    continue

                # B-06 (Run 8 S1-D): SENT is the *prepared* state — the wa.me
                # link was generated and handed to the owner. It is NOT proof the
                # guest received anything; the outcome is only recorded when the
                # owner reconciles it (reminder-result / bulk-reminder-result).
                reminder = ReservationReminder.objects.create(
                    lead_id=lead.id,
                    tenant_id=getattr(tenant, "id", None),
                    actor_id=getattr(request.user, "pk", None) if getattr(request.user, "is_authenticated", False) else None,
                    channel=ReservationReminder.Channels.WHATSAPP,
                    status=ReservationReminder.Statuses.SENT,
                    phone=payload["phone"],
                    message=payload["message"],
                    whatsapp_link=payload["whatsapp_link"],
                )
                _log_reservation_timeline_event(
                    lead=lead,
                    tenant=tenant,
                    actor=request.user,
                    action=ReservationTimelineEvent.Actions.NOTE,
                    note=f"Bulk WhatsApp reminder prepared (tracking id: {reminder.id}). Outcome unknown until the owner marks it sent or failed.",
                )
                results.append(
                    {
                        "lead_id": lead.id,
                        "reminder_id": reminder.id,
                        "status": ReservationReminder.Statuses.SENT,
                        "phone": payload["phone"],
                        "whatsapp_link": payload["whatsapp_link"],
                    }
                )

        return Response(
            {
                "prepared_count": len(results),
                "require_failed_last_reminder": bool(require_failed_last_reminder),
                "ids": sorted(found_ids),
                "missing_ids": missing_ids,
                "skipped_unavailable_ids": sorted(skipped_unavailable_ids),
                "skipped_no_phone_ids": sorted(skipped_no_phone_ids),
                "skipped_not_failed_ids": sorted(skipped_not_failed_ids),
                "results": results,
            }
        )


class OwnerReservationTimelineView(APIView):
    permission_classes = [IsAuthenticated, IsTenantEditor]

    def get(self, request, lead_id):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)
        _blocked = _reservations_unavailable_response(tenant)
        if _blocked is not None:
            return _blocked
        _belt = _pagination_belt(request, "limit")
        if _belt is not None:
            return _belt
        limit = _parse_positive_int(
            request.query_params.get("limit"),
            default=50,
            min_value=1,
            max_value=200,
        )

        with schema_context(get_public_schema_name()):
            lead = get_object_or_404(
                Lead,
                pk=lead_id,
                tenant_id=tenant.id,
                source__in=RESERVATION_SOURCES,
                archived_at__isnull=True,
            )
            events = (
                ReservationTimelineEvent.objects.filter(lead_id=lead.id)
                .select_related("actor")
                .order_by("-created_at", "-id")[:limit]
            )
            data = ReservationTimelineEventSerializer(events, many=True).data
        return Response(data)

    def post(self, request, lead_id):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)
        _blocked = _reservations_unavailable_response(tenant)
        if _blocked is not None:
            return _blocked
        serializer = ReservationTimelineCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        note = serializer.validated_data["note"].strip()

        with schema_context(get_public_schema_name()):
            lead = get_object_or_404(
                Lead,
                pk=lead_id,
                tenant_id=tenant.id,
                source__in=RESERVATION_SOURCES,
                archived_at__isnull=True,
            )
            event = ReservationTimelineEvent.objects.create(
                lead_id=getattr(lead, "id", None),
                tenant_id=getattr(tenant, "id", None),
                actor_id=getattr(request.user, "pk", None) if getattr(request.user, "is_authenticated", False) else None,
                action=ReservationTimelineEvent.Actions.NOTE,
                note=note,
            )
            data = ReservationTimelineEventSerializer(event).data
        return Response(data, status=status.HTTP_201_CREATED)


class OwnerReservationReminderView(APIView):
    permission_classes = [IsAuthenticated, IsTenantEditor]

    def post(self, request, lead_id):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)
        _blocked = _reservations_unavailable_response(tenant)
        if _blocked is not None:
            return _blocked

        with schema_context(get_public_schema_name()):
            lead = get_object_or_404(
                Lead,
                pk=lead_id,
                tenant_id=tenant.id,
                source__in=RESERVATION_SOURCES,
                archived_at__isnull=True,
            )
            if lead.status == Lead.Status.LOST:
                return Response({"detail": "Cannot send reminder for unavailable reservations."}, status=status.HTTP_400_BAD_REQUEST)

            payload = _build_whatsapp_reservation_reminder(lead=lead, tenant=tenant)
            if payload is None:
                return Response(
                    {"detail": "Reservation has no valid phone number for WhatsApp reminder."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            # B-06 (Run 8 S1-D): SENT is the *prepared* state — see the bulk
            # prepare above. The returned whatsapp_link is the server-generated
            # wa.me URL; nothing is marked opened/failed here.
            reminder = ReservationReminder.objects.create(
                lead_id=lead.id,
                tenant_id=getattr(tenant, "id", None),
                actor_id=getattr(request.user, "pk", None) if getattr(request.user, "is_authenticated", False) else None,
                channel=ReservationReminder.Channels.WHATSAPP,
                status=ReservationReminder.Statuses.SENT,
                phone=payload["phone"],
                message=payload["message"],
                whatsapp_link=payload["whatsapp_link"],
            )

            _log_reservation_timeline_event(
                lead=lead,
                tenant=tenant,
                actor=request.user,
                action=ReservationTimelineEvent.Actions.NOTE,
                note=f"WhatsApp reminder prepared (tracking id: {reminder.id}). Outcome unknown until the owner marks it sent or failed.",
            )

        return Response(ReservationReminderSerializer(reminder).data, status=status.HTTP_201_CREATED)


class OwnerReservationReminderResultView(APIView):
    permission_classes = [IsAuthenticated, IsTenantEditor]

    def post(self, request, lead_id):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)

        serializer = ReservationReminderResultSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reminder_id = serializer.validated_data["reminder_id"]
        result_status = serializer.validated_data["status"]
        result_error = serializer.validated_data.get("error", "").strip()

        with schema_context(get_public_schema_name()):
            lead = get_object_or_404(
                Lead,
                pk=lead_id,
                tenant_id=tenant.id,
                source__in=RESERVATION_SOURCES,
                archived_at__isnull=True,
            )
            reminder = get_object_or_404(
                ReservationReminder,
                pk=reminder_id,
                lead_id=lead.id,
                tenant_id=tenant.id,
            )
            if reminder.status in (
                ReservationReminder.Statuses.OPENED,
                ReservationReminder.Statuses.FAILED,
            ):
                # B-06/B-07 (Run 8 S1-D): a reconciled reminder is terminal. A
                # stale list (or a double-tap) must not overwrite the outcome
                # the owner already recorded.
                return Response(
                    {
                        "detail": "Reminder already reconciled.",
                        "code": "already_reconciled",
                        "status": reminder.status,
                        "reminder": ReservationReminderSerializer(reminder).data,
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            reminder.status = result_status
            if result_status == ReservationReminder.Statuses.FAILED and result_error:
                reminder.failure_reason = result_error[:255]
            elif result_status != ReservationReminder.Statuses.FAILED:
                reminder.failure_reason = ""
            reminder.save(update_fields=["status", "failure_reason", "updated_at"])

            note = f"Reminder {reminder.id} marked {result_status}."
            if reminder.failure_reason:
                note = f"{note} Reason: {reminder.failure_reason}"
            _log_reservation_timeline_event(
                lead=lead,
                tenant=tenant,
                actor=request.user,
                action=ReservationTimelineEvent.Actions.NOTE,
                note=note,
            )

        return Response(ReservationReminderSerializer(reminder).data)


class OwnerReservationBulkReminderResultView(APIView):
    permission_classes = [IsAuthenticated, IsTenantEditor]

    def post(self, request):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)
        _blocked = _reservations_unavailable_response(tenant)
        if _blocked is not None:
            return _blocked

        serializer = OwnerReservationBulkReminderResultSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        items = serializer.validated_data["items"]

        updated = []
        missing = []
        already_reconciled = []
        with schema_context(get_public_schema_name()):
            for item in items:
                lead_id = item["lead_id"]
                reminder_id = item["reminder_id"]
                result_status = item["status"]
                result_error = item.get("error", "").strip()
                try:
                    lead = get_object_or_404(
                        Lead,
                        pk=lead_id,
                        tenant_id=tenant.id,
                        source__in=RESERVATION_SOURCES,
                        archived_at__isnull=True,
                    )
                    reminder = get_object_or_404(
                        ReservationReminder,
                        pk=reminder_id,
                        lead_id=lead.id,
                        tenant_id=tenant.id,
                    )
                except Http404:
                    missing.append(
                        {
                            "lead_id": lead_id,
                            "reminder_id": reminder_id,
                            "reason": "not_found",
                        }
                    )
                    continue

                if reminder.status in (
                    ReservationReminder.Statuses.OPENED,
                    ReservationReminder.Statuses.FAILED,
                ):
                    # B-07 (Run 8 S1-D): terminal outcome already recorded —
                    # report it so the caller drops the row from its retry
                    # list, but do not overwrite it.
                    already_reconciled.append(
                        {
                            "lead_id": lead.id,
                            "reminder_id": reminder.id,
                            "status": reminder.status,
                        }
                    )
                    continue

                reminder.status = result_status
                if result_status == ReservationReminder.Statuses.FAILED and result_error:
                    reminder.failure_reason = result_error[:255]
                elif result_status != ReservationReminder.Statuses.FAILED:
                    reminder.failure_reason = ""
                reminder.save(update_fields=["status", "failure_reason", "updated_at"])

                note = f"Reminder {reminder.id} marked {result_status} (bulk reconciliation)."
                if reminder.failure_reason:
                    note = f"{note} Reason: {reminder.failure_reason}"
                _log_reservation_timeline_event(
                    lead=lead,
                    tenant=tenant,
                    actor=request.user,
                    action=ReservationTimelineEvent.Actions.NOTE,
                    note=note,
                )
                updated.append(
                    {
                        "lead_id": lead.id,
                        "reminder_id": reminder.id,
                        "status": reminder.status,
                    }
                )

        return Response(
            {
                "updated_count": len(updated),
                "missing_count": len(missing),
                "already_reconciled_count": len(already_reconciled),
                "updated": updated,
                "missing": missing,
                "already_reconciled": already_reconciled,
            }
        )


class OwnerReservationExportView(APIView):
    permission_classes = [IsAuthenticated, IsTenantEditor]
    throttle_classes = [OwnerExportThrottle]

    def get(self, request):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)
        # Defense-in-depth: a shop tenant (no reservations capability) must not reach
        # the owner reservation endpoints by direct API call, mirroring the create-path gate.
        from tenancy.capabilities import tenant_capability_enabled
        if not tenant_capability_enabled(tenant, "reservations"):
            return Response(
                {"detail": "Reservations are not available for this business.",
                 "code": "reservations_unavailable"},
                status=status.HTTP_403_FORBIDDEN,
            )

        # Next98 B fresh: exact enum/search text only
        # (FE sends exact values, trimmed search).
        status_filter = request.query_params.get("status") or ""
        if status_filter and status_filter not in OWNER_RESERVATION_STATUSES:
            return Response({"detail": "Invalid status filter."}, status=status.HTTP_400_BAD_REQUEST)
        reminder_filter = request.query_params.get("reminder_status") or ""
        if reminder_filter and reminder_filter not in OWNER_REMINDER_STATUSES:
            return Response({"detail": "Invalid reminder_status filter."}, status=status.HTTP_400_BAD_REQUEST)
        _belt = _search_belt(request)
        if _belt is not None:
            return _belt
        search = request.query_params.get("q") or ""
        from_date_raw = request.query_params.get("from")
        to_date_raw = request.query_params.get("to")
        from_date = _parse_iso_date(from_date_raw or "")
        to_date = _parse_iso_date(to_date_raw or "")
        if from_date_raw and from_date is None:
            return Response({"detail": "Invalid 'from' date. Use YYYY-MM-DD."}, status=status.HTTP_400_BAD_REQUEST)
        if to_date_raw and to_date is None:
            return Response({"detail": "Invalid 'to' date. Use YYYY-MM-DD."}, status=status.HTTP_400_BAD_REQUEST)
        if from_date and to_date and from_date > to_date:
            return Response({"detail": "'from' date cannot be after 'to' date."}, status=status.HTTP_400_BAD_REQUEST)

        # R9-20 (Contract E): render timestamps in the TENANT-local tz, not
        # server UTC. Resolved here (tenant schema) — the Profile row lives in
        # the tenant schema, not the public schema the Lead rows are read from.
        from tenancy.openstate import tenant_timezone as _tenant_tz_fn
        _tenant_tz = _tenant_tz_fn(getattr(tenant, "profile", None))
        with schema_context(get_public_schema_name()):
            # The CSV never emits reminder-metric columns, so use the lean queryset
            # (same filters, no reminder-metrics annotation).
            rows = (
                _owner_reservations_base_queryset(
                    tenant.id,
                    status_filter=status_filter,
                    reminder_filter=reminder_filter,
                    search=search,
                    from_date=from_date,
                    to_date=to_date,
                )
                .order_by("-created_at")[:2000]
            )

            response = HttpResponse(content_type="text/csv; charset=utf-8")
            filename = f"{getattr(tenant, 'slug', 'tenant')}-reservations-{timezone.now():%Y%m%d}.csv"
            response["Content-Disposition"] = f'attachment; filename="{filename}"'
            response["Cache-Control"] = "private, no-store"  # Heavy30-D: authenticated download, never disk-cache on a shared device
            response.write("﻿")  # UTF-8 BOM for Excel on Windows

            writer = csv.writer(response)
            writer.writerow(["id", "created_at", "status", "name", "phone", "email", "source", "notes"])
            for lead in rows:
                writer.writerow(
                    [
                        getattr(lead, "id", ""),            # system id — safe
                        getattr(lead, "created_at", None).astimezone(_tenant_tz).isoformat()
                        if getattr(lead, "created_at", None)
                        else "",
                        getattr(lead, "status", ""),        # enum — safe
                        _csv_safe(getattr(lead, "name", "") or ""),   # customer-provided
                        _csv_safe(getattr(lead, "phone", "") or ""),  # customer-provided
                        _csv_safe(getattr(lead, "email", "") or ""),  # customer-provided
                        getattr(lead, "source", ""),        # enum / system — safe
                        _csv_safe(getattr(lead, "notes", "") or ""),  # customer-provided
                    ]
                )

        return response


class TierUpgradeRequestListCreateView(APIView):
    # Owner-only (21 Dec next2 A): IsTenantEditor includes TENANT_STAFF,
    # so any staff account could view billing, request/cancel upgrades
    # and schedule a downgrade that kills the POS at renewal.
    permission_classes = [IsAuthenticated, IsTenantOwner]

    def get(self, request):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)
        with schema_context(get_public_schema_name()):
            rows = (
                TierUpgradeRequest.objects.select_related(
                    "tenant",
                    "requester",
                    "approved_by",
                    "current_plan",
                    "target_plan",
                )
                .filter(tenant_id=tenant.id)
                .order_by("-requested_at")
            )
            # Materialise catch-up arrears so the serialized quote is
            # the exact approval total, exactly as the admin list does
            # (22 Dec next6 A: the owner list quoted stale arrears).
            _pending_row = next(
                (
                    r for r in rows
                    if r.status == TierUpgradeRequest.Status.PENDING
                ),
                None,
            )
            if _pending_row is not None:
                from .billing import sync_tenant_billing as _sync_billing

                try:
                    # The row's tenant instance: the serializer quotes
                    # from obj.tenant, so a downgrade sync applies
                    # must land on that same object.
                    _sync_billing(_pending_row.tenant)
                except Exception:
                    logger.exception(
                        "owner upgrade list: billing sync failed tenant_id=%s",
                        tenant.id,
                    )
            data = TierUpgradeRequestSerializer(rows, many=True).data
        return Response(data)

    def post(self, request):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)

        # Sync before validating the current tier (21 Dec next3 A):
        # a due scheduled downgrade must land first, or re-upgrading
        # to the tier just left is refused by the serializer.
        with schema_context(get_public_schema_name()):
            _tenant_obj = Tenant.objects.select_related("plan").get(pk=tenant.id)
            from .billing import sync_tenant_billing as _sync_billing

            _sync_billing(_tenant_obj)
            _tenant_obj.refresh_from_db(fields=["plan"])
            tenant.plan = _tenant_obj.plan
        serializer = TierUpgradeRequestCreateSerializer(data=request.data, context={"tenant": tenant})
        serializer.is_valid(raise_exception=True)

        try:
            upgrade_request = create_tier_upgrade_request(
                tenant=tenant,
                requester=request.user,
                target_plan_code=serializer.validated_data["target_plan"].code,
                payment_method=serializer.validated_data.get("payment_method", "cash"),
                payment_reference=serializer.validated_data.get("payment_reference", ""),
                customer_note=serializer.validated_data.get("customer_note", ""),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        log_admin_action(
            action=AdminAuditLog.Actions.TIER_UPGRADE_REQUESTED,
            request=request,
            actor=request.user,
            tenant=upgrade_request.tenant,
            target_repr=f"tier-upgrade-request:{upgrade_request.id}",
            metadata={
                "current_plan": upgrade_request.current_plan.code,
                "target_plan": upgrade_request.target_plan.code,
                "payment_method": upgrade_request.payment_method,
            },
        )
        return Response(TierUpgradeRequestSerializer(upgrade_request).data, status=status.HTTP_201_CREATED)


class TierUpgradeRequestCancelView(APIView):
    """POST /api/tier-upgrade-requests/<id>/cancel/ -- owner cancels a
    still-pending upgrade request (21 Dec P1 fix A)."""
    # Owner-only (21 Dec next2 A): staff must not cancel the owner's request.
    permission_classes = [IsAuthenticated, IsTenantOwner]

    def post(self, request, request_id):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            upgrade_request = cancel_tier_upgrade_request(
                tenant=tenant, request_id=request_id
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        log_admin_action(
            action=AdminAuditLog.Actions.TIER_UPGRADE_CANCELED,
            request=request,
            actor=request.user,
            tenant=upgrade_request.tenant,
            target_repr=f"tier-upgrade-request:{upgrade_request.id}",
            metadata={
                "current_plan": upgrade_request.current_plan.code,
                "target_plan": upgrade_request.target_plan.code,
            },
        )
        return Response(TierUpgradeRequestSerializer(upgrade_request).data)


class TierUpgradeTargetsView(APIView):
    # Owner-only (21 Dec next2 A): IsTenantEditor includes TENANT_STAFF,
    # so any staff account could view billing, request/cancel upgrades
    # and schedule a downgrade that kills the POS at renewal.
    permission_classes = [IsAuthenticated, IsTenantOwner]

    def get(self, request):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)

        with schema_context(get_public_schema_name()):
            tenant_obj = Tenant.objects.select_related("plan").get(pk=tenant.id)
            # Catch-up arrears first, so the owner quote includes every
            # elapsed unpaid period (same total admin approval collects).
            from .billing import sync_tenant_billing as _sync_billing
            _sync_billing(tenant_obj)
            tenant_obj.refresh_from_db(fields=["plan"])
            current_plan = tenant_obj.plan
            pending_exists = TierUpgradeRequest.objects.filter(
                tenant_id=tenant_obj.id,
                status=TierUpgradeRequest.Status.PENDING,
            ).exists()

            from tenancy.menu_only import tenant_menu_only_mode
            _menu_only = tenant_menu_only_mode(tenant_obj)
            _current_code = "starter" if _menu_only else getattr(current_plan, "code", "")
            # One row per canonical tier (21 Dec next3 A): alias plan
            # rows (basic/menu_whatsapp = starter) listed the same
            # product twice at possibly different prices. Prefer the
            # canonical-code row; keep an alias only when no canonical
            # row exists for that tier.
            _by_canonical = {}
            for _plan in Plan.objects.all():
                _canon = canonical_plan_code(_plan.code)
                _existing = _by_canonical.get(_canon)
                if _existing is None or (
                    _plan.code == _canon and _existing.code != _canon
                ):
                    _by_canonical[_canon] = _plan
            plans = list(_by_canonical.values())
            # Effective current plan: a menu-only tenant may sit on a
            # higher Plan row while paying the 99 MAD product; the
            # quote (and displayed current price) must start from what
            # they actually pay, exactly as admin approval computes it.
            _effective_plan = current_plan
            if _menu_only and getattr(current_plan, "code", "") != "starter":
                _effective_plan = next(
                    (p for p in plans if p.code == "starter"), current_plan
                )
            from .billing import (
                latest_subscription,
                plan_amount,
                serialize_proration_quote,
                upgrade_proration_quote,
            )
            _sub = latest_subscription(tenant_obj)
            _pending_plan_code = (
                external_plan_code(_sub.pending_plan.code)
                if _sub is not None and getattr(_sub, "pending_plan_id", None) else None
            )
            _pending_effective = (
                _sub.pending_plan_effective_date.isoformat()
                if _sub is not None and getattr(_sub, "pending_plan_effective_date", None)
                else None
            )
            targets = []
            downgrade_targets = []
            for plan in plans:
                if is_plan_upgrade(_current_code, getattr(plan, "code", "")):
                    item = TierUpgradeTargetSerializer.from_plan(
                        plan,
                        can_request=not pending_exists,
                    )
                    # Proration quote UI (21 Dec): the exact amount
                    # approval will collect today, shown BEFORE the
                    # owner requests -- never a surprise at payment.
                    # An inactive/unpriced tier gets no quote: it is
                    # not sellable (can_request=False + reason, P0-3).
                    if item["is_sellable"]:
                        try:
                            item["proration_quote"] = serialize_proration_quote(
                                upgrade_proration_quote(tenant_obj, _effective_plan, plan)
                            )
                        except ValueError:
                            item["proration_quote"] = None
                    else:
                        item["proration_quote"] = None
                    targets.append(item)
                elif plan_tier_order(getattr(plan, "code", "")) < plan_tier_order(_current_code):
                    # can_request stays True with a pending downgrade:
                    # schedule_tier_downgrade supports re-scheduling a
                    # different target (repricing the abandoned tier
                    # back), so the targets surface must not trap the
                    # owner behind cancel-first.
                    downgrade_targets.append(
                        TierUpgradeTargetSerializer.from_plan(
                            plan,
                            can_request=True,
                        )
                    )

            targets.sort(key=lambda item: (plan_tier_order(item["code"]), item["name"].lower()))
            downgrade_targets.sort(
                key=lambda item: (plan_tier_order(item["code"]), item["name"].lower())
            )
            _current_amount = plan_amount(_effective_plan)

        return Response(
            {
                "current_tier_code": external_plan_code(_current_code),
                "current_product_code": product_code_for_plan(_current_code),
                "approvals_held_proration": False,
                # Menu-only tenant on a higher Plan row: name the
                # product they pay for, matching current_tier_code.
                "current_tier_name": plan_display_name(
                    "starter" if _menu_only else getattr(current_plan, "code", ""),
                    fallback=getattr(current_plan, "name", ""),
                ),
                # Stored plan price display in billing: the owner sees
                # what their tier and each upgrade target cost, e.g.
                # 99 menu-only / 249 full. Null price -> null here, no
                # founding fallback (P0-3).
                "current_price_monthly": (
                    str(_current_amount) if _current_amount > 0 else None
                ),
                "current_currency": getattr(_effective_plan, "currency", "") or "MAD",
                "current_billing_period": getattr(_effective_plan, "billing_period", "") or "monthly",
                "has_pending_request": pending_exists,
                "pending_plan_code": _pending_plan_code,
                "pending_plan_effective_date": _pending_effective,
                "targets": targets,
                "downgrade_targets": downgrade_targets,
            }
        )



class TierDowngradeView(APIView):
    """POST /api/tier-downgrade/ -- schedule a downgrade at renewal.

    Proration ruling (20 Dec 2026): downgrades are never immediate and
    never refunded; the current tier runs to the end of the paid
    period, then the lower tier applies and renewal bills its price.
    """
    # Owner-only (21 Dec next2 A): staff must not schedule/cancel a downgrade.
    permission_classes = [IsAuthenticated, IsTenantOwner]

    def post(self, request):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)
        # Next39 A carried: a non-object body crashed .get (500).
        if request.data is not None and not isinstance(request.data, dict):
            return Response({"detail": "Request body must be an object."},
                            status=status.HTTP_400_BAD_REQUEST)
        _target_raw = (request.data or {}).get("target_plan_code")
        if _target_raw is not None and not isinstance(_target_raw, str):
            return Response(
                {"detail": "target_plan_code must be text."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        target_code = (_target_raw or "").strip()
        if not target_code:
            return Response(
                {"detail": "target_plan_code is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        from .billing import schedule_tier_downgrade
        with schema_context(get_public_schema_name()):
            target_plan = Plan.objects.filter(code=canonical_plan_code(target_code)).first()
            if target_plan is None:
                return Response({"detail": "Target plan does not exist."}, status=status.HTTP_400_BAD_REQUEST)
            try:
                result = schedule_tier_downgrade(tenant, target_plan)
            except ValueError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        log_admin_action(
            action=AdminAuditLog.Actions.TIER_DOWNGRADE_SCHEDULED,
            request=request,
            actor=request.user,
            tenant=result["tenant"],
            target_repr=f"tier-downgrade:{result['tenant'].id}",
            metadata={
                "current_plan": getattr(result["current_plan"], "code", ""),
                "pending_plan": getattr(result["pending_plan"], "code", ""),
                "effective_date": result["effective_date"].isoformat(),
                "refund_amount": str(result["refund_amount"]),
            },
        )
        _applied = bool(result.get("applied"))
        return Response(
            {
                "detail": (
                    "Downgrade applied: no paid period remained, so the "
                    "lower plan is active now; no refund is due."
                    if _applied
                    else "Downgrade scheduled at renewal. Your current plan stays "
                    "active until then; no refund is due for the current period."
                ),
                "current_plan_code": external_plan_code(getattr(result["current_plan"], "code", "")),
                "pending_plan_code": (
                    None
                    if _applied
                    else external_plan_code(getattr(result["pending_plan"], "code", ""))
                ),
                "effective_date": result["effective_date"].isoformat(),
                "refund_amount": str(result["refund_amount"]),
                "applied": _applied,
            },
            status=status.HTTP_200_OK,
        )


    def delete(self, request):
        """DELETE /api/tier-downgrade/ -- cancel the scheduled downgrade
        before renewal; current tier continues, renewal repriced back."""
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)
        from .billing import cancel_scheduled_downgrade
        with schema_context(get_public_schema_name()):
            try:
                result = cancel_scheduled_downgrade(tenant)
            except ValueError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        log_admin_action(
            action=AdminAuditLog.Actions.TIER_DOWNGRADE_CANCELED,
            request=request,
            actor=request.user,
            tenant=result["tenant"],
            target_repr=f"tier-downgrade:{result['tenant'].id}",
            metadata={
                "current_plan": getattr(result["current_plan"], "code", ""),
                "canceled_pending_plan": getattr(result["canceled_pending_plan"], "code", ""),
                "effective_date": (
                    result["effective_date"].isoformat()
                    if result["effective_date"] else None
                ),
            },
        )
        return Response(
            {
                "detail": "Scheduled downgrade canceled. Your current plan continues.",
                "current_plan_code": external_plan_code(getattr(result["current_plan"], "code", "")),
                "pending_plan_code": None,
                "pending_plan_effective_date": None,
            },
            status=status.HTTP_200_OK,
        )


class OwnerDashboardView(APIView):
    permission_classes = [IsAuthenticated, IsTenantEditor]

    def get(self, request):
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            return Response({"detail": "Tenant not resolved."}, status=status.HTTP_400_BAD_REQUEST)

        user = request.user
        # Staff without view_revenue permission get a stripped response
        # (analytics counts only, no financial data).
        can_view_revenue = user.is_tenant_owner or getattr(user, "perm_view_revenue", False)

        try:
            requested_days = int(request.query_params.get("days", "30"))
        except (TypeError, ValueError):
            requested_days = 30
        days = max(1, min(90, requested_days))
        since = timezone.now() - timedelta(days=days)

        # Today's reservation count — two plain COUNT queries, run in the public
        # schema where Lead lives.  Query Lead directly (not the metric-annotated
        # _owner_reservations_queryset) since we only need counts, not the
        # per-row reminder subqueries.
        # R9-20 (Contract E): "today" is the TENANT-local date, not the server
        # date — a reservation made at 00:30 local (23:30 UTC the day before)
        # belongs to the local today. Count over the aware local-midnight
        # window [today 00:00, tomorrow 00:00), built from date components
        # (DST-safe); a UTC __date filter would miss the early local hours.
        from datetime import datetime as _dt, timedelta as _td
        from tenancy.openstate import tenant_timezone as _tz_fn
        _tenant_tz = _tz_fn(getattr(tenant, "profile", None))
        _today = _dt.now(_tenant_tz).date()
        _today_start = _dt(_today.year, _today.month, _today.day, 0, 0, tzinfo=_tenant_tz)
        _tomorrow = _today + _td(days=1)
        _today_end = _dt(_tomorrow.year, _tomorrow.month, _tomorrow.day, 0, 0, tzinfo=_tenant_tz)
        with schema_context(get_public_schema_name()):
            _today_base = Lead.objects.filter(
                tenant_id=tenant.id,
                source__in=RESERVATION_SOURCES,
                archived_at__isnull=True,
                created_at__gte=_today_start,
                created_at__lt=_today_end,
            )
            today_reservations = _today_base.count()
            today_new_reservations = _today_base.filter(status=Lead.Status.NEW).count()

        categories_count = Category.objects.count()
        dishes_count = Dish.objects.count()

        # Low-stock alert: tracked dishes (stock_qty set) at or below each dish's own
        # low_stock_threshold (default 3). Soonest-to-run-out first. Operational signal
        # (shown to all staff, not just revenue viewers).
        low_stock = [
            {"slug": d.slug, "name": d.name, "stock_qty": d.stock_qty, "is_available": d.is_available}
            for d in Dish.objects.filter(
                stock_qty__isnull=False, stock_qty__lte=F("low_stock_threshold")
            ).order_by("stock_qty", "name")[:20]
        ]

        analytics_qs = AnalyticsEvent.objects.filter(created_at__gte=since)
        tracked_events = (
            "menu_view",
            "dish_view",
            "cart_view",
            "order_handoff_click",
            "checkout_click",
        )
        raw_counts = {
            row["event_type"]: row["count"]
            for row in analytics_qs.values("event_type").annotate(count=Count("id"))
        }
        counts = {event_type: int(raw_counts.get(event_type, 0)) for event_type in tracked_events}
        menu_views = counts.get("menu_view", 0)
        cart_views = counts.get("cart_view", 0)
        order_actions = counts.get("order_handoff_click", 0) + counts.get("checkout_click", 0)
        interaction_rate = round((order_actions / menu_views) * 100, 2) if menu_views else 0.0

        # Previous-period analytics counts (same window, shifted back)
        _prev_analytics_since = since - timedelta(days=days)
        _prev_analytics_qs = AnalyticsEvent.objects.filter(
            created_at__gte=_prev_analytics_since,
            created_at__lt=since,
        )
        _prev_raw = {
            row["event_type"]: row["count"]
            for row in _prev_analytics_qs.values("event_type").annotate(count=Count("id"))
        }
        _prev_counts = {ev: int(_prev_raw.get(ev, 0)) for ev in tracked_events}
        _prev_menu_views = _prev_counts.get("menu_view", 0)
        _prev_order_actions = _prev_counts.get("order_handoff_click", 0) + _prev_counts.get("checkout_click", 0)
        _prev_interaction_rate = round((_prev_order_actions / _prev_menu_views) * 100, 2) if _prev_menu_views else 0.0
        top_categories = list(
            analytics_qs.exclude(category_slug="")
            .values("category_slug")
            .annotate(count=Count("id"))
            .order_by("-count", "category_slug")[:5]
        )
        top_dishes = list(
            analytics_qs.exclude(dish_slug="")
            .values("dish_slug")
            .annotate(count=Count("id"))
            .order_by("-count", "dish_slug")[:5]
        )

        with schema_context(get_public_schema_name()):
            tenant_obj = Tenant.objects.select_related("plan").get(pk=tenant.id)
            current_plan = tenant_obj.plan
            pending_exists = TierUpgradeRequest.objects.filter(
                tenant_id=tenant_obj.id,
                status=TierUpgradeRequest.Status.PENDING,
            ).exists()

            from tenancy.menu_only import tenant_menu_only_mode as _tmm
            _current_code = "starter" if _tmm(tenant_obj) else getattr(current_plan, "code", "")
            upgrade_targets = []
            for plan in Plan.objects.all():
                if not is_plan_upgrade(_current_code, getattr(plan, "code", "")):
                    continue
                upgrade_targets.append(
                    TierUpgradeTargetSerializer.from_plan(
                        plan,
                        can_request=not pending_exists,
                    )
                )
            upgrade_targets.sort(key=lambda item: (plan_tier_order(item["code"]), item["name"].lower()))

            upgrade_rows = (
                TierUpgradeRequest.objects.select_related(
                    "tenant",
                    "requester",
                    "approved_by",
                    "current_plan",
                    "target_plan",
                )
                .filter(tenant_id=tenant_obj.id)
                .order_by("-requested_at")
            )
            upgrade_requests = TierUpgradeRequestSerializer(upgrade_rows, many=True).data

        # Revenue analytics — aggregate completed orders in the window
        # Staff without view_revenue permission receive null revenue_summary.
        if not can_view_revenue:
            return Response(
                {
                    "categories_count": categories_count,
                    "dishes_count": dishes_count,
                    "low_stock": low_stock,
                    "analytics_summary": {
                        "days": days,
                        "since": since.isoformat(),
                        "total_events": analytics_qs.count(),
                        "counts": counts,
                        "top_categories": top_categories,
                        "top_dishes": top_dishes,
                        "interaction_rate_pct": interaction_rate,
                        "prev_counts": _prev_counts,
                        "prev_interaction_rate_pct": _prev_interaction_rate,
                        "funnel": {
                            "menu_views": menu_views,
                            "cart_views": cart_views,
                            "order_intents": order_actions,
                            "orders_placed": 0,
                            "cart_rate_pct": round(cart_views / menu_views * 100, 1) if menu_views else None,
                            "intent_rate_pct": round(order_actions / cart_views * 100, 1) if cart_views else None,
                            "completion_rate_pct": None,
                            "overall_rate_pct": None,
                        },
                    },
                    "upgrade_meta": None,
                    "upgrade_targets": [],
                    "upgrade_requests": [],
                    "revenue_summary": None,
                    "fulfillment_breakdown": {},
                    "today_reservations": today_reservations,
                    "today_new_reservations": today_new_reservations,
                }
            )

        # Committed revenue / commission bills on the SHARED status set (menu.commission)
        # — CONFIRMED / PREPARING / READY / OUT_FOR_DELIVERY / COMPLETED — the IDENTICAL
        # set the owner commission statement (menu.views) bills on, so analytics and the
        # statement can never disagree. (This set adds OUT_FOR_DELIVERY, which the old
        # local list dropped: a delivery order in flight is committed revenue and must be
        # counted here too, not just billed on the statement.)
        billable_statuses = COMMISSIONABLE_STATUSES
        revenue_qs = Order.objects.filter(
            created_at__gte=since,
            status__in=billable_statuses,
        )
        revenue_agg = revenue_qs.aggregate(
            total_revenue=Sum("total"),
            order_count=Count("id"),
            wallet_revenue=Sum("wallet_amount_paid"),
        )
        total_revenue = float(revenue_agg["total_revenue"] or 0)
        order_count = revenue_agg["order_count"] or 0
        avg_order_value = round(total_revenue / order_count, 2) if order_count else 0.0
        # LEGACY FIELDS — these are computed from revenue_qs which includes
        # PREPARING/READY/CONFIRMED orders (all billable statuses).  They represent
        # the management-accounting gross view, NOT the "money in the drawer" view.
        # The response also contains payment_split (PAID orders only, built below)
        # which is the drawer-accurate figure.  Do NOT use wallet_revenue/cash_revenue
        # for reconciliation — use payment_split.wallet and payment_split.cash instead.
        # Both figures appear in the response to avoid breaking existing consumers;
        # new consumers should prefer payment_split.
        wallet_revenue = round(float(revenue_agg["wallet_revenue"] or 0), 2)
        cash_revenue = round(total_revenue - wallet_revenue, 2)

        # ── Loyalty & promotion performance (same window) ──────────────────────
        _lp = revenue_qs.aggregate(
            promo_discount_total=Sum("promotion_discount"),
            loyalty_discount_total=Sum("loyalty_discount"),
            points_earned_total=Sum("points_earned"),
            points_redeemed_total=Sum("redeemed_loyalty_points"),
        )
        loyalty_promo = {
            "promo_discount_total": round(float(_lp["promo_discount_total"] or 0), 2),
            "promo_order_count": revenue_qs.filter(promotion_discount__gt=0).count(),
            "loyalty_discount_total": round(float(_lp["loyalty_discount_total"] or 0), 2),
            "loyalty_order_count": revenue_qs.filter(loyalty_discount__gt=0).count(),
            "points_earned_total": int(_lp["points_earned_total"] or 0),
            "points_redeemed_total": int(_lp["points_redeemed_total"] or 0),
        }

        # ── Previous-period comparison (same window length, immediately before) ──
        prev_since = since - timedelta(days=days)
        prev_qs = Order.objects.filter(
            created_at__gte=prev_since,
            created_at__lt=since,
            status__in=billable_statuses,
        )
        prev_agg = prev_qs.aggregate(total_revenue=Sum("total"), order_count=Count("id"))
        prev_revenue = float(prev_agg["total_revenue"] or 0)
        prev_order_count = int(prev_agg["order_count"] or 0)
        prev_avg = round(prev_revenue / prev_order_count, 2) if prev_order_count else 0.0

        def _pct_change(current, previous):
            """Return signed % change or None when previous is zero (no baseline)."""
            if previous <= 0:
                return None
            return round((current - previous) / previous * 100, 1)

        prev_period = {
            "total_revenue": prev_revenue,
            "order_count": prev_order_count,
            "avg_order_value": prev_avg,
            "revenue_change_pct": _pct_change(total_revenue, prev_revenue),
            "order_change_pct": _pct_change(order_count, prev_order_count),
            "avg_change_pct": _pct_change(avg_order_value, prev_avg),
        }

        # Currency — pick the most recent order currency, fall back to the
        # most common dish currency in the catalogue, then USD.
        _order_currency = (
            revenue_qs.values_list("currency", flat=True)
            .exclude(currency="")
            .order_by("-created_at")
            .first()
        )
        if not _order_currency:
            from menu.models import Dish as _Dish
            _order_currency = (
                _Dish.objects
                .exclude(currency="")
                .values_list("currency", flat=True)
                .order_by()
                .first()
            )
        dashboard_currency = _order_currency or "USD"

        # Contract E: TruncDate must receive the tenant's IANA timezone so that
        # late-night orders (e.g. 00:30 UTC = 01:30 Africa/Casablanca) are bucketed
        # on the correct local calendar day rather than the UTC day.  Without tzinfo,
        # Django uses UTC, which disagrees with the daily-digest (which uses local tz)
        # and causes off-by-one day errors for any restaurant outside UTC.
        try:
            from zoneinfo import ZoneInfo as _ZoneInfo
            from django.conf import settings as _djsettings
            _profile = getattr(tenant, "profile", None)
            # Next143 C: padded stored tz reads
            # unconfigured (see _profile_now).
            _stored_tz = getattr(
                _profile, "timezone", "")
            _tz_name = _stored_tz if (
                isinstance(_stored_tz, str)
                and 1 <= len(_stored_tz) <= 64
                and _stored_tz
                == _stored_tz.strip()) else getattr(
                _djsettings, "TIME_ZONE", "UTC")
            _tenant_tz = _ZoneInfo(_tz_name)
        except Exception:
            _tenant_tz = None  # fall back to DB default (UTC) on invalid tz

        daily_rows = (
            revenue_qs.annotate(day=TruncDate("created_at", tzinfo=_tenant_tz))
            .values("day")
            .annotate(revenue=Sum("total"), orders=Count("id"))
            .order_by("day")
        )
        daily_revenue = [
            {
                "date": row["day"].isoformat(),
                "revenue": float(row["revenue"] or 0),
                "orders": row["orders"],
            }
            for row in daily_rows
        ]

        hourly_rows = (
            revenue_qs.annotate(hour=ExtractHour("created_at", tzinfo=_tenant_tz))
            .values("hour")
            .annotate(orders=Count("id"))
            .order_by("hour")
        )
        hourly_map = {row["hour"]: row["orders"] for row in hourly_rows}
        orders_by_hour = [hourly_map.get(h, 0) for h in range(24)]

        weekday_rows = (
            revenue_qs.annotate(weekday=ExtractWeekDay("created_at", tzinfo=_tenant_tz))
            .values("weekday")
            .annotate(orders=Count("id"))
            .order_by("weekday")
        )
        # ExtractWeekDay returns 1=Sunday … 7=Saturday
        weekday_map = {row["weekday"]: row["orders"] for row in weekday_rows}
        orders_by_weekday = [weekday_map.get(d, 0) for d in range(1, 8)]

        # 2D heatmap: (weekday 1-7) × (hour 0-23) → order count
        day_hour_rows = (
            revenue_qs
            .annotate(
                weekday=ExtractWeekDay("created_at", tzinfo=_tenant_tz),
                hour=ExtractHour("created_at", tzinfo=_tenant_tz),
            )
            .values("weekday", "hour")
            .annotate(orders=Count("id"))
        )
        dh_map = {(int(r["weekday"]), int(r["hour"])): int(r["orders"]) for r in day_hour_rows}
        # Result: list[7 days][24 hours], index 0 = Sunday
        orders_by_day_hour = [[dh_map.get((d, h), 0) for h in range(24)] for d in range(1, 8)]

        popular_dish_rows = (
            OrderItem.objects.filter(order__in=revenue_qs)
            .exclude(dish_slug="")
            .values("dish_slug", "dish_name")
            .annotate(order_count=Count("id"), total_revenue=Sum("subtotal"))
            .order_by("-order_count", "-total_revenue")[:10]
        )
        popular_dishes = [
            {
                "dish_slug": row["dish_slug"],
                "dish_name": row["dish_name"],
                "order_count": row["order_count"],
                "total_revenue": float(row["total_revenue"] or 0),
            }
            for row in popular_dish_rows
        ]

        # Food-cost % (B3 phase 1) — join OrderItems to Dish.cost_price via dish_slug.
        # Only items with a cost_price set contribute; we report coverage so the owner
        # knows how complete their cost data is.
        from django.db.models import Subquery, OuterRef, ExpressionWrapper
        from django.db.models.fields import DecimalField as _DFld

        _cost_sq = Dish.objects.filter(slug=OuterRef("dish_slug")).values("cost_price")[:1]
        _fc_agg = (
            OrderItem.objects
            .filter(order__in=revenue_qs, is_voided=False)
            .annotate(unit_cost=Subquery(_cost_sq))
            .filter(unit_cost__isnull=False)
            .annotate(
                item_cost=ExpressionWrapper(
                    F("unit_cost") * F("qty"),
                    output_field=_DFld(max_digits=12, decimal_places=2),
                )
            )
            .aggregate(
                total_food_cost=Sum("item_cost"),
                costed_item_count=Count("id"),
            )
        )
        _total_fc = float(_fc_agg["total_food_cost"] or 0)
        _costed_items = int(_fc_agg["costed_item_count"] or 0)
        # Total item count (non-voided) for coverage metric
        _all_item_count = OrderItem.objects.filter(order__in=revenue_qs, is_voided=False).count()
        food_cost = {
            "total_food_cost": round(_total_fc, 2),
            "food_cost_pct": (
                round(_total_fc / total_revenue * 100, 1) if total_revenue and _total_fc else None
            ),
            "gross_profit": round(total_revenue - _total_fc, 2) if _total_fc else None,
            "gross_profit_pct": (
                round((total_revenue - _total_fc) / total_revenue * 100, 1)
                if total_revenue and _total_fc else None
            ),
            "coverage_pct": (
                round(_costed_items / _all_item_count * 100, 1) if _all_item_count else None
            ),
            "has_cost_data": _costed_items > 0,
        }

        # Fulfillment breakdown — pickup / delivery / table split for the period
        _fulfillment_rows = (
            revenue_qs
            .values("fulfillment_type")
            .annotate(count=Count("id"), revenue=Sum("total"))
            .order_by()
        )
        _ft_total_orders = order_count or 1  # avoid division by zero
        _ft_total_revenue = total_revenue or 1
        fulfillment_breakdown = {}
        for row in _fulfillment_rows:
            ftype = row["fulfillment_type"] or "pickup"
            fcount = row["count"] or 0
            frev = float(row["revenue"] or 0)
            fulfillment_breakdown[ftype] = {
                "count": fcount,
                "revenue": round(frev, 2),
                "count_pct": round(fcount / _ft_total_orders * 100, 1),
                "revenue_pct": round(frev / _ft_total_revenue * 100, 1),
            }

        # Marketplace breakdown — orders that came via the platform marketplace
        from menu.models import Order as _OrderM
        _mkt_agg = revenue_qs.filter(source=_OrderM.Source.MARKETPLACE).aggregate(
            mkt_count=Count("id"),
            mkt_revenue=Sum("total"),
            mkt_commission=Sum("commission_amount"),
            mkt_commission_captured=Sum("commission_captured"),
        )
        marketplace_stats = {
            "order_count": _mkt_agg["mkt_count"] or 0,
            "revenue": float(_mkt_agg["mkt_revenue"] or 0),
            "commission_total": float(_mkt_agg["mkt_commission"] or 0),
            # Money rail: actually accrued into the platform balance (<= 
            # commission_total; the gap is confirmed-but-not-yet-captured or
            # reversed commission — the reconcile command explains it).
            "commission_captured": float(_mkt_agg["mkt_commission_captured"] or 0),
        }

        # R13-G3 (M-1): what the platform actually SETTLED out of the
        # captured commission in this window — the settlement off-ramp
        # (§6.1 of the settlement spec). Net SETTLEMENT minus
        # settlement-REVERSAL, MAD rows only, this tenant, same `since`
        # window as the captured column above (so captured − settled is
        # the still-held balance for the period). PlatformBalanceTransaction
        # lives in the shared public schema — the explicit context keeps
        # this from ever reading another tenant's rows. Raw net, not
        # clamped: a reversal of an earlier window's settlement landing
        # in this window is a real outflow the owner should see.
        from accounts.models import PlatformBalanceTransaction as _PBTSettled
        with schema_context(get_public_schema_name()):
            _settled_agg = _PBTSettled.objects.filter(
                tenant_id=tenant.id,
                currency="MAD",
                created_at__gte=since,
            ).aggregate(
                settled=Sum("amount", filter=Q(type=_PBTSettled.Type.SETTLEMENT)),
                settled_reversed=Sum(
                    "amount",
                    filter=Q(type=_PBTSettled.Type.REVERSAL)
                    & Q(reference__startswith="settlement-rev:"),
                ),
            )
        marketplace_stats["commission_settled"] = (
            float(_settled_agg["settled"] or 0)
            - float(_settled_agg["settled_reversed"] or 0)
        )

        # ── Payment split (ledger-aware wallet/cash) ──────────────────────────
        # Contract C (revenue-truth fix): the split must only include orders where
        # money has actually been collected (payment_status=PAID).  Using the full
        # revenue_qs (which includes PREPARING/READY/CONFIRMED dine-in orders that
        # have not yet been paid) would inflate cash: those orders have
        # wallet_amount_paid=0 and total>0, making the legacy path report
        # cash = total - wallet = total, falsely inflating the cash figure.
        #
        # The statement.gross / statement.net above intentionally include all
        # billable-status orders (committed revenue for management accounting);
        # this split is the "money in the drawer" view and must be narrower.
        from accounts.wallet_service import (
            wallet_real_money_enabled as _wallet_real_money_enabled,
        )
        from menu.revenue import split_revenue_for_orders as _split_revenue
        from menu.models import Order as _OrderForSplit
        _paid_qs = revenue_qs.filter(
            payment_status=_OrderForSplit.PaymentStatus.PAID,
        )
        _split = _split_revenue(_paid_qs, tenant_id=getattr(tenant, "id", None))
        payment_split = {
            "wallet": str(_split["wallet"]),
            "cash": str(_split["cash"]),
            "card": str(_split.get("card", "0.00")),
        }

        # —─ Today payment split (POS-UX-11, Wave C) —─
        # Cash/wallet collected TODAY for the Home snapshot. Same PAID-only
        # Contract C rule as payment_split above (unpaid orders would inflate
        # cash via the legacy path), bucketed by paid_at on the tenant's
        # current calendar day — the same "today" the daily entries use.
        if _tenant_tz is not None:
            _today = timezone.now().astimezone(_tenant_tz).date()
        else:
            _today = timezone.now().date()
        # R7-01: CANCELLED orders excluded — a cancelled prepaid order keeps
        # its PAID + paid_at and must never count as today's collected cash.
        _today_paid_qs = Order.objects.annotate(
            _paid_day=TruncDate("paid_at", tzinfo=_tenant_tz)
        ).filter(
            _paid_day=_today,
            payment_status=_OrderForSplit.PaymentStatus.PAID,
        ).exclude(status=_OrderForSplit.Status.CANCELLED)
        _today_split = _split_revenue(_today_paid_qs, tenant_id=getattr(tenant, "id", None))
        today_payment_split = {
            "wallet": str(_today_split["wallet"]),
            "cash": str(_today_split["cash"]),
            "card": str(_today_split.get("card", "0.00")),
        }

        # ── Top 5 items by revenue (non-voided OrderItem subtotals) ───────────
        _top_item_rows = (
            OrderItem.objects.filter(order__in=revenue_qs, is_voided=False)
            .exclude(dish_name="")
            .values("dish_name")
            .annotate(revenue=Sum("subtotal"), qty=Sum("qty"))
            .order_by("-revenue")[:5]
        )
        top_items_by_revenue = [
            {
                "dish_name": row["dish_name"],
                "revenue": str(round(float(row["revenue"] or 0), 2)),
                "qty": row["qty"] or 0,
            }
            for row in _top_item_rows
        ]

        # ── Financial statement ────────────────────────────────────────────────
        _stmt_agg = revenue_qs.aggregate(
            gross=Sum("total"),
            promo_discounts=Sum("promotion_discount"),
            loyalty_discounts=Sum("loyalty_discount"),
            tips=Sum("tip_amount"),
            commission=Sum("commission_amount"),
        )
        _gross = float(_stmt_agg["gross"] or 0)
        _promo = float(_stmt_agg["promo_discounts"] or 0)
        _loyalty = float(_stmt_agg["loyalty_discounts"] or 0)
        _tips = float(_stmt_agg["tips"] or 0)
        _commission = float(_stmt_agg["commission"] or 0)
        # SEMANTICS (do not "fix" without re-reading PlaceOrderView): Order.total
        # is computed as (subtotal - promo - loyalty) + tip at placement. So gross
        # (Sum of total) is ALREADY net of discounts and ALREADY includes tips.
        # The discount lines below are informational ("discounts given"), NOT
        # subtracted again; tips belong to staff and are REMOVED to get what the
        # house keeps:  net = gross - tips - commission.
        #
        # Contract C: add refunds_issued to the statement so the owner can see
        # how much was credited back to customers in this period.
        # Source: WalletTransaction.REFUND rows created within the analytics window.
        # This covers both cancel-refunds and partial void-refunds.
        # Cash refunds are not tracked (no cash-refund ledger exists today) — that
        # boundary is documented here so a future cash-refund feature knows where to add it.
        from accounts.models import WalletTransaction as _WTxS
        # CRITICAL: WalletTransaction is in the shared public schema; without
        # tenant_id this would aggregate REFUND rows from ALL tenants on the platform.
        # Upper bound (created_at__lt=_stmt_now) prevents refunds created after the
        # analytics window but before this response from inflating the figure.
        _stmt_now = timezone.now()
        _refund_agg = _WTxS.objects.filter(
            type=_WTxS.Type.REFUND,
            tenant_id=tenant.id,
            created_at__gte=since,
            created_at__lt=_stmt_now,
        ).aggregate(refunds_total=Sum("amount"))
        _refunds = float(_refund_agg["refunds_total"] or 0)

        statement = {
            "gross": str(round(_gross, 2)),
            "promo_discounts": str(round(_promo, 2)),
            "loyalty_discounts": str(round(_loyalty, 2)),
            "tips": str(round(_tips, 2)),
            "commission": str(round(_commission, 2)),
            "net": str(round(_gross - _tips - _commission, 2)),
            # Contract C: wallet refunds issued in the period (informational;
            # does not change the net formula above which is management-accounting gross).
            "refunds_issued": str(round(_refunds, 2)),
        }

        # Customer return rate & B2 new-vs-returning revenue split.
        # OPS-4 D: use a subquery instead of materialising a Python set of 2000+
        # phones.  phones_sq is a queryset (sub-SELECT); Order.objects.filter(
        # customer_phone__in=phones_sq) keeps all PKs server-side.
        phones_sq = (
            revenue_qs
            .exclude(customer_phone="")
            .values("customer_phone")
            .distinct()
        )
        total_phone_customers = phones_sq.count()
        if total_phone_customers:
            _returning_phones_sq = (
                Order.objects
                .filter(customer_phone__in=phones_sq, created_at__lt=since)
                .values("customer_phone")
                .distinct()
            )
            returning_count = _returning_phones_sq.count()
            return_rate_pct = round(returning_count / total_phone_customers * 100, 1)
            # B2: revenue split — what share of period revenue comes from regulars?
            _nvr = revenue_qs.exclude(customer_phone="").aggregate(
                ret_rev=Sum("total", filter=Q(customer_phone__in=_returning_phones_sq)),
                ret_cnt=Count("id", filter=Q(customer_phone__in=_returning_phones_sq)),
            )
            _ret_rev = float(_nvr["ret_rev"] or 0)
            _ret_cnt = int(_nvr["ret_cnt"] or 0)
            new_vs_returning = {
                "returning_revenue": round(_ret_rev, 2),
                "new_revenue": round(total_revenue - _ret_rev, 2),
                "returning_orders": _ret_cnt,
                "new_orders": order_count - _ret_cnt,
                "returning_revenue_pct": round(_ret_rev / total_revenue * 100, 1) if total_revenue else None,
                "new_revenue_pct": round((total_revenue - _ret_rev) / total_revenue * 100, 1) if total_revenue else None,
            }
        else:
            returning_count = 0
            return_rate_pct = None  # null = insufficient data to compute
            new_vs_returning = None

        return Response(
            {
                "categories_count": categories_count,
                "dishes_count": dishes_count,
                "low_stock": low_stock,
                "analytics_summary": {
                    "days": days,
                    "since": since.isoformat(),
                    "total_events": analytics_qs.count(),
                    "counts": counts,
                    "top_categories": top_categories,
                    "top_dishes": top_dishes,
                    "interaction_rate_pct": interaction_rate,
                    "prev_counts": _prev_counts,
                    "prev_interaction_rate_pct": _prev_interaction_rate,
                    "funnel": {
                        "menu_views": menu_views,
                        "cart_views": cart_views,
                        "order_intents": order_actions,
                        "orders_placed": order_count,
                        "cart_rate_pct": round(cart_views / menu_views * 100, 1) if menu_views else None,
                        "intent_rate_pct": round(order_actions / cart_views * 100, 1) if cart_views else None,
                        "completion_rate_pct": round(order_count / order_actions * 100, 1) if order_actions else None,
                        "overall_rate_pct": round(order_count / menu_views * 100, 1) if menu_views else None,
                    },
                },
                "upgrade_meta": {
                    "current_tier_code": external_plan_code(_current_code),
                    "current_product_code": product_code_for_plan(_current_code),
                    "approvals_held_proration": False,
                    "current_tier_name": plan_display_name(
                        getattr(current_plan, "code", ""),
                        fallback=getattr(current_plan, "name", ""),
                    ),
                    "has_pending_request": pending_exists,
                },
                "upgrade_targets": upgrade_targets,
                "upgrade_requests": upgrade_requests,
                "revenue_summary": {
                    "days": days,
                    "currency": dashboard_currency,
                    "total_revenue": total_revenue,
                    "order_count": order_count,
                    "avg_order_value": avg_order_value,
                    "wallet_revenue": wallet_revenue,
                    "cash_revenue": cash_revenue,
                    "prev_period": prev_period,
                    "daily": daily_revenue,
                    "peak_hours": {
                        "by_hour": orders_by_hour,
                        "by_weekday": orders_by_weekday,
                        "by_day_hour": orders_by_day_hour,
                    },
                    "popular_dishes": popular_dishes,
                    "customer_return": {
                        "total_customers": total_phone_customers,
                        "returning_customers": returning_count,
                        "return_rate_pct": return_rate_pct,
                    },
                    "new_vs_returning": new_vs_returning,
                    "marketplace": marketplace_stats,
                    "fulfillment_breakdown": fulfillment_breakdown,
                    "loyalty_promo": loyalty_promo,
                    "payment_split": payment_split,
                    "today_payment_split": today_payment_split,
                    # P0 truth: FE hides wallet-collected while the licence
                    # rail is OFF; explicit flag, fail-closed on absence.
                    "wallet_real_money_enabled": _wallet_real_money_enabled(),
                    "top_items_by_revenue": top_items_by_revenue,
                    "food_cost": food_cost,
                    "statement": statement,
                },
                "today_reservations": today_reservations,
                "today_new_reservations": today_new_reservations,
            }
        )


class AdminTenantLiveOrdersView(APIView):
    """GET /api/admin/tenants/<tenant_id>/live-orders/

    Read-only support view: returns a tenant's active (non-terminal) order queue so
    platform support staff can assist without a phone call.

    Security contract (OPS-5 F):
    - IsPlatformAdmin permission ONLY — no tenant-role user can reach this endpoint.
    - Every access is audit-logged (action=tenant_live_orders_viewed) with the actor,
      tenant, and IP, so cross-tenant reads are fully traceable.
    - No stack traces or credentials in the response body.
    - Returns only the same fields the existing OwnerOrderListView hot path uses
      (order_number, status, order_type, total, created_at, customer_phone).

    This is an intentional cross-tenant read; the permission gate + audit log are the
    mandatory controls per the multi-tenant security rules.
    """

    permission_classes = [IsPlatformAdmin]

    _ACTIVE_STATUSES = [
        "scheduled",
        "pending",
        "confirmed",
        "preparing",
        "ready",
        "out_for_delivery",
    ]

    def get(self, request, tenant_id):
        with schema_context(get_public_schema_name()):
            tenant = get_object_or_404(
                Tenant.objects.only("id", "slug", "schema_name"), pk=tenant_id
            )
            if getattr(tenant, "schema_name", "") == get_public_schema_name():
                return Response(
                    {"detail": "Public tenant does not have a live order queue."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # Cross-tenant read: switch into that tenant's schema to query orders.
        # SECURITY (OPS-5): the audit log is a MANDATORY control for this
        # cross-tenant read.  We wrap the read + audit write in a single
        # atomic transaction so that if AdminAuditLog.objects.create() fails
        # for any reason the transaction rolls back, the response is never
        # returned, and a 500 propagates to the caller.  We do NOT swallow
        # the audit exception here — log_admin_action's try/except is
        # intentionally bypassed by calling AdminAuditLog.objects.create()
        # directly inside the transaction.
        with transaction.atomic():
            with schema_context(tenant.schema_name):
                from menu.models import Order as _Order
                # A2-46: active_order_count was len(results), so past the 200 cap
                # the count underreported too. One cheap COUNT gives the true total.
                total_active = _Order.objects.filter(status__in=self._ACTIVE_STATUSES).count()
                orders = list(
                    _Order.objects.filter(status__in=self._ACTIVE_STATUSES)
                    .select_related("customer")
                    .order_by("-created_at")[:200]
                )
                results = [
                    {
                        "order_number": o.order_number,
                        "status": o.status,
                        # The Order field is `fulfillment_type` (pickup/delivery/table); there is
                        # no `order_type` attribute, so `getattr(o, "order_type", "")` always fell
                        # back to "" and the admin live-orders modal showed a blank type. Keep the
                        # response KEY `order_type` (the frontend reads that), source it from the
                        # real field.
                        "order_type": getattr(o, "fulfillment_type", ""),
                        "total": str(o.total),
                        "currency": o.currency,
                        "created_at": o.created_at.isoformat() if o.created_at else None,
                        # PII: phone is already visible in the admin console customer list
                        "customer_phone": getattr(o, "customer_phone", "") or "",
                    }
                    for o in orders
                ]

            # Audit row written in the PUBLIC schema (AdminAuditLog is a shared
            # model).  If this INSERT fails the whole atomic block rolls back —
            # no cross-tenant data is returned without a corresponding audit row.
            from sales.audit import get_request_ip
            AdminAuditLog.objects.create(
                action=AdminAuditLog.Actions.TENANT_LIVE_ORDERS_VIEWED,
                actor=request.user,
                tenant=tenant,
                target_repr=f"tenant:{tenant.slug}",
                ip_address=get_request_ip(request),
                metadata={"order_count": len(results)},
            )

        return Response(
            {
                "tenant_id": tenant.id,
                "tenant_slug": tenant.slug,
                "active_order_count": total_active,
                "capped": total_active > len(results),
                "limit": 200,
                "results": results,
            }
        )


class AdminTierUpgradeRequestListView(APIView):
    permission_classes = [IsPlatformAdmin]

    def get(self, request):
        # Next95 B (next94 residual): garbage ?status= was
        # stripped/lowered and filtered silently to an empty
        # list. Exact enum text only, refused before any
        # query; absent/empty keeps the unfiltered list.
        status_filter = request.query_params.get("status")
        if status_filter and status_filter not in (
                "pending", "approved", "rejected", "canceled"):
            return Response({"detail": "Invalid status filter."}, status=status.HTTP_400_BAD_REQUEST)
        with schema_context(get_public_schema_name()):
            rows = TierUpgradeRequest.objects.select_related(
                "tenant",
                "requester",
                "approved_by",
                "current_plan",
                "target_plan",
            ).order_by("-requested_at")
            if status_filter:
                rows = rows.filter(status=status_filter)
            rows = list(rows[:200])
            # Materialise catch-up arrears for pending rows so each
            # serialized proration_quote is the exact approval total.
            from .billing import sync_tenant_billing as _sync_billing

            _synced = set()
            for _row in rows:
                if (
                    _row.status == TierUpgradeRequest.Status.PENDING
                    and _row.tenant_id not in _synced
                ):
                    _synced.add(_row.tenant_id)
                    try:
                        _sync_billing(_row.tenant)
                    except Exception:
                        logger.exception(
                            "admin upgrade list: billing sync failed tenant_id=%s",
                            _row.tenant_id,
                        )
            data = TierUpgradeRequestSerializer(rows, many=True).data
        return Response(data)


class AdminTierUpgradeRequestDecisionView(APIView):
    permission_classes = [IsPlatformAdmin]

    def put(self, request, request_id):
        serializer = TierUpgradeDecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        decision = serializer.validated_data["decision"]
        admin_note = serializer.validated_data.get("admin_note", "")
        payment_reference = serializer.validated_data.get("payment_reference", "")
        invoice_amount = serializer.validated_data.get("invoice_amount")
        invoice_currency = serializer.validated_data.get("invoice_currency", "")

        try:
            result = decide_tier_upgrade_request(
                request_id=request_id,
                decision=decision,
                actor=request.user,
                admin_note=admin_note,
                payment_reference=payment_reference,
                invoice_amount=invoice_amount,
                invoice_currency=invoice_currency,
            )
        except TierUpgradeRequest.DoesNotExist:
            return Response({"detail": "Upgrade request not found."}, status=status.HTTP_404_NOT_FOUND)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        action = (
            AdminAuditLog.Actions.TIER_UPGRADE_APPROVED
            if decision == "approve"
            else AdminAuditLog.Actions.TIER_UPGRADE_REJECTED
        )
        log_admin_action(
            action=action,
            request=request,
            actor=request.user,
            tenant=result.tenant,
            target_repr=f"tier-upgrade-request:{result.upgrade_request.id}",
            metadata={
                "decision": decision,
                "previous_plan": getattr(result.previous_plan, "code", ""),
                "new_plan": getattr(result.new_plan, "code", ""),
                "payment_reference": (payment_reference or "").strip(),
                "prorated_amount": (
                    str(result.prorated_amount)
                    if getattr(result, "prorated_amount", None) is not None else None
                ),
                "period_end": (
                    result.period_end.isoformat()
                    if getattr(result, "period_end", None) else None
                ),
            },
        )
        return Response(
            {
                "detail": (
                    f"Tenant upgraded to {result.new_plan.name}."
                    if decision == "approve"
                    else "Upgrade request rejected."
                ),
                "request": TierUpgradeRequestSerializer(result.upgrade_request).data,
            },
            status=status.HTTP_200_OK,
        )


class PublicReservationManageView(APIView):
    """GET/POST /api/reservations/manage/<token>/ — a customer views or cancels their
    OWN reservation via the unguessable token emailed at booking time (no account needed).

    Policy: cancellable any time before the slot, while the booking is still active
    (new / contacted / confirmed). Idempotent; the token is the only credential.
    """

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [PublicLeadThrottle]

    _ACTIVE = (Lead.Status.NEW, Lead.Status.CONTACTED, Lead.Status.WON)

    def _lead(self, token):
        return (
            Lead.objects.select_related("tenant")
            .filter(cancel_token_hash=Lead.hash_cancel_token(token), source__in=RESERVATION_SOURCES, archived_at__isnull=True)
            .first()
        )

    def _serialize(self, lead):
        is_past = bool(lead.booked_for and lead.booked_for < timezone.now())
        return {
            "restaurant": (getattr(lead.tenant, "name", "") if lead.tenant else ""),
            "name": lead.name or "",
            "booked_for": lead.booked_for.isoformat() if lead.booked_for else None,
            "party_size": lead.party_size,
            "status": lead.status,
            "cancelled": lead.status in (Lead.Status.LOST, Lead.Status.NO_SHOW),
            "is_past": is_past,
            "can_cancel": (lead.status in self._ACTIVE) and not is_past,
        }

    def get(self, request, token, *args, **kwargs):
        lead = self._lead(token)
        if lead is None:
            return Response({"detail": "Reservation not found.", "code": "not_found"},
                            status=status.HTTP_404_NOT_FOUND)
        return Response(self._serialize(lead))

    def post(self, request, token, *args, **kwargs):
        from django.db import transaction as _txn

        with _txn.atomic():
            lead = (
                Lead.objects.select_for_update().select_related("tenant")
                .filter(cancel_token_hash=Lead.hash_cancel_token(token), source__in=RESERVATION_SOURCES, archived_at__isnull=True)
                .first()
            )
            if lead is None:
                return Response({"detail": "Reservation not found.", "code": "not_found"},
                                status=status.HTTP_404_NOT_FOUND)
            # Idempotent: already cancelled / no-show → just report current state.
            if lead.status in (Lead.Status.LOST, Lead.Status.NO_SHOW):
                return Response(self._serialize(lead))
            if lead.status not in self._ACTIVE:
                return Response({"detail": "This reservation can't be cancelled.", "code": "not_cancellable"},
                                status=status.HTTP_409_CONFLICT)
            if lead.booked_for and lead.booked_for < timezone.now():
                return Response({"detail": "This reservation time has already passed — please call the restaurant.",
                                 "code": "too_late"}, status=status.HTTP_409_CONFLICT)
            prev = lead.status
            lead.status = Lead.Status.LOST
            lead.save(update_fields=["status", "updated_at"])
            _tenant = lead.tenant
            try:
                from .models import ReservationTimelineEvent
                ReservationTimelineEvent.objects.create(
                    lead=lead, tenant=_tenant,
                    action=ReservationTimelineEvent.Actions.STATUS_CHANGE,
                    previous_status=prev, new_status=lead.status,
                    note="Cancelled by the customer via the self-service link.",
                )
            except Exception:  # noqa: BLE001
                pass

        # Tell the restaurant the table is free again (best-effort, post-commit).
        try:
            if _tenant is not None:
                from accounts.tasks import enqueue, web_push_tenant
                enqueue(
                    web_push_tenant, _tenant.schema_name, "Reservation cancelled",
                    f"{lead.name or 'A guest'} cancelled their booking.", "/owner/reservations",
                )
        except Exception:  # noqa: BLE001
            pass
        return Response(self._serialize(lead))


class PublicPlanPricingView(APIView):
    """
    GET /api/public/plans/

    Returns pricing data for displayable plans — no authentication required.
    Used by the marketing page (Home.vue) to show live prices set by the owner
    in the Django admin.

    Displayable = active OR carrying a price. The three products are
    menu + WhatsApp 99 MAD/mo (internal code "starter"), online ordering
    149 MAD/mo ("growth", decided-for-start 19 Dec 2026) and full POS
    249 MAD/mo ("pro"): a priced-but-inactive tier must still show its
    price on the landing instead of "Price TBD", badged Soon with a
    disabled CTA. Sellable = active AND priced (P0-3): is_sellable /
    not_sellable_reason carry that rule so no surface invents its own.
    To hide a tier entirely, clear its price AND deactivate it (the row
    then drops out and the UI treats the tier as not sellable).
    price_status comes from tenancy.tiering PRODUCTS (single source
    of truth), never hardcoded here.

    Codes are EXTERNAL (starter -> basic, tenancy.tiering): returning the
    raw internal code was the plan-code mismatch that made every landing
    card fall back to "Price TBD" (16 Dec completeness hunt P0-2).
    """
    permission_classes = [AllowAny]
    throttle_classes = []

    def get(self, request):
        from sales.billing import TRIAL_DAYS, grace_days as _grace_days_fn

        def _trial_days():
            return TRIAL_DAYS

        def _grace_days():
            return _grace_days_fn()

        _rows = (
            Plan.objects.filter(Q(is_active=True) | Q(price_monthly__isnull=False))
            .order_by("id")
            .values("code", "price_monthly", "currency", "billing_period", "is_active")
        )
        # One row per canonical tier (21 Dec next3 A): alias rows
        # (basic/menu_whatsapp) emitted duplicate external codes and
        # the landing map kept whichever came last. Prefer the
        # canonical-code row, then a sellable row.
        _by_canonical = {}
        for _row in _rows:
            _canon = canonical_plan_code(_row["code"])
            _existing = _by_canonical.get(_canon)
            if _existing is None:
                _by_canonical[_canon] = _row
            elif _row["code"] == _canon and _existing["code"] != _canon:
                _by_canonical[_canon] = _row
            elif (
                _existing["code"] != _canon
                and plan_not_sellable_reason(_existing) is not None
                and plan_not_sellable_reason(_row) is None
            ):
                _by_canonical[_canon] = _row
        plans = list(_by_canonical.values())
        response = Response([
            {
                "code": external_plan_code(p["code"]),
                "price_monthly": str(p["price_monthly"]) if p["price_monthly"] is not None else None,
                "currency": p["currency"] or "MAD",
                "billing_period": p["billing_period"] or "monthly",
                "is_active": bool(p["is_active"]),
                "is_sellable": plan_not_sellable_reason(p) is None,
                "not_sellable_reason": plan_not_sellable_reason(p),
                "product_code": product_code_for_plan(p["code"]),
                "price_status": PRODUCTS.get(
                    product_code_for_plan(p["code"]), {}
                ).get("price_status", "decided"),
                # Newwork23 B: trial/grace lengths are server truth
                # (TRIAL_DAYS env 1..90); the signup page hardcoded
                # 14/7 and would lie the day the env changes.
                "trial_days": _trial_days(),
                "grace_days": _grace_days(),
            }
            for p in plans
        ])
        # AllowAny, no query params / auth-varying body — plan pricing only changes
        # when the owner edits it in the Django admin, so a short public cache is
        # safe for this marketing-page endpoint.
        response["Cache-Control"] = "public, max-age=300, stale-while-revalidate=600"
        return response
