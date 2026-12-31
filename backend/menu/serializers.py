import re
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

from django.utils.text import slugify
from rest_framework import serializers

from config.drf_fields import QuantizedMoneyField
from .models import Category, ComboComponent, Dish, DishOption, HappyHour, Ingredient, OptionGroup, RecipeLine, SuperCategory, TableLink


_LOCALE_RE = re.compile(r"^[a-z]{2}(?:-[a-z]{2})?$")


# Next122 C fresh (next121 residual): the driver/payout
# text belts refuse C0/DEL/C1 + invisible bidi/format
# controls, but the P1 menu serializer text lanes never
# had that belt -- names/descriptions/notes/labels/
# station/image URLs/i18n/tags/attributes stored them
# verbatim, spoofing the public menu identity. They
# refuse like the payout belts; multiline descriptions
# keep newline/tab, ZWNJ/ZWJ + LRM/RLM/ALM stay allowed.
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


def _normalize_local_media_url(value: str, request) -> str:
    raw = str(value or "").strip()
    if not raw or request is None:
        return raw

    parsed = urlparse(raw)
    request_host = str(getattr(request, "get_host", lambda: "")() or "").strip().lower()
    if not request_host:
        return raw

    if parsed.scheme and parsed.netloc:
        parsed_host = parsed.netloc.strip().lower()
        if parsed.scheme == "http" and parsed_host == request_host and parsed.path.startswith("/media/"):
            suffix = f"?{parsed.query}" if parsed.query else ""
            return f"https://{request_host}{parsed.path}{suffix}"
        return raw

    if raw.startswith("/media/"):
        scheme = "https" if request.is_secure() else "http"
        return f"{scheme}://{request_host}{raw}"

    return raw


def _normalize_locale(value) -> str:
    raw = str(value or "").strip().lower().replace("_", "-")
    if not raw:
        return ""
    if len(raw) >= 2 and re.match(r"^[a-z]{2}(?:-[a-z]{2})?$", raw):
        return raw
    if len(raw) >= 2 and re.match(r"^[a-z]{2}-[a-z]{4,}$", raw):
        return raw[:2]
    return ""


class _StrictBoolFieldsMixin:
    """Next85 A fresh (next84 residual): the writable menu
    booleans went through DRF BooleanField coercion, so
    "false"/"true"/0/1/"0"/"1" respelled the toggle (a menu
    import could silently publish/unpublish a dish or disable a
    category on a string never typed as a boolean; profile/
    sales/HappyHour booleans already require a real boolean).
    Real booleans only; absent (partial PATCH) unchanged."""

    _STRICT_BOOL_FIELDS = ()
    _TEXT_FIELDS = ()
    _MULTILINE_TEXT_FIELDS = ()

    def _refuse_bad_text(self, data):
        if isinstance(data, dict):
            for _field in self._TEXT_FIELDS:
                if _bad_text(data.get(_field)):
                    raise serializers.ValidationError(
                        {_field: f"{_field} must be plain text."})
            for _field in self._MULTILINE_TEXT_FIELDS:
                if _bad_text(data.get(_field), multiline=True):
                    raise serializers.ValidationError(
                        {_field: f"{_field} must be plain text."})

    def _refuse_respelled_bools(self, data):
        if isinstance(data, dict):
            for _field in self._STRICT_BOOL_FIELDS:
                if _field in data and not isinstance(
                        data.get(_field), bool):
                    raise serializers.ValidationError(
                        {_field: f"{_field} must be a boolean."})

    def to_internal_value(self, data):
        self._refuse_respelled_bools(data)
        self._refuse_bad_text(data)
        return super().to_internal_value(data)


