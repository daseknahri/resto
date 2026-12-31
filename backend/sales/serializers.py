from django.utils import timezone
from rest_framework import serializers

from config.drf_fields import (
    QuantizedMoneyField,
    StrictCharField,
    StrictDateTimeField,
    StrictModelSerializer,
)
from tenancy.models import Plan, Tenant
from tenancy.tiering import (
    canonical_plan_code,
    external_plan_code,
    is_valid_plan_feature_flag_key,
    is_plan_upgrade,
    normalize_plan_feature_flag_key,
    plan_display_name,
    plan_not_sellable_reason,
    plan_entitlements,
    plan_feature_flag_catalog,
)

from .models import AdminAuditLog, Lead, ProvisioningJob, ReservationReminder, ReservationTimelineEvent, TierUpgradeRequest
from .redaction import redact_tokens, redact_tokens_in
from .sla import reservation_sla_snapshot


class _StrictIdField(serializers.IntegerField):
    """Next56 B carried: bulk/reminder ids had no bigint bound, so
    a >2**63-1 id reached id__in and overflowed Postgres as a
    500, and DRF int() parsed an Arabic-Indic digit string onto a
    real reservation/reminder. Positive bigint ids only; ASCII
    digit strings canonicalise, everything else refuses."""

    def __init__(self, **kwargs):
        kwargs.setdefault("min_value", 1)
        kwargs.setdefault("max_value", 2 ** 63 - 1)
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        if isinstance(data, bool) or not isinstance(data, (int, str)):
            self.fail("invalid")
        if isinstance(data, str):
            text = data.strip()
            if not (text and len(text) <= 19 and text.isascii()
                    and text.isdigit()):
                self.fail("invalid")
        return super().to_internal_value(data)


class _StrictBoolField(serializers.BooleanField):
    """Next83 A fresh (next82 residual): the writable sales booleans
    went through DRF BooleanField coercion, so "false"/"true"/0/1/
    "0"/"1" respelled the flag -- a bulk reminder could silently
    widen/narrow its audience and a plan feature flag could flip on
    a string never typed as a boolean (HappyHour is_active already
    requires a real boolean). Real booleans only."""

    def to_internal_value(self, data):
        if not isinstance(data, bool):
            self.fail("invalid")
        return data


# Next123 A fresh (next122 residual): the sales serializer
# name/source/phone lanes refuse C0/DEL/C1 + invisible
# bidi/format controls (next104/105), but the other
# writable sales serializer text lanes never had that
# belt -- lead notes, patch table_slug, timeline note,
# reminder-result error, lifecycle reason, feature-flag
# config text and tier-upgrade note/reason/payment text
# stored them verbatim, spoofing the admin console /
# printed receipt identity. They refuse like the name
# lane; multiline notes keep newline/tab, and ZWNJ/ZWJ
# + LRM/RLM/ALM script marks stay allowed.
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


def _refuse_bad_text(value, label, multiline=False):
    if _bad_text(value, multiline=multiline):
        raise serializers.ValidationError(
            f"{label} must be plain text.")
    return value


def validate_reservation_booked_for(value):
    """Reservation time sanity (only runs when a booking time is supplied — plain
    acquisition leads have no booked_for). Stops past-dated and absurd-horizon bookings
    that would pollute the reservation list + reminder queue. Shared by the create path
    (LeadSerializer) and the owner drag-to-reschedule path (OwnerReservationRescheduleSerializer)
    so there is one rule, not two that can drift."""
    if value is None:
        return value
    from datetime import timedelta as _td
    from django.utils import timezone as _tz
    now = _tz.now()
    if value < now - _td(minutes=2):  # small grace for client/clock skew
        raise serializers.ValidationError("Please choose a time in the future.")
    if value > now + _td(days=180):
        raise serializers.ValidationError("Reservations can be made up to 180 days ahead.")
    return value


class ReservationSlaSerializerMixin:
    def _reservation_sla(self, obj):
        now = self.context.get("_reservation_sla_now")
        if now is None:
            now = timezone.now()
            self.context["_reservation_sla_now"] = now
        return reservation_sla_snapshot(
            source=getattr(obj, "source", ""),
            status=getattr(obj, "status", ""),
            created_at=getattr(obj, "created_at", None),
            now=now,
        )

    def get_follow_up_due_at(self, obj):
        return self._reservation_sla(obj)["follow_up_due_at"]

    def get_sla_state(self, obj):
        return self._reservation_sla(obj)["sla_state"]

    def get_sla_minutes_overdue(self, obj):
        return self._reservation_sla(obj)["sla_minutes_overdue"]


