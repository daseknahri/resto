import re
from decimal import Decimal
from urllib.parse import urlparse

from django.core.exceptions import DisallowedHost
from rest_framework import serializers
from rest_framework.exceptions import ErrorDetail
from django.utils import timezone

from config.drf_fields import (
    QuantizedMoneyField,
    StrictCharField,
    StrictModelSerializer,
)

from .models import Plan, Profile, Tenant
from .tiering import external_plan_code, plan_display_name, plan_entitlements

SUPPORTED_PROFILE_LANGUAGES = {"en", "fr", "ar"}
_LOCALE_RE = re.compile(r"^[a-z]{2}(?:-[a-z]{2})?$")
# Next75 A fresh: \d matches every Unicode decimal digit, so a
# business-hours time like "0<arabic-9>:00" passed the HH:MM
# door and was stored as-is -- while tenancy.openstate compares
# stored times lexicographically against ASCII "%H:%M", so the
# respelled window never opens. ASCII digits only.
_TIME_RE = re.compile(r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
_BUSINESS_HOURS_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


# Next122 A fresh (next121 residual): the sales/tenancy-api
# text belts refuse C0/DEL/C1 + invisible bidi/format
# controls, but the tenancy serializer text lanes never
# had that belt -- profile free text, i18n maps, tags and
# plan text stored them verbatim, spoofing the public
# menu / printed facture identity. They refuse like the
# sales belts; multiline text keeps newline/tab, and
# ZWNJ/ZWJ + LRM/RLM/ALM script marks stay allowed.
def _bad_text(value, multiline=False):
    if not isinstance(value, str):
        return False
    for _c in value:
        if multiline and _c in "\n\t":
            continue
        if (ord(_c) < 32 or 127 <= ord(_c) <= 159
                or ord(_c) == 0x200b
                or 0x2028 <= ord(_c) <= 0x202e
                or 0x2060 <= ord(_c) <= 0x2069
                or ord(_c) == 0xfeff):
            return True
    return False


def _refuse_bad_text_fields(data, single=(), multiline=()):
    if not isinstance(data, dict):
        return
    for _field in single:
        if _bad_text(data.get(_field)):
            raise serializers.ValidationError(
                {_field: f"{_field} must be plain text."})
    for _field in multiline:
        if _bad_text(data.get(_field), multiline=True):
            raise serializers.ValidationError(
                {_field: f"{_field} must be plain text."})


def _normalize_local_media_url(value: str, request) -> str:
    raw = str(value or "").strip()
    if not raw or request is None:
        return raw

    parsed = urlparse(raw)
    try:
        request_host = str(getattr(request, "get_host", lambda: "")() or "").strip().lower()
    except DisallowedHost:
        request_host = str(getattr(request, "META", {}).get("HTTP_HOST", "") or "").strip().lower()
    if not request_host:
        return raw

    if parsed.scheme and parsed.netloc:
        parsed_host = parsed.netloc.strip().lower()
        host_only = request_host.split(":")[0]
        is_local_host = host_only in ("localhost", "127.0.0.1", "::1") or host_only.endswith(".localhost")
        if parsed.scheme == "http" and parsed_host == request_host and parsed.path.startswith("/media/") and not is_local_host:
            return f"https://{request_host}{parsed.path}{f'?{parsed.query}' if parsed.query else ''}"
        return raw

    if raw.startswith("/media/"):
        scheme = "https" if request.is_secure() else "http"
        return f"{scheme}://{request_host}{raw}"

    return raw


class PlanSerializer(StrictModelSerializer):
    # Next96 A (next95 residual): price_monthly went through
    # stock DRF DecimalField respelling (1_0, 1e1,
    # Arabic-Indic digits stored a price never typed plain).
    price_monthly = QuantizedMoneyField(
        max_digits=10, decimal_places=2, required=False,
        allow_null=True, default=None)
    tier_code = serializers.SerializerMethodField()
    tier_name = serializers.SerializerMethodField()

    class Meta:
        model = Plan
        fields = [
            "code",
            "name",
            "tier_code",
            "tier_name",
            "can_checkout",
            "can_whatsapp_order",
            "max_languages",
            "is_active",
            "price_monthly",
            "currency",
            "billing_period",
        ]

    # Next85 A fresh (next84 residual): Plan capability flags
    # went through DRF BooleanField coercion, so "false"/0/1
    # respelled can_checkout/can_whatsapp_order/is_active on a
    # string never typed as a boolean (profile/menu booleans
    # already require a real boolean). Real booleans only;
    # absent (partial PATCH) unchanged.
    _STRICT_BOOL_FIELDS = (
        "can_checkout", "can_whatsapp_order", "is_active")

    def to_internal_value(self, data):
        if isinstance(data, dict):
            for _field in self._STRICT_BOOL_FIELDS:
                if _field in data and not isinstance(
                        data.get(_field), bool):
                    raise serializers.ValidationError(
                        {_field: f"{_field} must be a boolean."})
            _refuse_bad_text_fields(data, single=(
                "code", "name", "currency", "billing_period"))
        return super().to_internal_value(data)

    def get_tier_code(self, obj):
        return external_plan_code(getattr(obj, "code", ""))

    def get_tier_name(self, obj):
        return plan_display_name(getattr(obj, "code", ""), fallback=getattr(obj, "name", ""))


class LocalizedProfileContentMixin:
    def _force_locale_enabled(self) -> bool:
        request = self.context.get("request")
        if request is None:
            return False
        query_params = getattr(request, "query_params", None)
        if query_params is None:
            query_params = getattr(request, "GET", {})
        raw = str(query_params.get("force_locale", "") or "").strip().lower()
        return raw in {"1", "true", "yes", "on"}

    def _tenant_max_languages(self) -> int:
        request = self.context.get("request")
        tenant = getattr(request, "tenant", None) if request is not None else None
        plan = getattr(tenant, "plan", None) if tenant is not None else None
        from tenancy.tiering import plan_limit

        return max(1, plan_limit(getattr(plan, "max_languages", 1), 1))

    def _normalize_locale(self, value) -> str:
        cleaned = str(value or "").strip().lower().replace("_", "-")
        if not cleaned:
            return ""
        primary = cleaned.split("-", 1)[0]
        if primary not in SUPPORTED_PROFILE_LANGUAGES:
            return ""
        if _LOCALE_RE.match(cleaned):
            return cleaned
        return primary

    def _validate_i18n_map(self, value, *, field_label: str, max_length: int,
                           multiline=False):
        if value in (None, ""):
            return {}
        if not isinstance(value, dict):
            raise serializers.ValidationError(f"{field_label} translations must be a JSON object.", code="i18n_map_invalid")

        cleaned = {}
        for raw_locale, raw_text in value.items():
            locale = self._normalize_locale(raw_locale)
            if not locale:
                raise serializers.ValidationError(
                    f"{field_label} translation locale must be like 'en', 'fr', or 'ar'.",
                    code="i18n_map_invalid",
                )
            # Next57 A fresh: a non-string translation str()-coerced
            # ("['x']" / "True" / "123" stored as the translated
            # text) and duplicate normalised locales overwrote --
            # the settings-import lane refused both (next40/next47),
            # the profile lane did not. Blank/None still drops.
            if raw_text is not None and not isinstance(raw_text, str):
                raise serializers.ValidationError(
                    f"{field_label} translation for '{locale}' must be text.",
                    code="i18n_map_invalid",
                )
            if _bad_text(raw_text, multiline=multiline):
                raise serializers.ValidationError(
                    f"{field_label} translation for '{locale}' must be plain text.",
                    code="i18n_map_invalid",
                )
            text = (raw_text or "").strip()
            if not text:
                continue
            if locale in cleaned:
                raise serializers.ValidationError(
                    f"{field_label} has duplicate locale '{locale}'.",
                    code="i18n_map_invalid",
                )
            if len(text) > max_length:
                raise serializers.ValidationError(
                    f"{field_label} translation for '{locale}' must be {max_length} characters or fewer.",
                    code="i18n_map_invalid",
                )
            cleaned[locale] = text

        max_languages = self._tenant_max_languages()
        if len(cleaned) > max_languages:
            raise serializers.ValidationError(
                f"Current plan supports up to {max_languages} translated language entries for {field_label}.",
                code="i18n_map_invalid",
            )
        return cleaned

    def _request_locale(self) -> str:
        request = self.context.get("request")
        if request is None:
            return ""

        user = getattr(request, "user", None)
        if (
            user is not None
            and getattr(user, "is_authenticated", False)
            and not self._force_locale_enabled()
        ):
            # Keep owner/admin editing payloads in canonical base fields.
            return ""

        query_params = getattr(request, "query_params", None)
        if query_params is None:
            query_params = getattr(request, "GET", {})

        query_locale = self._normalize_locale(query_params.get("lang", ""))
        if query_locale:
            return query_locale

        header = ""
        if hasattr(request, "headers"):
            header = str(request.headers.get("Accept-Language", "") or "")
        if not header:
            header = str(request.META.get("HTTP_ACCEPT_LANGUAGE", "") or "")

        for raw_part in header.split(","):
            token = raw_part.split(";", 1)[0].strip()
            candidate = self._normalize_locale(token)
            if candidate:
                return candidate
        return ""

    def _localized_text(self, base_value: str, translations):
        base = str(base_value or "")
        if not isinstance(translations, dict) or not translations:
            return base

        locale = self._request_locale()
        candidates = []
        if locale:
            candidates.append(locale)
            if "-" in locale:
                candidates.append(locale.split("-", 1)[0])

        for candidate in candidates:
            resolved = str(translations.get(candidate, "") or "").strip()
            if resolved:
                return resolved

        if base.strip():
            return base

        for key in sorted(translations.keys()):
            resolved = str(translations.get(key, "") or "").strip()
            if resolved:
                return resolved
        return base


def _get_publish_warnings(profile_instance) -> list:
    """Return a list of non-blocking publish readiness warnings for the given
    Profile instance.  Extracted so the logic is unit-testable without the full
    DRF serializer machinery.

    Currently flagged:
    - zero_price_dishes: published dishes whose price is 0.  Free items are
      intentional in some business models (e.g. water, bread) so this is
      deliberately a warning, not an error.
    """
    warnings = []
    if not getattr(profile_instance, "is_menu_published", False):
        return warnings
    # Delivery on but pricing never set (fresh-profile defaults): checkout
    # would charge 0 and the WhatsApp handoff now says "fee to confirm".
    # Flag it until the admin (full POS) or owner (menu-only) sets a fee,
    # or delivery is switched off.
    try:
        from .delivery_pricing import delivery_pricing_configured
        if getattr(profile_instance, "delivery_enabled", False) and not delivery_pricing_configured(profile_instance):
            warnings.append({
                "code": "delivery_fee_unconfigured",
                "message": (
                    "Delivery is enabled but no delivery fee is set, so orders "
                    "would be charged 0 for delivery. Set a delivery fee or "
                    "disable delivery."
                ),
            })
    except Exception:
        pass
    try:
        from .product1 import delivery_activation_error, own_rider_declared
        if getattr(profile_instance, "delivery_enabled", False):
            if delivery_activation_error(profile_instance):
                warnings.append({
                    "code": "delivery_rider_required",
                    "message": (
                        "Delivery is on but nobody is declared to carry it. "
                        "Add your own delivery rider, or ask the platform to "
                        "enrol you with its signed riders."
                    ),
                })
            elif (getattr(profile_instance, "delivery_provider", "") == "own"
                    and not own_rider_declared(profile_instance)):
                warnings.append({
                    "code": "own_rider_details_missing",
                    "message": "Add your delivery rider's name and phone so confirmed orders can be sent to them.",
                })
    except Exception:
        pass
    try:
        from menu.models import Dish as _Dish
        zero_price_count = _Dish.objects.filter(
            is_published=True,
            category__is_published=True,
            price=0,
        ).count()
        if zero_price_count > 0:
            warnings.append({
                "code": "zero_price_dishes",
                "count": zero_price_count,
                "message": (
                    f"{zero_price_count} published dish"
                    f"{'es have' if zero_price_count != 1 else ' has'} "
                    "a price of 0. Free items are allowed but verify this is intentional."
                ),
            })
    except Exception:
        pass
    return warnings


def _autolist_on_publish(*, is_published_now, was_published, owner_set_directory,
                         already_listed, city, lat, lng, menu_only=False):
    """Flywheel auto-list: True iff a FRESH menu-publish should auto-enable directory_opt_in.

    "Auto-list on publish" (owner-approved marketplace default): the first time a menu goes
    live, opt the business into the public marketplace by default — but only when
      * this is a real unpublished→published transition,
      * the owner did NOT set the directory flag in this same update (explicit opt-out honored),
      * it isn't already listed, and
      * the profile has the data a listing needs (city + valid coords, mirroring validate()).
    A profile missing city/coords is left unlisted rather than creating a broken marketplace card;
    the owner can list it later once the data is complete. Pure function so it unit-tests without
    a DB.
    """
    # Menu-only tenants are excluded from the marketplace by product
    # definition — never auto-list them (the sitemap mirrors this).
    if menu_only:
        return False
    if not (is_published_now and not was_published):
        return False
    if owner_set_directory or already_listed:
        return False
    from .delivery_pricing import valid_coord
    return bool(str(city or "").strip()) and valid_coord(lat, lng)


class ProfileSerializer(LocalizedProfileContentMixin, StrictModelSerializer):
    published_at = serializers.DateTimeField(read_only=True)
    is_open_now = serializers.SerializerMethodField()
    capabilities = serializers.SerializerMethodField()
    # Pre-order prep ETA range ("Ready in ~X–Y min") surfaced on the menu header
    # and at checkout. Read-only derived fields; the kitchen-prep portion only —
    # the FE adds the delivery travel leg. See menu/prep_eta.py for the source.
    prep_eta_min = serializers.SerializerMethodField()
    prep_eta_max = serializers.SerializerMethodField()
    # Explicit CharField (not the model ChoiceField): legacy template values
    # "grid"/"list" must reach validate_menu_card_layout for normalisation
    # instead of failing choice validation on every whole-profile save.
    menu_card_layout = StrictCharField(required=False, allow_blank=True, max_length=10)
    # Next96 A (next95 residual): the writable profile
    # decimal lanes (owner settings / settings-import) went
    # through stock DRF DecimalField respelling. Plain exact
    # 2dp only; defaults mirror the model. Read-only pricing
    # lanes above stay read-only.
    delivery_fee = QuantizedMoneyField(
        max_digits=8, decimal_places=2, required=False,
        default=Decimal("0"))
    delivery_minimum_order = QuantizedMoneyField(
        max_digits=8, decimal_places=2, required=False,
        default=Decimal("0"))
    cod_max_total = QuantizedMoneyField(
        max_digits=10, decimal_places=2, required=False,
        default=Decimal("1000.00"))
    guest_cod_max_total = QuantizedMoneyField(
        max_digits=10, decimal_places=2, required=False,
        default=Decimal("300.00"))
    vat_rate = QuantizedMoneyField(
        max_digits=5, decimal_places=2, required=False,
        default=Decimal("0"))
    daily_revenue_goal = QuantizedMoneyField(
        max_digits=10, decimal_places=2, required=False,
        allow_null=True, default=None)

    class Meta:
        model = Profile
        fields = [
            "business_type",
            "capabilities",
            "menu_only_mode",
            "tagline",
            "tagline_i18n",
            "description",
            "description_i18n",
            "business_hours",
            "business_hours_i18n",
            "business_hours_schedule",
            "phone",
            "whatsapp",
            "address",
            "address_i18n",
            "google_maps_url",
            "reservation_url",
            "facebook_url",
            "instagram_url",
            "tiktok_url",
            "primary_color",
            "secondary_color",
            "language",
            "logo_url",
            "hero_url",
            "delivery_enabled",
            "delivery_provider",
            "own_rider_name",
            "own_rider_phone",
            "account_required_pickup_delivery",
            "delivery_fee",
            "delivery_base_fee",
            "delivery_per_km",
            "delivery_free_over",
            "delivery_radius_km",
            "delivery_minimum_order",
            "delivery_zone_description",
            "delivery_commission_pct",
            "platform_delivery_enabled",
            "cod_enabled",
            "cod_min_paid_orders",
            "cod_max_total",
            "cod_max_orders_per_customer_per_day",
            "guest_cod_enabled",
            "guest_cod_max_total",
            "guest_cod_max_orders_per_phone_per_day",
            "guest_cod_max_orders_per_ip_per_hour",
            "guest_cod_duplicate_window_minutes",
            "guest_cod_no_show_block_threshold",
            "timezone",
            "receipt_message",
            "vat_rate",
            "vat_label",
            "legal_name",
            "ice",
            "rc_number",
            "if_number",
            "patente_number",
            "menu_theme",
            "sms_notifications_enabled",
            "auto_confirm_reservations",
            "auto_confirm_min_hours",
            "reservation_reminders_enabled",
            "max_covers_per_slot",
            "slot_duration_minutes",
            "menu_card_layout",
            "directory_opt_in",
            "cuisine_type",
            "city",
            "lat",
            "lng",
            "price_tier",
            "tags",
            "daily_revenue_goal",
            "is_open",
            "is_open_now",
            "is_menu_temporarily_disabled",
            "menu_disabled_note",
            "is_menu_published",
            "published_at",
            "auto_reset_availability",
            "winback_enabled",
            "winback_inactive_weeks",
            "winback_message",
            "service_day_cutover_hour",
            "referral_enabled",
            "referral_reward_points",
            "default_prep_minutes",
            "auto_accept_orders",
            "pending_sla_minutes",
            "pending_auto_cancel_minutes",
            "orders_paused_until",
            "busy_extra_minutes",
            "busy_extra_until",
            "prep_eta_min",
            "prep_eta_max",
        ]
        # Delivery PRICING is owner-editable when the owner carries their
        # own delivery (heavy37 C: P1 WhatsApp + P2/P3 own rider) - no
        # admin ever prices that. When platform riders carry it, pricing
        # is the platform network's and validate() reverts submitted
        # values to the admin-set ones (AdminTenantDeliveryView), so
        # whole-profile wizard PUTs stay safe. Platform enrollment +
        # commission stay admin-only read-only below.
        read_only_fields = [
            # Product-mode switch is platform-set (billing/product change),
            # owner-readable so the SPA can render the minimal surface.
            "menu_only_mode",
            "delivery_commission_pct",
            "platform_delivery_enabled",
        ]

    # Next84 A fresh (next83 residual): the writable profile
    # booleans -- the owner settings / settings-import surface --
    # went through DRF BooleanField coercion, so "false"/"true"/
    # 0/1/"0"/"1" respelled the toggle (an import could silently
    # publish/close/enable COD on a string never typed as a
    # boolean; sales/HappyHour booleans already require a real
    # boolean). Real booleans only; absent (partial PATCH)
    # unchanged.
    _STRICT_BOOL_FIELDS = (
        "delivery_enabled", "account_required_pickup_delivery",
        "cod_enabled", "guest_cod_enabled",
        "sms_notifications_enabled", "auto_confirm_reservations",
        "reservation_reminders_enabled", "directory_opt_in",
        "is_open", "is_menu_temporarily_disabled",
        "is_menu_published", "auto_reset_availability",
        "winback_enabled", "referral_enabled",
        "auto_accept_orders",
    )

    def to_internal_value(self, data):
        if isinstance(data, dict):
            for _field in self._STRICT_BOOL_FIELDS:
                if _field in data and not isinstance(
                        data.get(_field), bool):
                    raise serializers.ValidationError(
                        {_field: f"{_field} must be a boolean."})
            _refuse_bad_text_fields(
                data,
                single=(
                    "business_type", "tagline", "phone",
                    "whatsapp", "address", "google_maps_url",
                    "reservation_url", "facebook_url",
                    "instagram_url", "tiktok_url",
                    "primary_color", "secondary_color",
                    "language", "logo_url", "hero_url",
                    "delivery_provider", "own_rider_name",
                    "own_rider_phone", "timezone",
                    "receipt_message", "vat_label",
                    "legal_name", "ice", "rc_number",
                    "if_number", "patente_number", "menu_theme",
                    "menu_card_layout", "cuisine_type", "city",
                    "menu_disabled_note"),
                multiline=("description", "business_hours",
                           "winback_message"))
            # Next85 C fresh (next84 residual): lat/lng had no
            # write-door validation -- 999 degrees, a bool, or a
            # respelled coordinate stored cleanly and only the
            # marketplace read belt kept it from sorting. Plain
            # finite in-range coordinates or null only; absent
            # (partial PATCH) unchanged.
            import math as _math
            from decimal import Decimal as _Decimal

            for _field, _limit in (("lat", 90.0), ("lng", 180.0)):
                if _field not in data:
                    continue
                _val = data.get(_field)
                if _val is None:
                    continue
                if isinstance(_val, bool) or not isinstance(
                        _val, (int, float, str, _Decimal)):
                    raise serializers.ValidationError(
                        {_field: f"{_field} must be a plain "
                                 f"coordinate."})
                if isinstance(_val, str):
                    _text = _val.strip()
                    _body = _text[1:] if _text[:1] in "+-" \
                        else _text
                    if not _text.isascii() \
                            or _body.count(".") > 1 \
                            or not _body.replace(
                                ".", "", 1).isdigit():
                        raise serializers.ValidationError(
                            {_field: f"{_field} must be a plain "
                                     f"coordinate."})
                    _val = _text
                try:
                    _num = float(_val)
                except (TypeError, ValueError, OverflowError):
                    raise serializers.ValidationError(
                        {_field: f"{_field} must be a plain "
                                 f"coordinate."})
                if not _math.isfinite(_num) \
                        or not (-_limit <= _num <= _limit):
                    raise serializers.ValidationError(
                        {_field: f"{_field} must be between "
                                 f"-{_limit:g} and {_limit:g}."})
            # Next86 C fresh (next85 residual): an explicit
            # half-pair (one coordinate set, the other null --
            # in the payload or against the stored instance)
            # stored cleanly and read as no-distance
            # everywhere. The effective pair must be both set
            # or both null when either key is written; a
            # single-key write with no instance to complete
            # the pair against is unchanged.
            if "lat" in data or "lng" in data:
                _known = ("lat" in data and "lng" in data) \
                    or self.instance is not None
                if _known:
                    _eff = {}
                    for _f in ("lat", "lng"):
                        if _f in data:
                            _eff[_f] = data.get(_f)
                        else:
                            _eff[_f] = getattr(
                                self.instance, _f, None)
                    if (_eff["lat"] is None) \
                            != (_eff["lng"] is None):
                        raise serializers.ValidationError(
                            {"lat": "lat and lng must be set "
                                    "together.",
                             "lng": "lat and lng must be set "
                                    "together."})
        return super().to_internal_value(data)

    def get_capabilities(self, obj) -> dict:
        """Restaurant-only capability flags derived from business_type."""
        return obj.capabilities

    def get_is_open_now(self, obj) -> bool:
        """Server-side open/closed evaluation: manual toggle + temp-disable +
        closure dates + schedule.

        The schedule-window rule (tenant-local weekday + [open, close) HH:MM) is the
        SINGLE source of truth in tenancy.openstate.schedule_open_now — shared with the
        marketplace listing card and the order-acceptance gate. The three callers differ
        ONLY in their extra guards: the listing card adds is_menu_temporarily_disabled;
        this menu-page serializer additionally checks ClosureDate (legitimately
        serializer-only — the public listing runs in the public schema and skips it).
        """
        if obj.is_open is False:
            return False
        # Temporary "kitchen paused" toggle — match the listing card so the customer
        # menu page agrees with the marketplace card on a temp-disabled restaurant.
        if getattr(obj, "is_menu_temporarily_disabled", False):
            return False
        # Evaluate in the restaurant's OWN timezone (was UTC — the bug: schedule
        # open/close strings AND the closure-date calendar day are tenant-local, not
        # server/UTC). Compute "now" once so the closure check and the window rule agree.
        from .openstate import closure_check_date, is_closure_date, schedule_open_now, tenant_local_now
        now_local = tenant_local_now(obj)
        schedule = getattr(obj, "business_hours_schedule", None)
        # R9-12: a closure date does NOT cut an in-flight overnight window — the
        # tail belongs to yesterday's entry, so check the closure status of the
        # date the current window started on (yesterday in the tail, else today).
        if is_closure_date(closure_check_date(schedule, now_local)):
            return False
        # None → no schedule configured → fall back to the manual is_open boolean.
        result = schedule_open_now(schedule, now_local)
        return bool(obj.is_open) if result is None else result

    def _prep_eta(self, obj):
        """Cache and return the (min, max) prep ETA range for this profile."""
        cached = getattr(self, "_prep_eta_cache", None)
        if cached is None:
            try:
                from menu.prep_eta import prep_eta_range
                cached = prep_eta_range(obj)
            except Exception:
                cached = (None, None)
            self._prep_eta_cache = cached
        return cached

    def get_prep_eta_min(self, obj):
        return self._prep_eta(obj)[0]

    def get_prep_eta_max(self, obj):
        return self._prep_eta(obj)[1]

    def _strict_profile_text(self, value, label, code):
        # Heavy39-D: a non-text value crashed .strip() on a direct
        # validator call (the CharField converts first on HTTP);
        # refuse cleanly like the fiscal/winback lanes next58-A
        # hardened, without touching those lanes.
        if value is None:
            return ""
        if not isinstance(value, str):
            raise serializers.ValidationError(
                f"{label} must be text.", code=code)
        return value.strip()

    def validate_phone(self, value):
        cleaned = self._strict_profile_text(
            value, "Phone number", "phone_invalid_chars")
        if not cleaned:
            return ""
        # Next54 A fresh: bare isdigit() accepts Arabic-Indic /
        # superscript digits -- such a phone stored fine, then
        # normalize_e164 refused it and the signup-phone claim
        # silently never landed. No maximum either, so a >15-digit
        # (past E.164) dead contact stored. ASCII, 6-15 digits.
        digits = "".join(ch for ch in cleaned
                         if ch.isascii() and ch.isdigit())
        if len(digits) < 6:
            raise serializers.ValidationError("Phone number looks too short.", code="phone_too_short")
        if len(digits) > 15:
            raise serializers.ValidationError("Phone number looks too long.", code="phone_too_long")
        if any(ch for ch in cleaned
               if not ((ch.isascii() and ch.isdigit())
                       or ch in "+-() ")):
            raise serializers.ValidationError("Phone can only contain digits and + - ( ) characters.", code="phone_invalid_chars")
        return cleaned

    def validate_whatsapp(self, value):
        cleaned = self._strict_profile_text(
            value, "WhatsApp number", "whatsapp_invalid_chars")
        if not cleaned:
            return ""
        if any(ch for ch in cleaned
               if not ((ch.isascii() and ch.isdigit())
                       or ch in "+-() ")):
            raise serializers.ValidationError("WhatsApp can only contain digits and + - ( ) characters.", code="whatsapp_invalid_chars")
        # The number must resolve to a wa.me link (same rule as the FE
        # contact link + order handoff): a bare national number with no
        # trunk 0 / country code ("612345678") or a short typo would
        # publish a menu whose every order link is dead — refuse it here,
        # where the owner can fix it, not at the customer's checkout.
        from accounts.phone import whatsapp_digits

        if not whatsapp_digits(cleaned):
            raise serializers.ValidationError(
                "WhatsApp number must include the country code or start "
                "with 0 (e.g. 0612345678 or +212612345678).",
                code="whatsapp_missing_country_code",
            )
        return cleaned

    def validate_own_rider_phone(self, value):
        # Next55 A carried: no validator here -- the activation
        # check only runs on a carrier transition with
        # provider=own, so with delivery off / platform provider
        # an Arabic-digit, bare-national or alphabetic rider
        # phone stored dead and was snapshotted onto orders.
        # Blank stays allowed; supplied must resolve like
        # whatsapp (ASCII + whatsapp_digits).
        cleaned = self._strict_profile_text(
            value, "Rider phone", "own_rider_phone_invalid_chars")
        if not cleaned:
            return ""
        if any(ch for ch in cleaned
               if not ((ch.isascii() and ch.isdigit())
                       or ch in "+-() ")):
            raise serializers.ValidationError(
                "Rider phone can only contain digits and + - ( ) "
                "characters.", code="own_rider_phone_invalid_chars")
        from accounts.phone import whatsapp_digits

        if not whatsapp_digits(cleaned):
            raise serializers.ValidationError(
                "Rider phone must include the country code or "
                "start with 0 (e.g. 0612345678 or "
                "+212612345678).",
                code="own_rider_phone_missing_country_code")
        return cleaned

    def _validate_color(self, value, label, example):
        # Heavy39-D: int(x, 16) accepts a sign, leading space and
        # the 0x prefix -- "#+12345", "# 12345" and "#0x1234" all
        # stored as the brand color and broke every CSS use; a
        # non-text value crashed .strip() direct-call.
        color = self._strict_profile_text(value, label, "color_invalid")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise serializers.ValidationError(
                f"{label} must be a hex value like {example}.",
                code="color_invalid")
        return color.upper()

    def validate_primary_color(self, value):
        return self._validate_color(value, "Primary color", "#0F766E")

    def validate_secondary_color(self, value):
        return self._validate_color(value, "Secondary color", "#F59E0B")

    def validate_menu_card_layout(self, value):
        # Starter templates used to write "grid"/"list" directly, which the
        # choices field then rejected on every whole-profile wizard save —
        # normalise those legacy values instead of 400ing the owner forever.
        cleaned = self._strict_profile_text(
            value, "Menu card layout",
            "menu_card_layout_invalid").lower()
        cleaned = {"grid": "card", "list": "compact"}.get(cleaned, cleaned or "row")
        if cleaned not in {"row", "card", "compact"}:
            raise serializers.ValidationError("Menu card layout must be row, card, or compact.", code="menu_card_layout_invalid")
        return cleaned

    def validate_language(self, value):
        cleaned = self._strict_profile_text(
            value, "Language", "language_unsupported").lower()
        if not cleaned:
            return "en"
        primary = cleaned.split("-")[0]
        if primary not in SUPPORTED_PROFILE_LANGUAGES:
            raise serializers.ValidationError("Language must be one of: en, fr, ar.", code="language_unsupported")
        return primary

    def validate_tagline_i18n(self, value):
        return self._validate_i18n_map(value, field_label="Tagline", max_length=150)

    def validate_address_i18n(self, value):
        return self._validate_i18n_map(value, field_label="Address", max_length=255)

    def _refuse_medicine_copy(self, value, label):
        # Heavy51 C: owner profile copy ships publicly and was never
        # judged -- a medicine named there advertised it online.
        # Parapharmacy copy passes; name/tagline stay unjudged.
        from menu.pharmacy_guard import broadcast_block_reason
        if broadcast_block_reason(value):
            raise serializers.ValidationError(
                f"{label} must not advertise medicines: medicines "
                "are not sold or delivered online.",
                code="medicine_not_sold_online")
        return value

    def validate_description(self, value):
        return self._refuse_medicine_copy(value, "Description")

    def validate_menu_disabled_note(self, value):
        return self._refuse_medicine_copy(
            value, "Menu disabled note")

    def validate_delivery_zone_description(self, value):
        return self._refuse_medicine_copy(
            value, "Delivery zone description")

    def validate_description_i18n(self, value):
        cleaned = self._validate_i18n_map(
            value, field_label="Description", max_length=2000,
            multiline=True)
        for text in (cleaned or {}).values():
            self._refuse_medicine_copy(text, "Description")
        return cleaned

    def validate_business_hours(self, value):
        # Heavy52 C: business hours are free-text profile copy
        # shipped in public meta and shown on the lead page -- a
        # medicine named there advertised it online.
        return self._refuse_medicine_copy(value, "Business hours")

    def validate_business_hours_i18n(self, value):
        cleaned = self._validate_i18n_map(
            value, field_label="Business hours", max_length=1000,
            multiline=True)
        for text in (cleaned or {}).values():
            self._refuse_medicine_copy(text, "Business hours")
        return cleaned

    def validate_winback_message(self, value):
        # Heavy53 C: winback copy is owner broadcast copy (push +
        # email to past customers); heavy50 scrubbed it at send
        # time only, so a medicine winback stored silently and
        # never shipped as written. Refuse at write like the
        # other profile copy; parapharmacy copy passes.
        return self._refuse_medicine_copy(value, "Winback message")

    def validate_tags(self, value):
        # `tags` feeds the public marketplace filter (a list comprehension over it), so a
        # non-list scalar would 500 the listing. Reject non-lists at the write and normalize
        # entries to trimmed, capped, non-empty strings.
        # Next56 A fresh: entries were str()-coerced (123 -> "123",
        # True -> "True", {"x": 1} -> "{'x': 1}") and truncated at
        # 50 chars, with no bound on the tag count -- garbage stored
        # verbatim into the public filter. Real strings within
        # bounds only; blank entries still drop.
        if value in (None, ""):
            return []
        if not isinstance(value, list):
            raise serializers.ValidationError("Tags must be a list.", code="tags_invalid")
        if len(value) > 50:
            raise serializers.ValidationError(
                "At most 50 tags are allowed.", code="tags_invalid")
        cleaned = []
        for entry in value:
            if not isinstance(entry, str):
                raise serializers.ValidationError(
                    "Tags must be strings.", code="tags_invalid")
            if _bad_text(entry):
                raise serializers.ValidationError(
                    "Tags must be plain text.", code="tags_invalid")
            entry = entry.strip()
            if not entry:
                continue
            if len(entry) > 50:
                raise serializers.ValidationError(
                    "Each tag must be 50 characters or fewer.",
                    code="tags_invalid")
            cleaned.append(entry)
        # Heavy51 C: profile tags feed the public marketplace
        # filter/facets -- a medicine tag advertised it online.
        for entry in cleaned:
            self._refuse_medicine_copy(entry, "Tags")
        return cleaned

    def _validate_fiscal_text(self, value, max_length, label):
        # Heavy37-D: fiscal text silently truncated at the column
        # bound (two identifiers differing only past the cut
        # aliased on the printed facture) and control characters
        # (newline/NUL/tab) stored verbatim into the receipt /
        # thermal / PDF lines. Refuse instead; the serializer
        # max_length already refuses overlong over HTTP, this
        # keeps the validator itself honest on every door.
        # Next58 A: str() coerced 123/True/["x"] into a stored
        # fiscal legal name / RC / IF / patente -- real text only
        # (None keeps blank). Union of both strictness lanes.
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise serializers.ValidationError(
                f"{label} must be text.", code="text_invalid")
        if _bad_text(value):
            raise serializers.ValidationError(
                f"{label} must be plain text.", code="text_invalid")
        text = value.strip()
        if len(text) > max_length:
            raise serializers.ValidationError(
                f"{label} must be at most {max_length} characters.",
                code="fiscal_text_too_long")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
            raise serializers.ValidationError(
                f"{label} must not contain control characters.",
                code="fiscal_text_invalid")
        return text

    def validate_receipt_message(self, value):
        # Heavy51 C: the receipt message ships to the customer.
        # _validate_fiscal_text carries the Next122 plain-text
        # belt and refuses overlong instead of truncating.
        return self._refuse_medicine_copy(
            self._validate_fiscal_text(value, 300, "Receipt message"),
            "Receipt message")

    def validate_vat_label(self, value):
        return self._validate_fiscal_text(value, 20, "VAT label")

    def validate_ice(self, value):
        # Moroccan ICE is exactly 15 digits. Blank stays allowed (menu-only
        # tenants never issue factures); a partial ICE on a printed facture
        # is worse than none, so reject malformed values at the write.
        # Next58 A fresh: a 15-digit int str()-coerced into a
        # valid stored ICE; real text only.
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise serializers.ValidationError(
                "ICE must be exactly 15 digits.", code="ice_invalid"
            )
        v = "".join(value.split())
        # Next54 A fresh: Arabic-Indic digits passed isdigit() as a
        # valid 15-digit fiscal ICE for printed factures.
        if v and not (v.isascii() and v.isdigit() and len(v) == 15):
            raise serializers.ValidationError(
                "ICE must be exactly 15 digits.", code="ice_invalid"
            )
        return v

    def validate_legal_name(self, value):
        return self._validate_fiscal_text(value, 200, "Legal name")

    def validate_rc_number(self, value):
        return self._validate_fiscal_text(value, 40, "RC number")

    def validate_if_number(self, value):
        return self._validate_fiscal_text(value, 40, "IF number")

    def validate_patente_number(self, value):
        return self._validate_fiscal_text(value, 40, "Patente number")

    def _validate_strict_int(self, value, default, lo, hi, message, code):
        # Next58 A fresh: int() truncated 1.9/True to 1, mapped
        # Arabic-Indic digits and crashed on a huge digit string
        # at the service boundary. Real int / ASCII digit string
        # only; None keeps the default.
        if value is None:
            return default
        if isinstance(value, bool):
            raise serializers.ValidationError(message, code=code)
        if isinstance(value, str):
            text = value.strip()
            digits = text[1:] if text[:1] in ("+", "-") else text
            if not (digits and len(digits) <= 10
                    and digits.isascii() and digits.isdigit()):
                raise serializers.ValidationError(message, code=code)
            value = int(text)
        if not isinstance(value, int) or not (lo <= value <= hi):
            raise serializers.ValidationError(message, code=code)
        return value

    def validate_winback_inactive_weeks(self, value):
        return self._validate_strict_int(
            value, 4, 1, 52,
            "winback_inactive_weeks must be between 1 and 52.",
            "winback_weeks_range")

    def validate_service_day_cutover_hour(self, value):
        # Valid range is 0..11: no venue's service day rolls over at noon or later.
        return self._validate_strict_int(
            value, 0, 0, 11,
            "service_day_cutover_hour must be between 0 (midnight) and 11.",
            "cutover_hour_range")

    def validate_business_hours_schedule(self, value):
        if value in (None, ""):
            return {}
        if not isinstance(value, dict):
            raise serializers.ValidationError("Business hours schedule must be a JSON object.", code="hours_schedule_invalid")

        cleaned = {}
        for raw_day, raw_entry in value.items():
            day = str(raw_day or "").strip().lower()
            if day not in _BUSINESS_HOURS_DAYS:
                raise serializers.ValidationError(
                    f"Business hours day must be one of: {', '.join(_BUSINESS_HOURS_DAYS)}.",
                    code="hours_schedule_invalid",
                )
            if not isinstance(raw_entry, dict):
                raise serializers.ValidationError("Business hours day entry must be an object.", code="hours_schedule_invalid")

            # Next57 A fresh: bool("false") opened a closed day,
            # duplicate normalised days overwrote, unknown entry
            # keys were ignored and non-string times coerced.
            if set(raw_entry) - {"enabled", "open", "close"}:
                raise serializers.ValidationError(
                    "Business hours day entry has unknown keys.",
                    code="hours_schedule_invalid",
                )
            if day in cleaned:
                raise serializers.ValidationError(
                    f"Business hours day '{day}' is duplicated.",
                    code="hours_schedule_invalid",
                )
            enabled = raw_entry.get("enabled", False)
            if not isinstance(enabled, bool):
                raise serializers.ValidationError(
                    "Business hours 'enabled' must be true or false.",
                    code="hours_schedule_invalid",
                )
            for _key in ("open", "close"):
                _val = raw_entry.get(_key, "")
                if _val is not None and not isinstance(_val, str):
                    raise serializers.ValidationError(
                        f"Business hours '{_key}' must be text.",
                        code="hours_schedule_invalid",
                    )
            open_time = (raw_entry.get("open", "") or "").strip()
            close_time = (raw_entry.get("close", "") or "").strip()

            if enabled:
                if not _TIME_RE.match(open_time):
                    raise serializers.ValidationError(f"Opening time for '{day}' must use HH:MM format.", code="hours_schedule_invalid")
                if not _TIME_RE.match(close_time):
                    raise serializers.ValidationError(f"Closing time for '{day}' must use HH:MM format.", code="hours_schedule_invalid")
                if open_time == close_time:
                    raise serializers.ValidationError(
                        f"Opening and closing times for '{day}' cannot be the same.",
                        code="hours_schedule_invalid",
                    )

            cleaned[day] = {
                "enabled": enabled,
                "open": open_time if enabled else "",
                "close": close_time if enabled else "",
            }

        return cleaned

    def validate(self, attrs):
        attrs = super().validate(attrs)
        # Delivery pricing (heavy37 C): the owner prices their OWN
        # delivery (P1 WhatsApp, P2/P3 own rider); a platform admin may
        # always set it. Platform-carried pricing is admin-set, so an
        # owner's submitted values revert to the stored ones (whole-
        # profile PUT safe). Effective provider includes this payload,
        # so switching carrier + pricing in one save behaves.
        _req = self.context.get("request") if hasattr(self, "context") else None
        _req_user = getattr(_req, "user", None)
        _is_admin = bool(
            _req_user is not None
            and getattr(_req_user, "is_authenticated", False)
            and (getattr(_req_user, "is_superuser", False)
                 or getattr(_req_user, "is_platform_admin", False))
        )
        _eff_provider = attrs.get(
            "delivery_provider",
            getattr(self.instance, "delivery_provider", "") if self.instance else "",
        )
        _owner_pricing = _is_admin or str(_eff_provider or "").strip().lower() != "platform"

        def _revert(_field):
            if self.instance is not None:
                attrs[_field] = getattr(self.instance, _field)
            else:
                attrs.pop(_field, None)

        for _field, _max in (
            ("delivery_fee", 10000), ("delivery_base_fee", 10000),
            ("delivery_per_km", 10000), ("delivery_free_over", 100000),
            ("delivery_minimum_order", 10000),
        ):
            if _field not in attrs:
                continue
            if not _owner_pricing:
                _revert(_field)
                continue
            _val = attrs[_field]
            if (_val is None or not _val.is_finite()
                    or _val < 0 or _val > _max):
                raise serializers.ValidationError(
                    {_field: f"Enter an amount between 0 and {_max}."},
                    code="delivery_amount_range",
                )
        if "delivery_radius_km" in attrs:
            if not _owner_pricing:
                _revert("delivery_radius_km")
            elif attrs["delivery_radius_km"] is not None:
                import math as _math
                _radius = attrs["delivery_radius_km"]
                if (isinstance(_radius, bool)
                        or not _math.isfinite(float(_radius))
                        or _radius < 0 or _radius > 100):
                    raise serializers.ValidationError(
                        {"delivery_radius_km": "Enter a distance between 0 and 100 km, or leave it empty."},
                        code="delivery_radius_range",
                    )
        if "delivery_zone_description" in attrs:
            if not _owner_pricing:
                _revert("delivery_zone_description")
            else:
                attrs["delivery_zone_description"] = str(
                    attrs["delivery_zone_description"] or "").strip()[:200]
        # Heavy38 C: guest-COD cap bounds. The owner toggle now exposes
        # guest_cod_max_total; a negative cap silently blocked every
        # guest order and an absurd one defeated the guard. 0 = no cap.
        if "guest_cod_max_total" in attrs:
            _cap = attrs["guest_cod_max_total"]
            if (_cap is None or not _cap.is_finite()
                    or _cap < 0 or _cap > 100000):
                raise serializers.ValidationError(
                    {"guest_cod_max_total":
                     "Enter an amount between 0 and 100000 (0 = no cap)."},
                    code="guest_cod_cap_range",
                )
        disabled_in_payload = "is_menu_temporarily_disabled" in attrs
        note_in_payload = "menu_disabled_note" in attrs
        disabled_value = attrs.get(
            "is_menu_temporarily_disabled",
            self.instance.is_menu_temporarily_disabled if self.instance else False,
        )
        note_value = attrs.get(
            "menu_disabled_note",
            self.instance.menu_disabled_note if self.instance else "",
        )
        # Enforce disable-note only when disable/note fields are explicitly part of this update.
        if (disabled_in_payload or note_in_payload) and disabled_value and not (note_value or "").strip():
            raise serializers.ValidationError(
                {"menu_disabled_note": "Add a short message while menu is temporarily disabled."},
                code="menu_disabled_note_required",
            )

        publish_value = attrs.get(
            "is_menu_published",
            self.instance.is_menu_published if self.instance else False,
        )
        # Menu-only product: WhatsApp IS the ordering channel, so a published
        # menu without a WhatsApp/phone number is a dead end for every
        # customer (the handoff 400s contact_missing). Require the number
        # before the menu can be (or stay) published in this mode.
        if publish_value and getattr(self.instance, "menu_only_mode", False):
            eff_whatsapp = attrs.get(
                "whatsapp", getattr(self.instance, "whatsapp", "") if self.instance else ""
            )
            eff_phone = attrs.get(
                "phone", getattr(self.instance, "phone", "") if self.instance else ""
            )
            from accounts.phone import whatsapp_digits

            if not whatsapp_digits(str(eff_whatsapp or "")) and not whatsapp_digits(
                str(eff_phone or "")
            ):
                raise serializers.ValidationError(
                    {
                        "whatsapp": (
                            "Add a valid WhatsApp number orders should go to "
                            "(with country code or starting with 0) before "
                            "publishing a menu-only menu."
                        )
                    },
                    code="whatsapp_required_publish",
                )
        if publish_value:
            from menu.models import Category, Dish

            # A FRESH publish (OFF→ON) must have content a customer can actually SEE: count
            # with the public menu's own visibility predicate (menu.visibility), so a menu
            # whose only section is unpublished/paused can't go "live" as an empty storefront.
            # An already-published profile keeps the legacy row-flag check unchanged: the
            # wizard PUTs the whole profile (is_menu_published=True round-trips), so the
            # stricter count there would 400 every unrelated save after a section is paused.
            was_published = bool(getattr(self.instance, "is_menu_published", False))
            if was_published:
                category_filter = {"is_published": True}
                dish_filter = {"is_published": True, "category__is_published": True}
            else:
                from menu.visibility import (
                    CUSTOMER_VISIBLE_CATEGORY_FILTER as category_filter,
                    CUSTOMER_VISIBLE_DISH_FILTER as dish_filter,
                )
            category_count = Category.objects.filter(**category_filter).count()
            dish_count = Dish.objects.filter(**dish_filter).count()
            if category_count < 1 or dish_count < 1:
                raise serializers.ValidationError(
                    {
                        "is_menu_published": (
                            "Add at least 1 published category and 1 published dish that customers "
                            "can see (in a menu section that is published and not paused) before publishing."
                        )
                    },
                    code="publish_needs_content",
                )
            # Free-delivery trap (15 Dec): a FRESH publish with delivery on
            # but pricing never set would quote/charge 0 for every delivery.
            # Refuse until a fee exists (admin-set for full POS, owner-set
            # for menu-only — effective values incl. this payload) or the
            # owner switches delivery off. Already-published profiles keep
            # saving (publish_warnings flags them instead) so no live tenant
            # is wedged by an unrelated edit.
            if not was_published:
                from types import SimpleNamespace as _NS
                from .delivery_pricing import delivery_pricing_configured
                _eff_enabled = attrs.get(
                    "delivery_enabled",
                    getattr(self.instance, "delivery_enabled", True) if self.instance else True,
                )
                _eff_pricing = _NS(
                    delivery_fee=attrs.get(
                        "delivery_fee",
                        getattr(self.instance, "delivery_fee", 0) if self.instance else 0,
                    ),
                    delivery_base_fee=attrs.get(
                        "delivery_base_fee",
                        getattr(self.instance, "delivery_base_fee", 0) if self.instance else 0,
                    ),
                    delivery_per_km=attrs.get(
                        "delivery_per_km",
                        getattr(self.instance, "delivery_per_km", 0) if self.instance else 0,
                    ),
                )
                if _eff_enabled and not delivery_pricing_configured(_eff_pricing):
                    raise serializers.ValidationError(
                        {
                            "delivery_enabled": (
                                "Delivery is on but no delivery fee is set, so customers "
                                "would get free delivery. Set a delivery fee first, or "
                                "switch delivery off before publishing."
                            )
                        },
                        code="publish_delivery_fee_unconfigured",
                    )

        # Product1 delivery activation: turning delivery ON (or changing
        # who carries it while on) requires a real carrier -- own declared
        # rider or admin-enrolled platform riders. Transition-scoped like
        # the directory rule so legacy whole-profile PUTs keep saving
        # (publish_warnings flags them instead).
        _p1_keys = {"delivery_enabled", "delivery_provider",
                    "own_rider_name", "own_rider_phone"}
        if _p1_keys & set(attrs):
            from types import SimpleNamespace as _NS2
            from .product1 import delivery_activation_error, own_rider_declared
            _eff = _NS2(
                delivery_enabled=attrs.get(
                    "delivery_enabled",
                    getattr(self.instance, "delivery_enabled", False) if self.instance else False),
                delivery_provider=attrs.get(
                    "delivery_provider",
                    getattr(self.instance, "delivery_provider", "") if self.instance else ""),
                own_rider_name=attrs.get(
                    "own_rider_name",
                    getattr(self.instance, "own_rider_name", "") if self.instance else ""),
                own_rider_phone=attrs.get(
                    "own_rider_phone",
                    getattr(self.instance, "own_rider_phone", "") if self.instance else ""),
                platform_delivery_enabled=getattr(
                    self.instance, "platform_delivery_enabled", False) if self.instance else False,
            )
            _was_on = bool(getattr(self.instance, "delivery_enabled", False)) if self.instance else False
            _carrier_changed = bool(
                {"delivery_provider", "own_rider_name", "own_rider_phone"} & set(attrs))
            if _eff.delivery_enabled and (not _was_on or _carrier_changed):
                _err = delivery_activation_error(_eff)
                if _err == "delivery_platform_not_enrolled":
                    raise serializers.ValidationError(
                        {"delivery_provider": (
                            "Platform riders are not enrolled for this restaurant yet. "
                            "Ask the platform to sign you up, or declare your own rider.")},
                        code=_err)
                if _err:
                    raise serializers.ValidationError(
                        {"delivery_provider": (
                            "Delivery needs somebody to carry it: declare your own "
                            "delivery rider, or enrol with the platform's signed riders.")},
                        code=_err)
                if _eff.delivery_provider == "own" and not own_rider_declared(_eff):
                    raise serializers.ValidationError(
                        {"own_rider_phone": (
                            "Add your delivery rider's name and a valid phone "
                            "(with country code or starting with 0).")},
                        code="own_rider_details_missing")

        # Normalise restaurant coordinates: drop an out-of-range or null-island (0,0)
        # pair to None so a bad map-picker / failed-geolocation value never persists and
        # later trips the delivery distance guard ("outside delivery area"). Stored as
        # None → delivery falls back to the flat fee instead of a bogus far distance.
        if "lat" in attrs or "lng" in attrs:
            from .delivery_pricing import valid_coord
            eff_lat = attrs.get("lat") if "lat" in attrs else getattr(self.instance, "lat", None)
            eff_lng = attrs.get("lng") if "lng" in attrs else getattr(self.instance, "lng", None)
            if not valid_coord(eff_lat, eff_lng):
                if "lat" in attrs:
                    attrs["lat"] = None
                if "lng" in attrs:
                    attrs["lng"] = None

        # DATA-4: opting into the public directory requires the fields the marketplace card
        # and distance sort depend on (city + valid coordinates). Enforce only when
        # directory_opt_in is part of THIS update and resolves True (mirrors the disable-note
        # rule) — turning it on requires the data, but editing an unrelated field on an
        # already-listed profile isn't blocked. Runs AFTER coord normalization above, so a bad
        # (0,0)/out-of-range pair is treated as "no location".
        #
        # Enforce only on a genuine OFF→ON transition. Since #402 a new Profile defaults to
        # directory_opt_in=True, and the onboarding wizard (StepBrand/StepTheme/StepPublish)
        # loads the whole profile and PUTs it back, so an already-stored True round-trips in
        # every save. Gating on "present and truthy" therefore 400'd a brand-new tenant's very
        # first wizard save (no city/coords yet) on a step that has no city field. A profile
        # that is already listed but lacks a location simply sorts last in the marketplace
        # (distance_km=None), so only an explicit opt-in needs the data.
        _already_listed = bool(getattr(self.instance, "directory_opt_in", False)) if self.instance is not None else False
        if "directory_opt_in" in attrs and attrs.get("directory_opt_in") and not _already_listed:
            from .delivery_pricing import valid_coord
            eff_city = attrs.get("city") if "city" in attrs else getattr(self.instance, "city", "")
            d_lat = attrs.get("lat") if "lat" in attrs else getattr(self.instance, "lat", None)
            d_lng = attrs.get("lng") if "lng" in attrs else getattr(self.instance, "lng", None)
            missing = {}
            if not str(eff_city or "").strip():
                missing["city"] = ErrorDetail(
                    "Add your city before listing in the public directory.",
                    code="directory_city_required",
                )
            if not valid_coord(d_lat, d_lng):
                missing["lat"] = ErrorDetail(
                    "Set your location on the map before listing in the public directory.",
                    code="directory_location_required",
                )
            if missing:
                raise serializers.ValidationError(missing)
        # R6-16: auto-cancel must exceed the escalation SLA to take effect (the
        # sweep only cancels orders that were already escalated). Enforce only
        # when one of the two fields is in THIS update, so an unrelated PATCH
        # on a legacy profile is never blocked by a stale value.
        if "pending_auto_cancel_minutes" in attrs or "pending_sla_minutes" in attrs:
            from menu.management.commands.escalate_stale_pending_orders import (
                DEFAULT_PENDING_SLA_MINUTES as _DEFAULT_SLA,
            )

            _sla = attrs.get("pending_sla_minutes")
            if _sla is None and self.instance is not None:
                _sla = getattr(self.instance, "pending_sla_minutes", None)
            if not _sla:
                _sla = _DEFAULT_SLA
            _cancel = attrs.get("pending_auto_cancel_minutes")
            if _cancel is None and self.instance is not None:
                _cancel = getattr(self.instance, "pending_auto_cancel_minutes", None)
            _cancel = _cancel or 0
            if _cancel and _cancel <= _sla:
                raise serializers.ValidationError(
                    {
                        "pending_auto_cancel_minutes": (
                            "Auto-cancel must be more than the escalation time "
                            f"({_sla} min) — or 0 to never auto-cancel."
                        )
                    },
                    code="auto_cancel_range",
                )
        return attrs

    def update(self, instance, validated_data):
        previous = instance.is_menu_published
        # Whether the owner expressed an explicit directory preference in THIS update — if so,
        # honor it and never auto-override (e.g. publish + deliberately opt out in one PATCH).
        owner_set_directory = "directory_opt_in" in validated_data
        instance = super().update(instance, validated_data)
        if not instance.is_menu_temporarily_disabled and instance.menu_disabled_note:
            instance.menu_disabled_note = ""
            instance.save(update_fields=["menu_disabled_note"])
        if instance.is_menu_published and (not previous or instance.published_at is None):
            instance.published_at = timezone.now()
            instance.save(update_fields=["published_at"])
        # P0-6: first publish starts the armed 14-day trial exactly
        # once (conditional update inside; republish never restarts).
        # Lazy import: sales.billing imports tenancy.models.
        if instance.is_menu_published:
            try:
                from sales.billing import start_trial_on_first_publish
                start_trial_on_first_publish(instance.tenant)
            except Exception:
                # A billing hiccup must never block publishing; the
                # pending flag stays armed and the next published save
                # retries (the hook runs on every published save).
                import logging
                logging.getLogger(__name__).exception(
                    "trial start on first publish failed tenant_id=%s",
                    getattr(instance, "tenant_id", None))
        if not instance.is_menu_published and instance.published_at is not None:
            instance.published_at = None
            instance.save(update_fields=["published_at"])
        # Flywheel: auto-list the business in the public marketplace on its first publish
        # (owner-approved default). Honors an explicit opt-out set in this update, and only
        # lists a profile that has the data a listing needs — see _autolist_on_publish.
        if _autolist_on_publish(
            is_published_now=instance.is_menu_published,
            was_published=previous,
            owner_set_directory=owner_set_directory,
            already_listed=instance.directory_opt_in,
            city=getattr(instance, "city", ""),
            lat=getattr(instance, "lat", None),
            lng=getattr(instance, "lng", None),
            menu_only=bool(getattr(instance, "menu_only_mode", False)),
        ):
            instance.directory_opt_in = True
            instance.save(update_fields=["directory_opt_in"])
        return instance

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get("request")
        data["logo_url"] = _normalize_local_media_url(data.get("logo_url", ""), request)
        data["hero_url"] = _normalize_local_media_url(data.get("hero_url", ""), request)
        data["tagline"] = self._localized_text(data.get("tagline", ""), data.get("tagline_i18n"))
        data["address"] = self._localized_text(data.get("address", ""), data.get("address_i18n"))
        data["description"] = self._localized_text(data.get("description", ""), data.get("description_i18n"))
        data["business_hours"] = self._localized_text(
            data.get("business_hours", ""),
            data.get("business_hours_i18n"),
        )
        data["publish_warnings"] = _get_publish_warnings(instance)
        return data


class TenantMetaSerializer(serializers.Serializer):
    name = serializers.CharField()
    slug = serializers.CharField()
    plan = PlanSerializer()
    profile = ProfileSerializer(allow_null=True)
    entitlements = serializers.DictField()
    feature_flags = serializers.ListField(child=serializers.DictField(), allow_empty=True)
    # Per-restaurant rating summary — populated once the tenant has at least one rating.
    # average: float rounded to 1 decimal, or null when no ratings exist yet.
    rating_summary = serializers.DictField()
    # Recent review comments — up to 5 most-recent rated orders that left a text comment.
    recent_reviews = serializers.ListField(child=serializers.DictField(), allow_empty=True)
    # Grace period billing fields
    payment_overdue_since = serializers.DateTimeField(allow_null=True, read_only=True)
    grace_period_days = serializers.IntegerField(read_only=True)
    # Cash billing state (trial countdown / grace / suspended) for banners.
    billing = serializers.DictField(read_only=True)
    # Offboarding
    deletion_requested_at = serializers.DateTimeField(allow_null=True, read_only=True)

    @staticmethod
    def _rating_summary() -> dict:
        """Compute rating aggregate for the current tenant schema (one DB query)."""
        try:
            from django.db.models import Avg, Count
            from menu.models import Rating
            agg = Rating.objects.exclude(moderation_status="hidden").aggregate(avg=Avg("score"), total=Count("id"))
            return {
                "average": round(float(agg["avg"]), 1) if agg["avg"] is not None else None,
                "count": agg["total"],
            }
        except Exception:
            return {"average": None, "count": 0}

    @staticmethod
    def _recent_reviews(limit: int = 5) -> list:
        """Return up to *limit* most-recent ratings that have a non-empty comment."""
        try:
            from menu.models import Rating
            qs = (
                Rating.objects
                .filter(moderation_status="visible")
                .exclude(comment="")
                .order_by("-created_at")
                .values("score", "comment")[:limit]
            )
            return [{"score": r["score"], "comment": r["comment"]} for r in qs]
        except Exception:
            return []

    @staticmethod
    def _billing_state(tenant) -> dict:
        try:
            from django_tenants.utils import get_public_schema_name, schema_context

            from sales.billing import sync_tenant_billing

            with schema_context(get_public_schema_name()):
                state = sync_tenant_billing(tenant)
            out = {
                k: state.get(k)
                for k in (
                    "status", "is_suspended", "in_trial", "trial_ends_at",
                    "trial_days_left", "grace_ends_at", "amount_due", "currency",
                )
            }
            # Newwork23 B: owner help/billing support CTA. This rides
            # the billing dict, so harden24-C redaction strips it for
            # staff/public (billing -> status/is_suspended/in_trial).
            try:
                from django.conf import settings as _settings

                # Heavy36-D: canonical digits, plausible length
                # only -- a superscript env value built a dead
                # wa.me link presented as support.
                from accounts.phone import ascii_phone_digits

                _digits = ascii_phone_digits(
                    getattr(_settings, "KEPOLI_CASH_WHATSAPP", "") or "")
                if not 7 <= len(_digits) <= 15:
                    _digits = ""
            except Exception:
                _digits = ""
            out["support_whatsapp_url"] = (
                f"https://wa.me/{_digits}" if _digits else None
            )
            return out
        except Exception:
            return {}

    @staticmethod
    def from_tenant(tenant: Tenant, *, request=None):
        plan_flags = []
        if getattr(tenant, "plan", None) and hasattr(tenant.plan, "feature_flags"):
            plan_flags = [
                {"key": f.key, "enabled": f.enabled, "config": f.config}
                for f in tenant.plan.feature_flags.all()
            ]
        profile = None
        if hasattr(tenant, "profile"):
            profile = tenant.profile  # Pass the model instance; TenantMetaSerializer's nested ProfileSerializer will serialize it
        return TenantMetaSerializer(
            {
                "name": tenant.name,
                "slug": tenant.slug,
                "plan": tenant.plan,
                "profile": profile,
                "entitlements": (
                    plan_entitlements(
                        tenant.plan,
                        menu_only_mode=bool(getattr(profile, "menu_only_mode", False)),
                    )
                    if getattr(tenant, "plan", None)
                    else {}
                ),
                "feature_flags": plan_flags,
                "rating_summary": TenantMetaSerializer._rating_summary(),
                "recent_reviews": TenantMetaSerializer._recent_reviews(),
                "payment_overdue_since": getattr(tenant, "payment_overdue_since", None),
                "grace_period_days": Tenant.GRACE_PERIOD_DAYS,
                "billing": TenantMetaSerializer._billing_state(tenant),
                "deletion_requested_at": getattr(tenant, "deletion_requested_at", None),
            },
            context={"request": request},
        )