class LocalizedContentMixin:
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

    def _validate_i18n_map(self, value, *, field_label: str, max_length: int,
                           multiline=False):
        if value in (None, ""):
            return {}
        if not isinstance(value, dict):
            raise serializers.ValidationError(f"{field_label} translations must be a JSON object.")
        cleaned = {}
        for raw_locale, raw_text in value.items():
            locale = _normalize_locale(raw_locale)
            if not locale or not _LOCALE_RE.match(locale):
                raise serializers.ValidationError(
                    f"{field_label} translation locale must be like 'en', 'fr', or 'ar'."
                )
            # Next57 B fresh: a non-string translation str()-coerced
            # ("['x']" / "True" stored as the dish name) and
            # duplicate normalised locales overwrote. Blank/None
            # still drops.
            if raw_text is not None and not isinstance(raw_text, str):
                raise serializers.ValidationError(
                    f"{field_label} translation for '{locale}' must be text."
                )
            if _bad_text(raw_text, multiline=multiline):
                raise serializers.ValidationError(
                    f"{field_label} translation for '{locale}' must be plain text."
                )
            text = (raw_text or "").strip()
            if not text:
                continue
            if locale in cleaned:
                raise serializers.ValidationError(
                    f"{field_label} has duplicate locale '{locale}'."
                )
            if len(text) > max_length:
                raise serializers.ValidationError(
                    f"{field_label} translation for '{locale}' must be {max_length} characters or fewer."
                )
            cleaned[locale] = text
        max_languages = self._tenant_max_languages()
        if len(cleaned) > max_languages:
            raise serializers.ValidationError(
                f"Current plan supports up to {max_languages} translated language entries for {field_label}."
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
            return ""
        query_params = getattr(request, "query_params", None)
        if query_params is None:
            query_params = getattr(request, "GET", {})
        query_locale = _normalize_locale(query_params.get("lang", ""))
        if query_locale:
            return query_locale
        header = ""
        if hasattr(request, "headers"):
            header = str(request.headers.get("Accept-Language", "") or "")
        if not header:
            header = str(request.META.get("HTTP_ACCEPT_LANGUAGE", "") or "")
        for raw_part in header.split(","):
            token = raw_part.split(";", 1)[0].strip()
            candidate = _normalize_locale(token)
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


class SuperCategorySerializer(_StrictBoolFieldsMixin, LocalizedContentMixin, serializers.ModelSerializer):
    _STRICT_BOOL_FIELDS = ("is_published", "is_temporarily_disabled")
    _TEXT_FIELDS = ("name", "slug", "image_url", "disabled_note")
    _MULTILINE_TEXT_FIELDS = ("description",)
    category_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = SuperCategory
        fields = [
            "id",
            "name",
            "name_i18n",
            "slug",
            "description",
            "description_i18n",
            "image_url",
            "position",
            "is_published",
            "is_temporarily_disabled",
            "disabled_note",
            "category_count",
        ]

    def validate_name(self, value):
        cleaned = (value or "").strip()
        if len(cleaned) < 2:
            raise serializers.ValidationError("Menu section name must be at least 2 characters.")
        if len(cleaned) > 150:
            raise serializers.ValidationError("Menu section name must be 150 characters or fewer.")
        return cleaned

    def validate_name_i18n(self, value):
        return self._validate_i18n_map(value, field_label="Menu section name", max_length=150)

    def validate_disabled_note(self, value):
        text = (value or "").strip()
        if len(text) > 180:
            raise serializers.ValidationError("Disabled note must be 180 characters or fewer.")
        return text

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["name"] = self._localized_text(data.get("name"), data.get("name_i18n"))
        return data


class DishOptionSerializer(_StrictBoolFieldsMixin, LocalizedContentMixin, serializers.ModelSerializer):
    _STRICT_BOOL_FIELDS = ("is_required",)
    _TEXT_FIELDS = ("name",)
    # Next96 A (next95 residual): price_delta went through
    # stock DRF DecimalField, so respelled text (1_0, 1e1,
    # Arabic-Indic digits) stored a delta never typed plain.
    price_delta = QuantizedMoneyField(
        max_digits=7, decimal_places=2, required=False,
        default=Decimal("0"))
    dish = serializers.PrimaryKeyRelatedField(queryset=Dish.objects.all(), write_only=True)
    group = serializers.PrimaryKeyRelatedField(
        queryset=OptionGroup.objects.all(), write_only=False, allow_null=True, required=False
    )

    class Meta:
        model = DishOption
        fields = ["id", "dish", "group", "name", "name_i18n", "price_delta", "is_required", "max_select", "position"]

    def validate_name(self, value):
        cleaned = (value or "").strip()
        if len(cleaned) < 1:
            raise serializers.ValidationError("Option name is required.")
        if len(cleaned) > 150:
            raise serializers.ValidationError("Option name must be 150 characters or fewer.")
        return cleaned

    def validate_name_i18n(self, value):
        return self._validate_i18n_map(value, field_label="Option name", max_length=150)

    def validate_price_delta(self, value):
        if value is None or value < 0:
            raise serializers.ValidationError("Price delta must be zero or greater.")
        return value

    def validate_max_select(self, value):
        if value is None or value < 1:
            raise serializers.ValidationError("Max select must be at least 1.")
        return value

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["name"] = self._localized_text(data.get("name"), data.get("name_i18n"))
        return data


class OptionInGroupSerializer(_StrictBoolFieldsMixin, LocalizedContentMixin, serializers.ModelSerializer):
    _TEXT_FIELDS = ("name",)
    # Next96 A: same plain lane as DishOptionSerializer.
    price_delta = QuantizedMoneyField(
        max_digits=7, decimal_places=2, required=False,
        default=Decimal("0"))

    class Meta:
        model = DishOption
        fields = ["id", "name", "name_i18n", "price_delta", "position"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["name"] = self._localized_text(data.get("name"), data.get("name_i18n"))
        return data


class OptionGroupSerializer(_StrictBoolFieldsMixin, LocalizedContentMixin, serializers.ModelSerializer):
    _TEXT_FIELDS = ("name",)
    options = OptionInGroupSerializer(many=True, read_only=True)
    dish = serializers.PrimaryKeyRelatedField(queryset=Dish.objects.all(), write_only=True)

    class Meta:
        model = OptionGroup
        fields = ["id", "dish", "name", "name_i18n", "min_select", "max_select", "position", "options"]

    def validate_name(self, value):
        cleaned = (value or "").strip()
        if len(cleaned) < 1:
            raise serializers.ValidationError("Group name is required.")
        if len(cleaned) > 150:
            raise serializers.ValidationError("Group name must be 150 characters or fewer.")
        return cleaned

    def validate_name_i18n(self, value):
        return self._validate_i18n_map(value, field_label="Group name", max_length=150)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["name"] = self._localized_text(data.get("name"), data.get("name_i18n"))
        return data


class DishSerializer(_StrictBoolFieldsMixin, LocalizedContentMixin, serializers.ModelSerializer):
    _STRICT_BOOL_FIELDS = ("is_published", "is_available")
    _TEXT_FIELDS = ("name", "slug", "currency", "image_url")
    _MULTILINE_TEXT_FIELDS = ("description",)
    options = serializers.SerializerMethodField()
    option_groups = OptionGroupSerializer(many=True, read_only=True)
    category_slug = serializers.CharField(source="category.slug", read_only=True)
    category_name = serializers.SerializerMethodField()
    super_category_slug = serializers.CharField(source="category.super_category.slug", read_only=True)
    super_category_name = serializers.SerializerMethodField()
    tags = serializers.JSONField(default=list, required=False)
    allergens = serializers.JSONField(default=list, required=False)
    attributes = serializers.JSONField(default=dict, required=False)
    is_schedule_available = serializers.SerializerMethodField()
    # Combo fields.
    # Read: combo_components -> [{component_id, name, qty, position}] via SerializerMethodField.
    # Write: combo_components key in payload is extracted in to_internal_value and stored in
    #   validated_data["_combo_components_write"] so create/update can act on it.
    combo_components = serializers.SerializerMethodField()
    is_combo = serializers.SerializerMethodField()
    combo_unavailable = serializers.SerializerMethodField()
    # Happy-hour pricing fields — always present in customer-facing payloads.
    # context["happy_hours"] must be a list of active HappyHour rules (computed once
    # per request by the viewset and passed via get_serializer_context).  When the
    # key is absent (e.g. owner-admin reads) effective_price falls back to dish.price
    # and happy_hour is null — no per-dish N+1 query is ever issued.
    effective_price = serializers.SerializerMethodField()
    happy_hour = serializers.SerializerMethodField()
    # Next96 A (next95 residual): price/cost_price went
    # through stock DRF DecimalField respelling (see
    # DishOptionSerializer). Plain exact 2dp only.
    price = QuantizedMoneyField(max_digits=8, decimal_places=2)
    cost_price = QuantizedMoneyField(
        max_digits=8, decimal_places=2, required=False,
        allow_null=True, default=None)

    class Meta:
        model = Dish
        fields = [
            "id",
            "category",
            "category_slug",
            "category_name",
            "super_category_slug",
            "super_category_name",
            "name",
            "name_i18n",
            "slug",
            "description",
            "description_i18n",
            "price",
            "effective_price",
            "happy_hour",
            "currency",
            "image_url",
            "tags",
            "allergens",
            "attributes",
            "position",
            "is_published",
            "is_available",
            "stock_qty",
            "low_stock_threshold",
            "availability_schedule",
            "is_schedule_available",
            "options",
            "option_groups",
            "is_combo",
            "combo_unavailable",
            "combo_components",
            "cost_price",
        ]

    def get_options(self, instance):
        ungrouped = [opt for opt in instance.options.all() if opt.group_id is None]
        return DishOptionSerializer(ungrouped, many=True, context=self.context).data

    def get_effective_price(self, instance) -> str:
        """Effective unit price after the best active happy-hour discount (string decimal).

        Falls back to dish.price when no happy_hours context is provided (owner reads)
        so that no N+1 DB query is ever issued per dish.
        """
        active_rules = self.context.get("happy_hours")
        if active_rules is None:
            return str(instance.price)
        from .pricing import effective_unit_price
        price, _ = effective_unit_price(instance, active_rules)
        return str(price)

    def get_happy_hour(self, instance) -> dict | None:
        """Active happy-hour metadata for this dish, or null when none applies."""
        active_rules = self.context.get("happy_hours")
        if active_rules is None:
            return None
        from .pricing import effective_unit_price, happy_hour_payload
        _, rule = effective_unit_price(instance, active_rules)
        return happy_hour_payload(rule)

    def get_is_schedule_available(self, obj) -> bool | None:
        """
        Returns True/False based on the availability_schedule, or None if no
        schedule is configured (meaning the dish is always available by schedule).

        M7: the window is evaluated in the RESTAURANT's wall-clock (tenant-local), NOT
        server UTC — a "Tue 18:00-22:00" window means tenant-local time. Delegates to the
        single shared windowing rule (``schedule_window.day_time_window_open``) so the
        day/time/overnight semantics never drift from the promo window or the order-time
        enforcement. Never raises on a bad schedule — degrades to available.
        """
        schedule = getattr(obj, "availability_schedule", None)
        if not schedule or not isinstance(schedule, dict):
            return None

        try:
            from .schedule_window import day_time_window_open
            return day_time_window_open(
                schedule.get("days"),
                schedule.get("time_start"),
                schedule.get("time_end"),
                now_local=self._schedule_now_local(),
            )
        except Exception:
            # A malformed schedule / tz must never 500 the menu read → show as available.
            return True

    def _schedule_now_local(self):
        """Tenant-local "now" for the availability-window display (M7).

        Prefer the tz-aware instant the menu view already computed for happy-hours
        (``context['schedule_now_local']``); else derive it from a ``Profile`` in context
        via ``menu.views._profile_now`` (function-local import → no views<->serializers
        cycle); else fall back to UTC so a context-less serializer never crashes.
        """
        from datetime import datetime as _dt, timezone as _tz
        now_local = self.context.get("schedule_now_local")
        if now_local is not None:
            return now_local
        profile = self.context.get("profile")
        if profile is not None:
            from .views import _profile_now
            return _profile_now(profile)
        return _dt.now(_tz.utc)

    def get_combo_components(self, instance) -> list:
        """Read shape: [{component_id, name, qty, position}].

        Relies on combo_components being prefetched with select_related("component").
        Call the queryset with .prefetch_related("combo_components__component") for
        efficient reads.
        """
        # The cc.component deref must stay INSIDE the guard (mirrors get_combo_unavailable):
        # ComboComponent.component is PROTECT + NOT NULL today so it's always present, but a future
        # SET_NULL / nullable migration would otherwise turn a missing component into an AttributeError
        # 500 on EVERY menu load. Degrade to [] instead.
        try:
            return [
                {
                    "component_id": cc.component_id,
                    "name": cc.component.name,
                    "qty": cc.qty,
                    "position": cc.position,
                }
                for cc in instance.combo_components.all()
            ]
        except Exception:
            return []

    def get_is_combo(self, instance) -> bool:
        """True when the dish has at least one combo component."""
        try:
            comps = instance.combo_components.all()
            return len(comps) > 0
        except Exception:
            return False

    def get_combo_unavailable(self, instance) -> bool:
        """True when ANY component is unavailable (is_available=False) or has
        finite stock that is zero. Cheap when combo_components__component is prefetched."""
        try:
            comps = instance.combo_components.all()
            if not comps:
                return False
            for cc in comps:
                comp = cc.component
                if not comp.is_available:
                    return True
                if comp.stock_qty is not None and comp.stock_qty <= 0:
                    return True
            return False
        except Exception:
            return False

    def validate_combo_components(self, value):
        """Write shape: [{component_id, qty}]. At most 8 components.

        Validates:
        - Each component_id references an existing, published Dish.
        - No component is itself a combo (no nesting).
        - No component is the dish itself (self-reference).
        - Max 8 components.

        This validator is called only when combo_components is present in the
        write payload; it does NOT replace the DB set on its own — that happens
        in update()/create().
        """
        if value is None:
            return []
        if not isinstance(value, list):
            raise serializers.ValidationError("combo_components must be a list.")
        if len(value) > 8:
            raise serializers.ValidationError("A combo may have at most 8 components.")

        cleaned = []
        seen_ids = set()
        # Collect all referenced component_ids so we can fetch in one query.
        component_ids = []
        raw_entries = []
        def _strict_int(raw, lo, hi):
            # Next57 B fresh: int() truncated 1.9/True onto dish or
            # qty 1 and parsed Arabic-Indic digits onto a real dish;
            # qty had no bound (PositiveSmallIntegerField overflows
            # past 32767 at create) and component_id none (a
            # >bigint id overflows the pk__in lookup).
            if isinstance(raw, bool) or isinstance(raw, float):
                return None
            if isinstance(raw, str):
                text = raw.strip()
                if not (text and text.isascii() and text.isdigit()):
                    return None
                raw = int(text)
            if not isinstance(raw, int) or not lo <= raw <= hi:
                return None
            return raw

        for idx, entry in enumerate(value):
            if not isinstance(entry, dict):
                raise serializers.ValidationError(f"combo_components[{idx}] must be an object.")
            if set(entry) - {"component_id", "qty"}:
                raise serializers.ValidationError(f"combo_components[{idx}] has unknown keys.")
            component_id = _strict_int(
                entry.get("component_id"), 1, 2 ** 63 - 1)
            if component_id is None:
                raise serializers.ValidationError(f"combo_components[{idx}].component_id is required and must be an integer.")
            qty = _strict_int(entry.get("qty", 1), 1, 32767)
            if qty is None:
                raise serializers.ValidationError(f"combo_components[{idx}].qty must be a positive integer.")
            if component_id in seen_ids:
                raise serializers.ValidationError(f"Duplicate component_id {component_id} in combo_components.")
            seen_ids.add(component_id)
            component_ids.append(component_id)
            raw_entries.append({"component_id": component_id, "qty": qty})

        if not component_ids:
            return []

        # Self-reference check (instance.pk is None on create — no self-ref possible)
        instance = self.instance
        if instance is not None and instance.pk in seen_ids:
            raise serializers.ValidationError("A dish cannot be a component of itself.")

        # Reverse-nesting check: a dish that is already a component of another
        # combo may not become a combo itself (would nest retroactively — the
        # forward check below only blocks adding an existing combo AS a component).
        if instance is not None and instance.pk is not None:
            try:
                first_parent = instance.part_of_combos.select_related("dish").first()
            except Exception:
                first_parent = None
            if first_parent is not None:
                raise serializers.ValidationError(
                    f"This dish is a component of combo '{first_parent.dish.name}'. "
                    "A component cannot itself become a combo (nested combos are not allowed)."
                )

        # Fetch all referenced dishes in one query
        dishes = {d.pk: d for d in Dish.objects.filter(pk__in=component_ids).prefetch_related("combo_components")}

        for entry in raw_entries:
            cid = entry["component_id"]
            if cid not in dishes:
                raise serializers.ValidationError(f"Component dish id={cid} does not exist.")
            comp = dishes[cid]
            if not comp.is_published:
                raise serializers.ValidationError(f"Component '{comp.name}' (id={cid}) is not published.")
            # No nesting — component must not itself be a combo
            if comp.combo_components.exists():
                raise serializers.ValidationError(
                    f"Component '{comp.name}' (id={cid}) is itself a combo. Nested combos are not allowed."
                )
            cleaned.append(entry)

        return cleaned

    def validate_name(self, value):
        cleaned = (value or "").strip()
        if len(cleaned) < 2:
            raise serializers.ValidationError("Dish name must be at least 2 characters.")
        return cleaned

    def validate_name_i18n(self, value):
        return self._validate_i18n_map(value, field_label="Dish name", max_length=200)

    def validate_description(self, value):
        text = (value or "").strip()
        if len(text) > 1500:
            raise serializers.ValidationError("Description must be 1500 characters or fewer.")
        return text

    def validate_description_i18n(self, value):
        return self._validate_i18n_map(value, field_label="Dish description", max_length=1500,
                                       multiline=True)

    def validate_price(self, value):
        if value is None or value < 0:
            raise serializers.ValidationError("Price must be zero or greater.")
        return value

    def validate_tags(self, value):
        if value is None:
            return []
        if not isinstance(value, list):
            raise serializers.ValidationError("Tags must be a list.")
        if len(value) > 50:
            raise serializers.ValidationError("Tags must have at most 50 items.")
        seen = set()
        cleaned = []
        for item in value:
            if _bad_text(item):
                raise serializers.ValidationError(
                    "Tags must be plain text.")
            tag = str(item).strip().lower()[:32]
            if tag and tag not in seen:
                seen.add(tag)
                cleaned.append(tag)
        return cleaned

    def validate_allergens(self, value):
        if value is None:
            return []
        if not isinstance(value, list):
            raise serializers.ValidationError("Allergens must be a list.")
        if len(value) > 50:
            raise serializers.ValidationError("Allergens must have at most 50 items.")
        allowed = {
            "gluten", "crustaceans", "eggs", "fish", "peanuts", "soy",
            "milk", "tree_nuts", "celery", "mustard", "sesame",
            "sulphites", "lupin", "molluscs",
        }
        seen = set()
        cleaned = []
        for item in value:
            key = str(item).strip().lower()[:32]
            if key in allowed and key not in seen:
                seen.add(key)
                cleaned.append(key)
        return cleaned

    def validate_attributes(self, value):
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise serializers.ValidationError("attributes must be an object.")
        _ALLOWED = {
            "sku": 64,
            "barcode": 64,
            "brand": 80,
            "unit": 40,
        }
        cleaned = {}
        for key, raw in value.items():
            if key not in _ALLOWED:
                # Silently drop unknown keys per spec.
                continue
            if isinstance(raw, (list, dict)):
                raise serializers.ValidationError(
                    f"attributes['{key}'] must be a string, not a list or object."
                )
            if _bad_text(raw):
                raise serializers.ValidationError(
                    f"attributes['{key}'] must be plain text."
                )
            text = str(raw).strip() if raw is not None else ""
            if not text:
                # Drop empty/whitespace values.
                continue
            max_len = _ALLOWED[key]
            if len(text) > max_len:
                raise serializers.ValidationError(
                    f"attributes['{key}'] must be {max_len} characters or fewer."
                )
            cleaned[key] = text
        return cleaned

    def validate_currency(self, value):
        cleaned = (value or "").strip().upper()
        if len(cleaned) != 3 or not cleaned.isalpha():
            raise serializers.ValidationError("Currency must be a 3-letter code (for example, USD).")
        return cleaned

    def validate_stock_qty(self, value):
        # null = unlimited; any positive integer is valid
        if value is None:
            return None
        if value < 0:
            raise serializers.ValidationError("Stock quantity must be zero or greater.")
        return value

    _SCHEDULE_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    _SCHEDULE_HHMM = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")

    def validate_availability_schedule(self, value):
        """Shape: ``{days: [mon..sun], time_start: "HH:MM"|"", time_end: "HH:MM"|""}`` or null.

        ``schedule_window.day_time_window_open`` compares zero-padded ``"HH:MM"`` strings
        lexically and silently treats a non-list ``days`` / a half-set window as "no
        restriction", so a malformed value would mis-evaluate (or quietly never restrict)
        instead of failing. Normalize here: lowercase + dedupe days in week order, reject
        unknown day tokens and malformed times, require both times or neither, and collapse
        an empty schedule (no days, no times — restricts nothing) to null.
        """
        if value is None or value == "":
            return None
        if not isinstance(value, dict):
            raise serializers.ValidationError("Availability schedule must be an object or null.")
        raw_days = value.get("days") or []
        if not isinstance(raw_days, list):
            raise serializers.ValidationError("Availability days must be a list.")
        picked = set()
        for raw_day in raw_days:
            token = str(raw_day).strip().lower()
            if token not in self._SCHEDULE_DAYS:
                raise serializers.ValidationError(
                    f"Unknown day '{raw_day}'. Use mon, tue, wed, thu, fri, sat or sun."
                )
            picked.add(token)
        times = {}
        for key in ("time_start", "time_end"):
            raw = value.get(key)
            text = "" if raw is None else str(raw).strip()
            if len(text) == 8 and text[5:6] == ":":
                text = text[:5]  # <input type="time" step=…> may send HH:MM:SS
            if text and not self._SCHEDULE_HHMM.fullmatch(text):
                raise serializers.ValidationError("Availability times must look like 18:30 (24-hour HH:MM).")
            times[key] = text
        if bool(times["time_start"]) != bool(times["time_end"]):
            raise serializers.ValidationError("Set both an availability start and end time, or leave both blank.")
        days = [day for day in self._SCHEDULE_DAYS if day in picked]
        if not days and not times["time_start"]:
            return None
        return {"days": days, "time_start": times["time_start"], "time_end": times["time_end"]}

    def get_category_name(self, instance):
        category = getattr(instance, "category", None)
        if category is None:
            return ""
        return self._localized_text(category.name, category.name_i18n)

    def get_super_category_name(self, instance):
        super_category = getattr(getattr(instance, "category", None), "super_category", None)
        if super_category is None:
            return ""
        return self._localized_text(super_category.name, super_category.name_i18n)

    def to_internal_value(self, data):
        """Extract combo_components from the write payload before standard field
        validation so we can validate it ourselves and pass it to create/update."""
        self._refuse_respelled_bools(data)
        # Pop before DRF processes fields (combo_components is a read-only
        # SerializerMethodField so DRF ignores it in writes by default).
        raw_combo = data.get("combo_components")  # may be absent
        result = super().to_internal_value(data)
        if "combo_components" in data:
            # validate_combo_components handles all validation; store in private key.
            validated = self.validate_combo_components(raw_combo)
            result["_combo_components_write"] = validated
        return result

    def _apply_combo_components(self, instance, entries: list):
        """Replace the combo_components set for this dish with the given validated entries.

        entries: [{component_id, qty}] — from validated_data["_combo_components_write"].
        Runs in whatever transaction the caller is in.
        """
        # Delete existing set, then bulk-create the new one.
        instance.combo_components.all().delete()
        for position, entry in enumerate(entries):
            ComboComponent.objects.create(
                dish=instance,
                component_id=entry["component_id"],
                qty=entry["qty"],
                position=position,
            )

    def create(self, validated_data):
        combo_entries = validated_data.pop("_combo_components_write", None)
        instance = super().create(validated_data)
        if combo_entries is not None:
            self._apply_combo_components(instance, combo_entries)
        return instance

    def update(self, instance, validated_data):
        combo_entries = validated_data.pop("_combo_components_write", None)
        instance = super().update(instance, validated_data)
        if combo_entries is not None:
            self._apply_combo_components(instance, combo_entries)
        return instance

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["name"] = self._localized_text(data.get("name"), data.get("name_i18n"))
        data["description"] = self._localized_text(data.get("description"), data.get("description_i18n"))
        data["image_url"] = _normalize_local_media_url(data.get("image_url", ""), self.context.get("request"))
        return data


class CategorySerializer(_StrictBoolFieldsMixin, LocalizedContentMixin, serializers.ModelSerializer):
    _STRICT_BOOL_FIELDS = ("is_published", "is_temporarily_disabled")
    _TEXT_FIELDS = ("name", "slug", "image_url", "station")
    _MULTILINE_TEXT_FIELDS = ("description",)
    dishes = DishSerializer(many=True, read_only=True)
    super_category_slug = serializers.CharField(source="super_category.slug", read_only=True)
    super_category_name = serializers.SerializerMethodField()
    # dish_count is derived from the already-prefetched `dishes` relation so it
    # never issues an extra query.  The SPA uses it to show how many dishes will
    # be cascade-deleted when a category is removed.
    dish_count = serializers.SerializerMethodField()

    class Meta:
        model = Category
        fields = [
            "id",
            "super_category",
            "super_category_slug",
            "super_category_name",
            "name",
            "name_i18n",
            "slug",
            "description",
            "description_i18n",
            "image_url",
            "position",
            "is_published",
            "is_temporarily_disabled",
            "course",
            "station",
            "tva_rate",
            "dish_count",
            "dishes",
        ]

    def validate_station(self, value):
        return (value or "").strip()[:40]

    def validate_course(self, value):
        if value is None:
            return 0
        try:
            v = int(value)
        except (TypeError, ValueError):
            raise serializers.ValidationError("course must be an integer between 0 and 4.")
        if v < 0 or v > 4:
            raise serializers.ValidationError("course must be between 0 (no course) and 4.")
        return v

    def validate_name(self, value):
        cleaned = (value or "").strip()
        if len(cleaned) < 2:
            raise serializers.ValidationError("Category name must be at least 2 characters.")
        return cleaned

    def validate_name_i18n(self, value):
        return self._validate_i18n_map(value, field_label="Category name", max_length=150)

    def validate_description(self, value):
        text = (value or "").strip()
        if len(text) > 1000:
            raise serializers.ValidationError("Description must be 1000 characters or fewer.")
        return text

    def validate_description_i18n(self, value):
        return self._validate_i18n_map(value, field_label="Category description", max_length=1000,
                                       multiline=True)

    def get_super_category_name(self, instance):
        super_category = getattr(instance, "super_category", None)
        if super_category is None:
            return ""
        return self._localized_text(super_category.name, super_category.name_i18n)

    def get_dish_count(self, instance):
        """Return the number of dishes in this category.

        Uses the prefetched `dishes` queryset when available (no extra DB hit);
        falls back to a direct count otherwise.  The SPA displays this count in
        the delete-confirmation dialog so the owner knows how many dishes will be
        cascade-deleted alongside the category.
        """
        dishes_prefetch = getattr(instance, "_prefetched_objects_cache", {}).get("dishes")
        if dishes_prefetch is not None:
            return len(dishes_prefetch)
        return instance.dishes.count()

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["name"] = self._localized_text(data.get("name"), data.get("name_i18n"))
        data["description"] = self._localized_text(data.get("description"), data.get("description_i18n"))
        data["image_url"] = _normalize_local_media_url(data.get("image_url", ""), self.context.get("request"))
        return data


# Next133 A fresh (next132 residual lead): the stored
# table slug/label/status were served verbatim in the
# serializer -- a garbage stored identity (../evil,
# uppercase, control/bidi, overlong, non-text) read back
# as-is. Plain write shape only; garbage reads
# unconfigured (""). ZWNJ/ZWJ + LRM/RLM/ALM marks kept.
def _plain_table_slug(value):
    if not isinstance(value, str) \
            or not 1 <= len(value) <= 55 \
            or not re.fullmatch(
                r"[a-z0-9]+(?:[-_][a-z0-9]+)*", value):
        return ""
    return value


def _bad_table_text(value):
    return any(
        ord(_c) < 32 or 127 <= ord(_c) <= 159
        or ord(_c) == 0x200b
        or 0x2028 <= ord(_c) <= 0x202e
        or 0x2060 <= ord(_c) <= 0x2069
        or ord(_c) == 0xfeff
        for _c in value)


def _plain_table_label(value):
    if not isinstance(value, str) \
            or not 1 <= len(value) <= 40 \
            or value != value.strip() \
            or _bad_table_text(value):
        return ""
    return value


class TableLinkSerializer(_StrictBoolFieldsMixin, serializers.ModelSerializer):
    _STRICT_BOOL_FIELDS = ("is_active",)
    _TEXT_FIELDS = ("label", "slug")
    # POS-UX-42/47: open-order count per table, annotated by
    # TableLinkViewSet.get_queryset. Read-only; default 0 so a fresh
    # (unannotated) instance — e.g. a create response — still serializes.
    open_orders = serializers.IntegerField(read_only=True, default=0)
    # R10-04 / U6: the stored operational status (open/occupied/dirty/
    # reserved) — the source of truth the owner Tables page renders. READ-ONLY
    # on purpose: the sanctioned mutation path is StaffTableStatusView
    # (PATCH /staff/tables/<id>/status/), whose live-order guard refuses
    # open/reserved while live orders exist. Letting the generic tables
    # endpoint write status would bypass that guard and let a table be
    # marked clean under a live order.
    status = serializers.CharField(read_only=True)

    class Meta:
        model = TableLink
        fields = [
            "id",
            "label",
            "slug",
            "position",
            "is_active",
            "status",
            "open_orders",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ("created_at", "updated_at")
        extra_kwargs = {
            "slug": {"required": False, "allow_blank": True},
        }

    def validate_label(self, value):
        cleaned = (value or "").strip()
        if len(cleaned) < 1:
            raise serializers.ValidationError("Table label is required.")
        if len(cleaned) > 40:
            raise serializers.ValidationError("Table label must be 40 characters or fewer.")
        return cleaned

    def validate_slug(self, value):
        cleaned = slugify((value or "").strip())
        if not cleaned:
            raise serializers.ValidationError("Slug must contain letters or numbers.")
        return cleaned[:55]

    def _resolve_unique_slug(self, base_slug: str, instance_id=None) -> str:
        base = (base_slug or "table").strip("-") or "table"
        base = base[:55]
        # Single DB round-trip: fetch all slugs sharing the prefix, then check
        # candidates in memory instead of firing one query per iteration.
        qs = TableLink.objects.filter(slug__startswith=base)
        if instance_id is not None:
            qs = qs.exclude(pk=instance_id)
        existing = set(qs.values_list("slug", flat=True))
        for idx in range(1, 300):
            suffix = "" if idx == 1 else f"-{idx}"
            candidate = f"{base[: max(55 - len(suffix), 1)]}{suffix}"
            if candidate not in existing:
                return candidate
        raise serializers.ValidationError({"slug": "Unable to generate unique slug."})

    def create(self, validated_data):
        requested = validated_data.pop("slug", "")
        base = requested or slugify(validated_data.get("label", "")) or "table"
        validated_data["slug"] = self._resolve_unique_slug(base_slug=base)
        return super().create(validated_data)

    def update(self, instance, validated_data):
        # Slug is immutable after creation: changing it would break printed QR codes and
        # split historical orders (old orders carry the old table_slug; new ones the new slug).
        validated_data.pop("slug", None)
        return super().update(instance, validated_data)

    def to_representation(self, instance):
        # Next133 A: judge the raw stored identity, never
        # the CharField str()-coercion of it.
        # Next139 A fresh (next138 residual lead): slug/
        # label/status were belted here but is_active/
        # position/open_orders/id still served stored
        # garbage through DRF Boolean/Integer coercion --
        # a garbage truthy is_active ("yes"/1) read
        # active, a respelled position ("3"/3.9/True/-5)
        # read as a plain order, and a non-scalar
        # position crashed serialization. Plain write
        # shape only: exact True only is active, plain
        # non-negative int position/open_orders, plain
        # positive id; garbage reads inactive/zero.
        try:
            data = super().to_representation(instance)
        except (TypeError, ValueError, AttributeError):
            data = {}
        data["slug"] = _plain_table_slug(
            getattr(instance, "slug", None))
        data["label"] = _plain_table_label(
            getattr(instance, "label", None))
        _status = getattr(instance, "status", None)
        data["status"] = _status if _status in (
            "open", "occupied", "dirty", "reserved") else ""
        data["is_active"] = (
            getattr(instance, "is_active", None) is True)

        def _plain_count(value):
            if isinstance(value, bool) or not isinstance(
                    value, int) or not (
                    0 <= value <= 10 ** 9):
                return 0
            return value

        data["position"] = _plain_count(
            getattr(instance, "position", None))
        data["open_orders"] = _plain_count(
            getattr(instance, "open_orders", 0))
        _table_id = getattr(instance, "id", None)
        data["id"] = _table_id if (
            isinstance(_table_id, int)
            and not isinstance(_table_id, bool)
            and 1 <= _table_id <= 10 ** 18) else 0
        from datetime import datetime as _datetime_table

        for _field in ("created_at", "updated_at"):
            _value = getattr(instance, _field, None)
            if not isinstance(_value, _datetime_table):
                data[_field] = None
            elif _field not in data:
                data[_field] = _value.isoformat()
        return data


class HappyHourSerializer(_StrictBoolFieldsMixin, serializers.ModelSerializer):
    _TEXT_FIELDS = ("name",)
    """Owner-facing serializer for HappyHour CRUD.

    Validation rules (enforced here, not in the model):
    - name >= 2 chars.
    - days: non-empty list of unique ints in [0, 6].
    - percent_off: 1–90.
    - start_time != end_time.
    - At most 8 HappyHour rows per tenant on create.
    """

    category_ids = serializers.SerializerMethodField()

    class Meta:
        model = HappyHour
        fields = [
            "id",
            "name",
            "days",
            "start_time",
            "end_time",
            "percent_off",
            "category_ids",
            "is_active",
        ]

    def get_category_ids(self, instance) -> list:
        # Iterate the prefetched .all() cache (the viewset prefetch_related("categories"))
        # instead of .values_list(), which bypasses the prefetch and fires a query per row.
        return [c.id for c in instance.categories.all()]

    def to_internal_value(self, data):
        # Next82 A fresh (next81 residual): start_time/end_time went
        # through DRF TimeField parsing -- "16:00:30" /
        # "16:00:00.500" landed as a discount window shifted by
        # seconds never typed in the HH:MM form, and "6:00"
        # respelled the hour (days/percent_off/category_ids/
        # is_active already refuse respellings in this serializer).
        # Plain HH:MM only (the canonical HH:MM:00 round-trip form
        # with zero seconds/fraction still passes; a real time
        # with zero seconds still passes), refused before DRF
        # parses; absent (partial PATCH) unchanged.
        if isinstance(data, dict):
            from datetime import time as _time
            for _field in ("start_time", "end_time"):
                if _field not in data:
                    continue
                _val = data.get(_field)
                if isinstance(_val, _time):
                    _plain = (_val.second == 0
                              and _val.microsecond == 0)
                elif isinstance(_val, str):
                    _plain = bool(re.fullmatch(
                        r"([01][0-9]|2[0-3]):[0-5][0-9]"
                        r"(:00(\.0{1,6})?)?", _val))
                else:
                    _plain = False
                if not _plain:
                    raise serializers.ValidationError(
                        {_field: f"{_field} must be plain HH:MM."})
        # Next81 A fresh (next80 residual): is_active went through
        # DRF BooleanField coercion -- "false"/"true"/0/1/"0"/"1"
        # landed as an active flag never sent as a real bool
        # (sibling is_active doors require a real boolean; days/
        # percent_off/category_ids already refuse respellings in
        # this serializer). Real bool only, refused before DRF
        # coerces; absent (partial PATCH) unchanged.
        if isinstance(data, dict) and "is_active" in data \
                and not isinstance(data.get("is_active"), bool):
            raise serializers.ValidationError(
                {"is_active": "is_active must be a boolean."})
        # Next80 A fresh: percent_off went through DRF IntegerField
        # int() coercion -- 20.0, "+20", "020", "2_0" and
        # Arabic-Indic/fullwidth digits landed as a discount never
        # typed in plain form (days/category_ids already refuse
        # respellings in this serializer). Real int or plain ASCII
        # digit text (form lane) only, refused before DRF coerces.
        if isinstance(data, dict) and "percent_off" in data:
            _pct = data.get("percent_off")
            _plain = isinstance(_pct, int) \
                and not isinstance(_pct, bool)
            if isinstance(_pct, str):
                _plain = bool(re.fullmatch(
                    r"0|[1-9][0-9]*", _pct.strip()))
            if not _plain:
                raise serializers.ValidationError(
                    {"percent_off":
                     "percent_off must be a plain integer."})
        # Extract category_ids before DRF processes the rest (it is not a model field).
        self._category_ids_input = None
        if "category_ids" in data:
            self._category_ids_input = data.get("category_ids")
        return super().to_internal_value(data)

    def validate_name(self, value):
        value = (value or "").strip()
        if len(value) < 2:
            raise serializers.ValidationError("name must be at least 2 characters.")
        return value

    def validate_days(self, value):
        if not isinstance(value, list) or len(value) == 0:
            raise serializers.ValidationError("days must be a non-empty list.")
        for d in value:
            # Next78 A: bool is an int subclass -- True passed
            # as Tuesday. Real ints only.
            if isinstance(d, bool) or not isinstance(d, int) \
                    or d < 0 or d > 6:
                raise serializers.ValidationError("Each day must be an integer 0–6.")
        if len(set(value)) != len(value):
            raise serializers.ValidationError("days must not contain duplicates.")
        return value

    def validate_percent_off(self, value):
        if value < 1 or value > 90:
            raise serializers.ValidationError("percent_off must be between 1 and 90.")
        return value

    def validate(self, attrs):
        start = attrs.get("start_time")
        end = attrs.get("end_time")
        if start is not None and end is not None and start == end:
            raise serializers.ValidationError(
                {"end_time": "start_time and end_time must differ."}
            )
        # Validate category_ids when provided.
        cat_ids = getattr(self, "_category_ids_input", None)
        if cat_ids is not None:
            if not isinstance(cat_ids, list):
                raise serializers.ValidationError({"category_ids": "category_ids must be a list."})
            # Next79 A fresh (next78 residual): bool/float ids
            # (True == 1, 1.0 == 1) scoped the rule to category 1
            # never typed as an id, and a list/dict element could
            # crash the id__in query. Real int ids only, refused
            # before any query.
            if any(isinstance(i, bool) or not isinstance(i, int)
                   for i in cat_ids):
                raise serializers.ValidationError(
                    {"category_ids":
                     "category_ids must be a list of integer ids."})
            from .models import Category as _Cat
            valid_ids = set(_Cat.objects.filter(id__in=cat_ids).values_list("id", flat=True))
            bad = [i for i in cat_ids if i not in valid_ids]
            if bad:
                raise serializers.ValidationError({"category_ids": f"Unknown category ids: {bad}."})
        return attrs

    def validate_create_limit(self):
        """Call on create only. Raises ValidationError when the tenant already has 8 rules."""
        if HappyHour.objects.count() >= 8:
            raise serializers.ValidationError(
                {"non_field_errors": "Maximum of 8 happy-hour rules allowed per tenant."}
            )

    def create(self, validated_data):
        self.validate_create_limit()
        cat_ids = getattr(self, "_category_ids_input", None) or []
        instance = super().create(validated_data)
        if cat_ids:
            from .models import Category as _Cat
            instance.categories.set(_Cat.objects.filter(id__in=cat_ids))
        return instance

    def update(self, instance, validated_data):
        cat_ids = getattr(self, "_category_ids_input", None)
        instance = super().update(instance, validated_data)
        if cat_ids is not None:
            from .models import Category as _Cat
            instance.categories.set(_Cat.objects.filter(id__in=cat_ids))
        return instance


class _PlainDecimalField(serializers.DecimalField):
    """Plain exact decimal or refusal (next95 A, next94 residual).

    Stock DRF DecimalField parses respelled text -- underscore
    (1_0), exponent (1e1), Arabic-Indic digits -- storing a
    value never typed plain. Plain decimal text only for
    strings (padded plain text unchanged), JSON numbers
    unchanged, exact to the column precision (sub-precision
    refused, never rounded). Same shape as QuantizedMoneyField
    at the field's own decimal_places.
    """

    def to_internal_value(self, data):
        if isinstance(data, bool) or isinstance(
                data, (list, tuple, dict)):
            self.fail("invalid")
        if isinstance(data, str):
            _text = data.strip()
            _body = _text[1:] if _text[:1] in "+-" else _text
            if not _text.isascii() or _body.count(".") > 1 \
                    or not _body.replace(".", "", 1).isdigit():
                self.fail("invalid")
        try:
            _parsed = Decimal(str(data).strip())
            _quantum = Decimal(1).scaleb(-self.decimal_places)
            if not _parsed.is_finite() \
                    or _parsed != _parsed.quantize(_quantum):
                self.fail("invalid")
        except (InvalidOperation, ValueError, TypeError):
            self.fail("invalid")
        return super().to_internal_value(_parsed)


class IngredientSerializer(_StrictBoolFieldsMixin, serializers.ModelSerializer):
    _STRICT_BOOL_FIELDS = ("is_active",)
    _TEXT_FIELDS = ("name", "unit")
    is_low_stock = serializers.SerializerMethodField()
    # Next95 A: explicit plain lanes (see _PlainDecimalField);
    # required/allow_null mirror the model defaults/nulls.
    stock_quantity = _PlainDecimalField(
        max_digits=12, decimal_places=3, required=False)
    low_stock_threshold = _PlainDecimalField(
        max_digits=12, decimal_places=3, required=False,
        allow_null=True)
    cost_per_unit = _PlainDecimalField(
        max_digits=10, decimal_places=4, required=False,
        allow_null=True)

    class Meta:
        model = Ingredient
        fields = [
            "id", "name", "unit", "stock_quantity", "low_stock_threshold",
            "cost_per_unit", "is_active", "is_low_stock", "created_at", "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at", "is_low_stock"]

    def get_is_low_stock(self, obj):
        if obj.low_stock_threshold is None:
            return False
        return obj.stock_quantity <= obj.low_stock_threshold


class RecipeLineSerializer(serializers.ModelSerializer):
    # Next95 A fresh: same plain lane as the recipe POST belt.
    quantity = _PlainDecimalField(max_digits=10, decimal_places=3)
    ingredient_name = serializers.CharField(source="ingredient.name", read_only=True)
    ingredient_unit = serializers.CharField(source="ingredient.unit", read_only=True)

    class Meta:
        model = RecipeLine
        fields = ["id", "dish_id", "ingredient", "ingredient_name", "ingredient_unit", "quantity"]
        read_only_fields = ["id", "dish_id", "ingredient_name", "ingredient_unit"]


class DrawerAmountSerializer(serializers.Serializer):
    """RISK SER-1: validates the money input of DrawerTransactionView.

    ``amount`` uses ``QuantizedMoneyField(max_digits=10)`` matching the ``DrawerTransaction.amount``
    column width, so an oversized amount is a clean 400 instead of the previous DB-overflow 500,
    while every value the legacy ``Decimal(str(x)).quantize(...)`` + ``<= 0`` guard accepted still
    validates identically. ``kind`` (an enum, already gated inline with a whitespace-tolerant
    check) and ``reason`` (freeform, truncated) stay view-side — SER-1 targets the money field.
    """

    amount = QuantizedMoneyField(max_digits=10, decimal_places=2, min_value=Decimal("0.01"))