class ReservationReminderStatsSerializerMixin:
    def get_last_reminder_status(self, obj):
        return getattr(obj, "last_reminder_status", "") or ""

    def get_last_reminder_at(self, obj):
        return getattr(obj, "last_reminder_at", None)

    def get_last_reminder_failure_reason(self, obj):
        return getattr(obj, "last_reminder_failure_reason", "") or ""

    def _safe_count(self, obj, attr_name: str):
        value = getattr(obj, attr_name, 0)
        try:
            return max(0, int(value or 0))
        except (TypeError, ValueError):
            return 0

    def get_reminder_count(self, obj):
        return self._safe_count(obj, "reminder_count")

    def get_reminder_opened_count(self, obj):
        return self._safe_count(obj, "reminder_opened_count")

    def get_reminder_failed_count(self, obj):
        return self._safe_count(obj, "reminder_failed_count")


# Heavy39 B+D: stock ModelSerializer int lanes (party_size) parsed
# Arabic-Indic/underscore spellings onto a real party size --
# the last unswept serializer surface (heavy38-B residual).
class LeadSerializer(ReservationSlaSerializerMixin, ReservationReminderStatsSerializerMixin, StrictModelSerializer):
    plan_code = StrictCharField(required=False, allow_blank=True, allow_null=True, max_length=50)
    # R10-06: read-only -- the table is resolved in LeadViewSet.create (the
    # tenant-schema TableLink lookup cannot run inside serializer validation,
    # which also serves platform-admin contexts in the public schema).
    table_slug = serializers.SerializerMethodField()
    table_label = serializers.SerializerMethodField()
    # Next128 A fresh: CharField trimmed a whitespace hp
    # to empty before validate; exact-empty only.
    hp = serializers.CharField(write_only=True, required=False, allow_blank=True, trim_whitespace=False)
    tenant_slug = serializers.CharField(source="tenant.slug", read_only=True)
    follow_up_due_at = serializers.SerializerMethodField()
    sla_state = serializers.SerializerMethodField()
    sla_minutes_overdue = serializers.SerializerMethodField()
    last_reminder_status = serializers.SerializerMethodField()
    last_reminder_at = serializers.SerializerMethodField()
    last_reminder_failure_reason = serializers.SerializerMethodField()
    reminder_count = serializers.SerializerMethodField()
    reminder_opened_count = serializers.SerializerMethodField()
    reminder_failed_count = serializers.SerializerMethodField()

    class Meta:
        model = Lead
        fields = [
            "id",
            "name",
            "email",
            "phone",
            "source",
            "notes",
            "booked_for",
            "party_size",
            "table_slug",
            "table_label",
            "tenant_slug",
            "status",
            "plan_code",
            "archived_at",
            "onboarded_at",
            "hp",
            "created_at",
            "follow_up_due_at",
            "sla_state",
            "sla_minutes_overdue",
            "last_reminder_status",
            "last_reminder_at",
            "last_reminder_failure_reason",
            "reminder_count",
            "reminder_opened_count",
            "reminder_failed_count",
        ]
        read_only_fields = ("status", "archived_at", "onboarded_at", "created_at")

    def get_table_slug(self, obj):
        return getattr(obj, "table_slug", "") or ""

    def get_table_label(self, obj):
        return getattr(obj, "table_label", "") or ""

    def validate_booked_for(self, value):
        return validate_reservation_booked_for(value)

    def validate_name(self, value):
        # Next104 A residual: the lead-create / provision name
        # lane trimmed edges only, so control characters inside
        # the name were stored verbatim -- an internal newline
        # lands in the customer-facing lead name and a NUL byte
        # crashes Lead creation on Postgres. Signup names got
        # this belt in next103 A; the lead name missed it.
        # Plain text only; the edge-trim house shape stays.
        if any(ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff for _c in value):
            raise serializers.ValidationError(
                "Name must be plain text.")
        return value

    def validate_source(self, value):
        # Next105 A residual: source/phone stored control
        # characters verbatim (the name lane got this belt in
        # next104 A) -- an internal newline lands in the
        # customer-facing source/phone and a NUL byte crashes
        # Lead creation on Postgres. Plain text only; the
        # edge-trim house shape stays. (OwnerReservation
        # Serializer is read-only on every field: no write lane.)
        if any(ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff for _c in value):
            raise serializers.ValidationError(
                "Source must be plain text.")
        return value

    def validate_phone(self, value):
        if any(ord(_c) < 32 or 127 <= ord(_c) <= 159 or ord(_c) == 0x200b or 0x2028 <= ord(_c) <= 0x202e or 0x2060 <= ord(_c) <= 0x2069 or ord(_c) == 0xfeff for _c in value):
            raise serializers.ValidationError(
                "Phone must be plain text.")
        return value

    def validate_notes(self, value):
        return _refuse_bad_text(value, "Notes", multiline=True)

    def validate_email(self, value):
        return _refuse_bad_text(value, "Email")

    def validate(self, attrs):
        if attrs.get("hp"):
            raise serializers.ValidationError("Invalid submission")
        if not attrs.get("email") and not attrs.get("phone"):
            raise serializers.ValidationError("Email or phone is required")

        raw_plan_code = attrs.pop("plan_code", None)
        if raw_plan_code not in (None, ""):
            canonical = canonical_plan_code(raw_plan_code)
            try:
                attrs["plan"] = Plan.objects.get(code=canonical)
            except Plan.DoesNotExist as exc:
                raise serializers.ValidationError({"plan_code": "Invalid plan selection"}) from exc

        attrs.pop("hp", None)
        return attrs

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["plan_code"] = external_plan_code(getattr(getattr(instance, "plan", None), "code", "")) or ""
        return data


class OwnerReservationSerializer(ReservationSlaSerializerMixin, ReservationReminderStatsSerializerMixin, StrictModelSerializer):
    tenant_slug = serializers.CharField(source="tenant.slug", read_only=True)
    # R10-06: the assigned table, if any (SerializerMethodField so stub Lead
    # rows in the mocked detail-view tests -- which carry no table attrs --
    # still serialise).
    table_slug = serializers.SerializerMethodField()
    table_label = serializers.SerializerMethodField()
    follow_up_due_at = serializers.SerializerMethodField()
    sla_state = serializers.SerializerMethodField()
    sla_minutes_overdue = serializers.SerializerMethodField()
    last_reminder_status = serializers.SerializerMethodField()
    last_reminder_at = serializers.SerializerMethodField()
    last_reminder_failure_reason = serializers.SerializerMethodField()
    reminder_count = serializers.SerializerMethodField()
    reminder_opened_count = serializers.SerializerMethodField()
    reminder_failed_count = serializers.SerializerMethodField()

    class Meta:
        model = Lead
        fields = [
            "id",
            "name",
            "email",
            "phone",
            "source",
            "status",
            "notes",
            "booked_for",
            "party_size",
            "table_slug",
            "table_label",
            "tenant_slug",
            "created_at",
            "updated_at",
            "follow_up_due_at",
            "sla_state",
            "sla_minutes_overdue",
            "last_reminder_status",
            "last_reminder_at",
            "last_reminder_failure_reason",
            "reminder_count",
            "reminder_opened_count",
            "reminder_failed_count",
        ]
        read_only_fields = fields

    def get_table_slug(self, obj):
        return getattr(obj, "table_slug", "") or ""

    def get_table_label(self, obj):
        return getattr(obj, "table_label", "") or ""


class OwnerReservationUpdateSerializer(serializers.Serializer):
    status = serializers.ChoiceField(
        choices=(
            Lead.Status.NEW,
            Lead.Status.CONTACTED,
            Lead.Status.WON,
            Lead.Status.LOST,
            Lead.Status.NO_SHOW,
        )
    )


class OwnerReservationRescheduleSerializer(serializers.Serializer):
    # A reschedule always targets a concrete time — allow_null=False rejects a stray
    # null that would silently un-schedule the reservation (the frontend never sends one).
    booked_for = StrictDateTimeField(required=True, allow_null=False)

    def validate_booked_for(self, value):
        return validate_reservation_booked_for(value)


class OwnerReservationPatchSerializer(serializers.Serializer):
    """PATCH /api/owner/reservations/<id>/ -- reschedule and/or assign a table (R10-06).

    Either field may be sent alone; at least one must be present. booked_for
    keeps the reschedule rules (present-but-null is rejected, same as
    OwnerReservationRescheduleSerializer -- a stray null must never silently
    un-schedule a reservation). table_slug is the TableLink slug to assign;
    "" or null clears the assignment. No capacity check on assignment: the
    owner is explicitly choosing the table, and party-size-vs-capacity is
    advisory here (the slot capacity guard still runs at booking time).
    """

    booked_for = StrictDateTimeField(required=False, allow_null=False)
    table_slug = StrictCharField(required=False, allow_blank=True, allow_null=True, max_length=55)

    def validate_booked_for(self, value):
        return validate_reservation_booked_for(value)

    def validate_table_slug(self, value):
        return _refuse_bad_text(value, "Table slug")

    def validate(self, attrs):
        if "booked_for" not in attrs and "table_slug" not in attrs:
            raise serializers.ValidationError("Provide booked_for and/or table_slug.")
        if "table_slug" in attrs:
            attrs["table_slug"] = (attrs.get("table_slug") or "").strip().lower()
        return attrs


class OwnerReservationBulkUpdateSerializer(serializers.Serializer):
    ids = serializers.ListField(child=_StrictIdField(), allow_empty=False, max_length=200)
    status = serializers.ChoiceField(
        choices=(
            Lead.Status.NEW,
            Lead.Status.CONTACTED,
            Lead.Status.WON,
            Lead.Status.LOST,
            Lead.Status.NO_SHOW,
        )
    )

    def validate_ids(self, value):
        deduped = []
        seen = set()
        for item in value:
            if item in seen:
                continue
            seen.add(item)
            deduped.append(item)
        if not deduped:
            raise serializers.ValidationError("At least one reservation id is required.")
        return deduped


class OwnerReservationBulkReminderSerializer(serializers.Serializer):
    ids = serializers.ListField(child=_StrictIdField(), allow_empty=False, max_length=200)
    require_failed_last_reminder = _StrictBoolField(required=False, default=False)

    def validate_ids(self, value):
        deduped = []
        seen = set()
        for item in value:
            if item in seen:
                continue
            seen.add(item)
            deduped.append(item)
        if not deduped:
            raise serializers.ValidationError("At least one reservation id is required.")
        return deduped


class ReservationTimelineEventSerializer(StrictModelSerializer):
    actor_username = serializers.CharField(source="actor.username", read_only=True)

    class Meta:
        model = ReservationTimelineEvent
        fields = [
            "id",
            "action",
            "note",
            "previous_status",
            "new_status",
            "actor_username",
            "created_at",
        ]
        read_only_fields = fields


class ReservationTimelineCreateSerializer(serializers.Serializer):
    note = StrictCharField(max_length=1500, allow_blank=False)

    def validate_note(self, value):
        return _refuse_bad_text(value, "Note", multiline=True)


class ReservationReminderSerializer(StrictModelSerializer):
    class Meta:
        model = ReservationReminder
        fields = [
            "id",
            "channel",
            "status",
            "phone",
            "message",
            "whatsapp_link",
            "failure_reason",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class ReservationReminderResultSerializer(serializers.Serializer):
    reminder_id = _StrictIdField()
    status = serializers.ChoiceField(
        choices=(
            ReservationReminder.Statuses.OPENED,
            ReservationReminder.Statuses.FAILED,
        )
    )
    error = serializers.CharField(required=False, allow_blank=True)
    # No max_length here on purpose: the view truncates to the 255-char
    # storage limit (ReservationReminder.failure_reason) instead of
    # rejecting over-long input with a 400 (Run 8 S1-D, B-07).

    def validate_error(self, value):
        return _refuse_bad_text(value, "Error", multiline=True)


class OwnerReservationBulkReminderResultItemSerializer(serializers.Serializer):
    lead_id = _StrictIdField()
    reminder_id = _StrictIdField()
    status = serializers.ChoiceField(
        choices=(
            ReservationReminder.Statuses.OPENED,
            ReservationReminder.Statuses.FAILED,
        )
    )
    error = serializers.CharField(required=False, allow_blank=True)
    # No max_length here on purpose: the view truncates to the 255-char
    # storage limit (ReservationReminder.failure_reason) instead of
    # rejecting over-long input with a 400 (Run 8 S1-D, B-07).

    def validate_error(self, value):
        return _refuse_bad_text(value, "Error", multiline=True)


class OwnerReservationBulkReminderResultSerializer(serializers.Serializer):
    items = OwnerReservationBulkReminderResultItemSerializer(many=True, allow_empty=False, max_length=200)


class ProvisioningJobSerializer(StrictModelSerializer):
    tenant_slug = serializers.CharField(source="tenant.slug", read_only=True)
    lead_name = serializers.CharField(source="lead.name", read_only=True)
    # A2-47: the lead id the job belongs to — the console's Retry re-runs
    # provision_lead for this lead (idempotent-safe, see services.py).
    lead_id = serializers.ReadOnlyField()
    # Logs are masked at write time; this also masks rows written before that
    # (raw activation URLs / WhatsApp links) without rewriting stored data.
    log = serializers.SerializerMethodField()

    class Meta:
        model = ProvisioningJob
        fields = ["id", "lead_id", "lead_name", "tenant_slug", "status", "log", "created_at", "updated_at"]

    def get_log(self, obj):
        return redact_tokens(obj.log or "")


class AdminAuditLogSerializer(StrictModelSerializer):
    actor_username = serializers.CharField(source="actor.username", read_only=True)
    tenant_slug = serializers.CharField(source="tenant.slug", read_only=True)
    lead_name = serializers.CharField(source="lead.name", read_only=True)
    # Same defensive mask for historical ACTIVATION_RESENT / ONBOARDING_PACKAGE_SENT
    # rows, whose metadata stored the raw activation URL.
    metadata = serializers.SerializerMethodField()

    def get_metadata(self, obj):
        return redact_tokens_in(obj.metadata or {})

    class Meta:
        model = AdminAuditLog
        fields = [
            "id",
            "action",
            "actor_username",
            "tenant_slug",
            "lead_name",
            "target_repr",
            "ip_address",
            "metadata",
            "created_at",
        ]


class AdminTenantSerializer(StrictModelSerializer):
    owner_username = serializers.CharField(source="owner.username", read_only=True)
    plan_code = serializers.SerializerMethodField()
    plan_name = serializers.SerializerMethodField()
    primary_domain = serializers.SerializerMethodField()

    class Meta:
        model = Tenant
        fields = [
            "id",
            "name",
            "slug",
            "schema_name",
            "is_active",
            "lifecycle_status",
            "suspended_at",
            "canceled_at",
            "canceled_reason",
            "owner_username",
            "plan_code",
            "plan_name",
            "primary_domain",
            "float_balance",
        ]

    def get_plan_code(self, obj):
        return external_plan_code(getattr(getattr(obj, "plan", None), "code", ""))

    def get_plan_name(self, obj):
        plan = getattr(obj, "plan", None)
        return plan_display_name(getattr(plan, "code", ""), fallback=getattr(plan, "name", ""))

    def get_primary_domain(self, obj):
        # Next130 A: garbage stored domain reads blank.
        from config.brand import plain_stored_host

        annotated = getattr(obj, "primary_domain_value", None)
        if annotated is not None:
            return plain_stored_host(annotated)
        domains = getattr(obj, "domains", None)
        if domains is None:
            return ""
        primary = domains.filter(is_primary=True).first()
        if primary:
            return plain_stored_host(
                getattr(primary, "domain", ""))
        fallback = domains.order_by("id").first()
        return plain_stored_host(
            getattr(fallback, "domain", "")) if fallback else ""


class TenantLifecycleUpdateSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=("suspend", "reactivate", "cancel"))
    reason = StrictCharField(required=False, allow_blank=True, max_length=255)

    def validate_reason(self, value):
        return _refuse_bad_text(value, "Reason")

    def validate(self, attrs):
        action = attrs.get("action")
        reason = (attrs.get("reason") or "").strip()
        if action == "cancel" and not reason:
            raise serializers.ValidationError({"reason": "Cancel action requires a reason."})
        attrs["reason"] = reason
        return attrs


class AdminPlanFeatureFlagItemSerializer(serializers.Serializer):
    key = StrictCharField(max_length=100)
    enabled = _StrictBoolField()
    config = serializers.JSONField(required=False, allow_null=True)

    def validate_key(self, value):
        normalized = normalize_plan_feature_flag_key(value)
        if not normalized:
            raise serializers.ValidationError("Feature flag key is required.")
        if not is_valid_plan_feature_flag_key(normalized):
            raise serializers.ValidationError("Unknown feature flag key.")
        return normalized

    def validate_config(self, value):
        if value is None:
            return None
        if not isinstance(value, (dict, list)):
            raise serializers.ValidationError("Feature flag config must be an object or array.")

        def _bad_config_text(node, depth=0):
            if depth > 20:
                return True
            if isinstance(node, str):
                return _bad_text(node)
            if isinstance(node, dict):
                return any(_bad_text(_k)
                           or _bad_config_text(_v, depth + 1)
                           for _k, _v in node.items())
            if isinstance(node, list):
                return any(_bad_config_text(_v, depth + 1)
                           for _v in node)
            return False

        if _bad_config_text(value):
            raise serializers.ValidationError(
                "Feature flag config must be plain text.")
        return value


class AdminPlanFeatureFlagUpdateSerializer(serializers.Serializer):
    feature_flags = AdminPlanFeatureFlagItemSerializer(many=True, allow_empty=False, max_length=100)

    def validate_feature_flags(self, value):
        deduped = []
        seen = set()
        for row in value:
            key = row["key"]
            if key in seen:
                continue
            seen.add(key)
            deduped.append(row)
        if not deduped:
            raise serializers.ValidationError("At least one feature flag update is required.")
        return deduped


class AdminPlanFeatureFlagPlanSerializer(serializers.Serializer):
    plan_code = serializers.CharField()
    plan_name = serializers.CharField()
    plan_tier_code = serializers.CharField()
    plan_tier_name = serializers.CharField()
    plan_is_active = serializers.BooleanField()
    feature_flags = serializers.ListField(child=serializers.DictField())

    @staticmethod
    def from_plan(plan: Plan, *, flags=None):
        catalog_rows = plan_feature_flag_catalog()
        catalog_by_key = {row["key"]: row for row in catalog_rows}

        flags = flags or []
        existing = {}
        for item in flags:
            key = normalize_plan_feature_flag_key(getattr(item, "key", ""))
            if not key:
                continue
            existing[key] = {
                "enabled": bool(getattr(item, "enabled", False)),
                "config": getattr(item, "config", None),
            }

        rendered_flags = []
        for catalog_item in catalog_rows:
            key = catalog_item["key"]
            state = existing.get(key, {"enabled": False, "config": None})
            rendered_flags.append(
                {
                    "key": key,
                    "label": catalog_item.get("label", key.replace("_", " ").title()),
                    "description": catalog_item.get("description", ""),
                    "enabled": bool(state.get("enabled", False)),
                    "config": state.get("config"),
                }
            )

        # Keep unknown keys visible for support/debugging even if no longer cataloged.
        for key in sorted(existing.keys()):
            if key in catalog_by_key:
                continue
            state = existing[key]
            rendered_flags.append(
                {
                    "key": key,
                    "label": key.replace("_", " ").title(),
                    "description": "Custom legacy flag",
                    "enabled": bool(state.get("enabled", False)),
                    "config": state.get("config"),
                }
            )

        return {
            "plan_code": external_plan_code(getattr(plan, "code", "")),
            "plan_name": getattr(plan, "name", ""),
            "plan_tier_code": external_plan_code(getattr(plan, "code", "")),
            "plan_tier_name": plan_display_name(getattr(plan, "code", ""), fallback=getattr(plan, "name", "")),
            "plan_is_active": bool(getattr(plan, "is_active", True)),
            "feature_flags": rendered_flags,
        }


class TierUpgradeRequestSerializer(StrictModelSerializer):
    tenant_slug = serializers.CharField(source="tenant.slug", read_only=True)
    requester_username = serializers.CharField(source="requester.username", read_only=True)
    approved_by_username = serializers.CharField(source="approved_by.username", read_only=True)
    current_plan_code = serializers.SerializerMethodField()
    current_plan_name = serializers.SerializerMethodField()
    target_plan_code = serializers.SerializerMethodField()
    target_plan_name = serializers.SerializerMethodField()
    target_plan_is_active = serializers.BooleanField(source="target_plan.is_active", read_only=True)
    # Live approval quote for PENDING requests (21 Dec P1-next A): the
    # admin approve prompt is prefilled with exactly what decide() will
    # require today (arrears base + prorated difference), instead of
    # discovering it from a refusal toast. Resolved requests: null.
    proration_quote = serializers.SerializerMethodField()

    class Meta:
        model = TierUpgradeRequest
        fields = [
            "id",
            "tenant_slug",
            "status",
            "current_plan_code",
            "current_plan_name",
            "target_plan_code",
            "target_plan_name",
            "target_plan_is_active",
            "proration_quote",
            "payment_method",
            "payment_reference",
            "invoice_amount",
            "invoice_currency",
            "customer_note",
            "admin_note",
            "requester_username",
            "approved_by_username",
            "requested_at",
            "decided_at",
            "updated_at",
        ]

    def get_current_plan_code(self, obj):
        return external_plan_code(getattr(getattr(obj, "current_plan", None), "code", ""))

    def get_current_plan_name(self, obj):
        plan = getattr(obj, "current_plan", None)
        return plan_display_name(getattr(plan, "code", ""), fallback=getattr(plan, "name", ""))

    def get_target_plan_code(self, obj):
        return external_plan_code(getattr(getattr(obj, "target_plan", None), "code", ""))

    def get_target_plan_name(self, obj):
        plan = getattr(obj, "target_plan", None)
        return plan_display_name(getattr(plan, "code", ""), fallback=getattr(plan, "name", ""))

    def get_proration_quote(self, obj):
        if getattr(obj, "status", None) != TierUpgradeRequest.Status.PENDING:
            return None
        tenant = getattr(obj, "tenant", None)
        target_plan = getattr(obj, "target_plan", None)
        if tenant is None or target_plan is None:
            return None
        if plan_not_sellable_reason(target_plan) is not None:
            return None
        # Effective current plan, exactly as decide() computes it: a
        # menu-only tenant may sit on a higher Plan row while paying
        # the starter product.
        current_plan = getattr(tenant, "plan", None) or getattr(obj, "current_plan", None)
        try:
            from tenancy.menu_only import tenant_menu_only_mode

            if tenant_menu_only_mode(tenant) and getattr(current_plan, "code", "") != "starter":
                current_plan = Plan.objects.filter(code="starter").first() or current_plan
        except Exception:
            pass
        if current_plan is None:
            return None
        from .billing import serialize_proration_quote, upgrade_proration_quote

        try:
            return serialize_proration_quote(
                upgrade_proration_quote(tenant, current_plan, target_plan)
            )
        except ValueError:
            return None


class TierUpgradeRequestCreateSerializer(serializers.Serializer):
    target_plan_code = StrictCharField()
    payment_method = StrictCharField(required=False, allow_blank=True, default="cash", max_length=24)
    payment_reference = StrictCharField(required=False, allow_blank=True, max_length=120)
    customer_note = StrictCharField(required=False, allow_blank=True, max_length=1500)

    def validate_target_plan_code(self, value):
        canonical = canonical_plan_code(value)
        try:
            plan = Plan.objects.get(code=canonical)
        except Plan.DoesNotExist as exc:
            raise serializers.ValidationError("Invalid plan selection.") from exc
        return plan

    def validate_payment_reference(self, value):
        return _refuse_bad_text(value, "Payment reference")

    def validate_customer_note(self, value):
        return _refuse_bad_text(value, "Customer note",
                                multiline=True)

    def validate_payment_method(self, value):
        method = (value or "cash").strip().lower()
        # Cash / bank transfer only (22 Dec next7 A): "other" was
        # accepted here, then approval silently recorded the money
        # as cash -- cash-in-hand and bank receipts reconciled wrong.
        if method not in {"cash", "bank_transfer"}:
            raise serializers.ValidationError("Unsupported payment method.")
        return method

    def validate(self, attrs):
        tenant = self.context.get("tenant")
        current_plan = getattr(tenant, "plan", None)
        target_plan = attrs.get("target_plan_code")
        if target_plan is None:
            raise serializers.ValidationError({"target_plan_code": "Target plan is required."})
        if current_plan is None:
            raise serializers.ValidationError("Current tenant plan is missing.")
        _menu_only = False
        try:
            from tenancy.menu_only import tenant_menu_only_mode
            _menu_only = tenant_menu_only_mode(tenant)
        except Exception:
            pass
        _current_code = "starter" if _menu_only else getattr(current_plan, "code", "")
        if not is_plan_upgrade(_current_code, getattr(target_plan, "code", "")):
            raise serializers.ValidationError(
                {"target_plan_code": "Target plan must be a higher tier than your current plan."}
            )
        attrs["target_plan"] = target_plan
        attrs.pop("target_plan_code", None)
        return attrs


class TierUpgradeDecisionSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=("approve", "reject"))
    admin_note = StrictCharField(required=False, allow_blank=True, max_length=1500)
    payment_reference = StrictCharField(required=False, allow_blank=True, max_length=120)
    # invoice_amount: set when approving so the owner can download a receipt without a
    # manual Django-admin edit (OPS-5 G). Optional; ignored on reject.
    # RISK SER-1: QuantizedMoneyField pre-quantizes over-precision input (matching the
    # legacy hand-rolled money parse) instead of rejecting it outright — see drf_fields.py.
    invoice_amount = QuantizedMoneyField(
        required=False, allow_null=True, max_digits=10, decimal_places=2
    )
    invoice_currency = StrictCharField(required=False, allow_blank=True, max_length=8)

    def validate_admin_note(self, value):
        return _refuse_bad_text(value, "Admin note",
                                multiline=True)

    def validate_payment_reference(self, value):
        return _refuse_bad_text(value, "Payment reference")

    def validate_invoice_currency(self, value):
        return _refuse_bad_text(value, "Invoice currency")


class TierUpgradeTargetSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()
    is_active = serializers.BooleanField()
    price_monthly = serializers.CharField(allow_null=True, required=False)
    currency = serializers.CharField(required=False)
    billing_period = serializers.CharField(required=False)
    ordering_mode = serializers.CharField()
    can_order = serializers.BooleanField()
    can_checkout = serializers.BooleanField()
    can_whatsapp_order = serializers.BooleanField()
    max_languages = serializers.IntegerField()
    max_dishes = serializers.IntegerField()
    max_staff_accounts = serializers.IntegerField()
    can_request = serializers.BooleanField()
    can_request_reason = serializers.CharField(allow_null=True, required=False)
    is_sellable = serializers.BooleanField(required=False)
    product_code = serializers.CharField(required=False)
    price_status = serializers.CharField(required=False)

    @staticmethod
    def from_plan(plan: Plan, *, can_request: bool = True, can_request_reason: str | None = None):
        entitlements = plan_entitlements(plan)
        # P0-3 (21 Dec 2026): an inactive or unpriced tier is never
        # requestable, whatever the caller computed -- the reason code
        # tells the UI to badge it Soon / Price TBD instead of letting
        # the owner request a product Kepoli will not sell.
        sellable_reason = plan_not_sellable_reason(plan)
        if sellable_reason is not None:
            can_request = False
            can_request_reason = sellable_reason
        elif not can_request and can_request_reason is None:
            can_request_reason = "pending_request_exists"
        return {
            "code": entitlements["tier_code"],
            "name": entitlements["tier_name"],
            "is_active": entitlements["is_active"],
            "price_monthly": (
                str(plan.price_monthly)
                if getattr(plan, "price_monthly", None) is not None
                else None
            ),
            "currency": getattr(plan, "currency", "") or "MAD",
            "billing_period": getattr(plan, "billing_period", "") or "monthly",
            "ordering_mode": entitlements["ordering_mode"],
            "can_order": entitlements["can_order"],
            "can_checkout": entitlements["can_checkout"],
            "can_whatsapp_order": entitlements["can_whatsapp_order"],
            "max_languages": entitlements["max_languages"],
            "max_dishes": entitlements.get("max_dishes", 0),
            "max_staff_accounts": entitlements.get("max_staff_accounts", 0),
            "can_request": bool(can_request),
            "can_request_reason": can_request_reason,
            "is_sellable": sellable_reason is None,
            "product_code": entitlements.get("product_code", ""),
            "price_status": entitlements.get("product_price_status", ""),
        }
