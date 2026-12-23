from decimal import Decimal

from django.db import models
from django_tenants.models import DomainMixin, TenantMixin


class Plan(models.Model):
    # Canonical codes + accepted aliases (tenancy.tiering.PLAN_CODE_CANONICAL).
    # Constraining the field stops a typo'd admin-created code from existing
    # at all; product_code_for_plan additionally fails closed on unknowns.
    CODE_CHOICES = [
        ("starter", "Starter (Menu + WhatsApp)"),
        ("growth", "Growth (Online ordering)"),
        ("pro", "Pro (Full POS)"),
        ("basic", "Basic (alias of starter)"),
        ("menu_whatsapp", "Menu + WhatsApp (alias of starter)"),
        ("online_ordering", "Online ordering (alias of growth)"),
        ("full_pos", "Full POS (alias of pro)"),
    ]
    name = models.CharField(max_length=100)
    code = models.SlugField(unique=True, choices=CODE_CHOICES)
    description = models.TextField(blank=True)
    can_checkout = models.BooleanField(default=False)
    can_whatsapp_order = models.BooleanField(default=False)
    max_languages = models.PositiveIntegerField(default=1)
    # 0 = unlimited
    max_dishes = models.PositiveIntegerField(
        default=0,
        help_text="Maximum number of dishes allowed. 0 means unlimited.",
    )
    max_staff_accounts = models.PositiveIntegerField(
        default=0,
        help_text="Maximum number of staff accounts allowed. 0 means unlimited.",
    )
    # Phase 3 multi-branch: wired but defaulted unlimited (decision D5).
    max_branches = models.PositiveIntegerField(
        default=0,
        help_text="Maximum number of branches (locations) allowed. 0 means unlimited.",
    )
    # Pricing — set by the owner before going live; null = "price TBD" on the marketing page.
    price_monthly = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        help_text="Monthly subscription price shown on the marketing page. Leave null to display 'Price TBD'.",
    )
    currency = models.CharField(
        max_length=10, default="MAD",
        help_text="ISO 4217 currency code for price_monthly (e.g. MAD, USD, EUR).",
    )
    billing_period = models.CharField(
        max_length=20, default="monthly",
        help_text="Billing period shown on the marketing page (e.g. monthly, annually).",
    )
    is_active = models.BooleanField(default=True)

    def __str__(self) -> str:
        return self.name


class FeatureFlag(models.Model):
    plan = models.ForeignKey(Plan, on_delete=models.CASCADE, related_name="feature_flags")
    key = models.CharField(max_length=100)
    enabled = models.BooleanField(default=False)
    config = models.JSONField(blank=True, null=True)

    class Meta:
        unique_together = ("plan", "key")

    def __str__(self) -> str:
        return f"{self.plan.code}:{self.key}"


class Tenant(TenantMixin):
    # Days a tenant keeps working after a subscription payment lapses, before the
    # account is suspended. Single source of truth for the grace window.
    GRACE_PERIOD_DAYS = 7

    class LifecycleStatus(models.TextChoices):
        ACTIVE = "active", "Active"
        SUSPENDED = "suspended", "Suspended"
        CANCELED = "canceled", "Canceled"

    name = models.CharField(max_length=200)
    slug = models.SlugField(unique=True)
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="tenants")
    owner = models.ForeignKey(
        "accounts.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="owned_tenants",
    )
    is_active = models.BooleanField(default=True)
    # Distributable wallet float. The platform funds this; the owner spends it down
    # by topping up customer wallets (prepaid, closed-loop). Cash is reconciled
    # offline. Movements are recorded in accounts.TenantFloatTransaction.
    float_balance = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    lifecycle_status = models.CharField(
        max_length=16,
        choices=LifecycleStatus.choices,
        default=LifecycleStatus.ACTIVE,
        db_index=True,
    )
    suspended_at = models.DateTimeField(null=True, blank=True)
    canceled_at = models.DateTimeField(null=True, blank=True)
    canceled_reason = models.CharField(max_length=255, blank=True)
    payment_overdue_since = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Set when subscription payment is overdue. Tenant enters a 7-day grace period; after that the account should be suspended.",
    )
    deletion_requested_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Set when the owner requests account deletion. Admin should review and complete the offboarding.",
    )
    deletion_reason = models.CharField(
        max_length=500,
        blank=True,
        help_text="Optional reason provided by the owner when requesting deletion.",
    )

    auto_create_schema = True

    def __str__(self) -> str:
        return self.name


class Domain(DomainMixin):
    pass


class Profile(models.Model):
    tenant = models.OneToOneField(Tenant, on_delete=models.CASCADE, related_name="profile")
    tagline = models.CharField(max_length=150, blank=True)
    tagline_i18n = models.JSONField(default=dict, blank=True)
    description = models.TextField(blank=True)
    description_i18n = models.JSONField(default=dict, blank=True)
    business_hours = models.TextField(blank=True)
    business_hours_i18n = models.JSONField(default=dict, blank=True)
    business_hours_schedule = models.JSONField(default=dict, blank=True)
    timezone = models.CharField(
        max_length=64, blank=True, default="Africa/Casablanca",
        help_text="IANA timezone (e.g. 'Africa/Casablanca') used to evaluate the business-hours "
                  "schedule for auto open/close. New profiles default to Africa/Casablanca; "
                  "blank falls back to the platform default (UTC).",
    )
    phone = models.CharField(max_length=50, blank=True)
    whatsapp = models.CharField(max_length=50, blank=True)
    address = models.CharField(max_length=255, blank=True)
    address_i18n = models.JSONField(default=dict, blank=True)
    google_maps_url = models.URLField(blank=True)
    reservation_url = models.URLField(blank=True)
    facebook_url = models.URLField(blank=True)
    instagram_url = models.URLField(blank=True)
    tiktok_url = models.URLField(blank=True)
    primary_color = models.CharField(max_length=7, default="#0F766E")
    secondary_color = models.CharField(max_length=7, default="#F59E0B")
    language = models.CharField(max_length=5, default="en")
    logo_url = models.URLField(blank=True)
    hero_url = models.URLField(blank=True)
    delivery_enabled = models.BooleanField(
        default=False,
        help_text="When False, the delivery fulfillment option is hidden from the customer checkout.",
    )
    delivery_fee = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=0,
        help_text=(
            "Flat delivery fee. Used as a fallback when distance pricing is not "
            "configured (delivery_per_km = 0) or the customer's coordinates are unknown."
        ),
    )
    # ── Distance-based pricing (base + per-km) ──────────────────────────────
    # When delivery_per_km > 0 AND both the restaurant and the customer have
    # coordinates, the delivery fee is computed as
    #   fee = delivery_base_fee + delivery_per_km × distance_km
    # (distance = straight-line km from the restaurant to the delivery address).
    # Otherwise the flat delivery_fee above is used.
    delivery_base_fee = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=0,
        help_text="Base fee added before the per-km charge in distance-based pricing.",
    )
    delivery_per_km = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=0,
        help_text=(
            "Per-kilometre delivery rate. 0 = disable distance pricing and use the "
            "flat delivery_fee instead."
        ),
    )
    delivery_free_over = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        help_text=(
            "Order subtotal at or above which delivery is free (0 = never free). "
            "Applies to both flat and distance-based pricing."
        ),
    )
    delivery_minimum_order = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=0,
        help_text="Minimum order total required to unlock the delivery option (0 = no minimum).",
    )
    delivery_zone_description = models.CharField(
        max_length=200,
        blank=True,
        help_text="Short description of the delivery area shown to customers (e.g. '5 km radius — city centre only').",
    )
    platform_delivery_enabled = models.BooleanField(
        default=False,
        help_text=(
            "When enabled, each delivery order automatically creates a job for the "
            "platform driver network. Leave off if the restaurant handles its own delivery."
        ),
    )
    # Product1 (18 Dec 2026): delivery activates only with a real carrier --
    # the restaurant's own rider (declared name+phone) or the platform's
    # signed rider pool (platform_delivery_enabled, admin-enrolled).
    # Blank = undeclared; checkout refuses delivery. Existing tenants were
    # grandfathered by migration 0060 (platform if enrolled, else own).
    DELIVERY_PROVIDER_CHOICES = [
        ("", "Not declared"),
        ("own", "Own delivery rider"),
        ("platform", "Platform signed riders"),
    ]
    delivery_provider = models.CharField(
        max_length=10, blank=True, default="", choices=DELIVERY_PROVIDER_CHOICES,
        help_text="Who carries delivery orders: own rider or platform signed riders. Blank = delivery cannot activate.",
    )
    own_rider_name = models.CharField(max_length=80, blank=True, default="")
    own_rider_phone = models.CharField(max_length=50, blank=True, default="")
    # Product1: pickup/delivery need a client account (no guest stranger
    # orders). New self-signups get this ON; existing tenants keep their
    # guest-COD choice until the owner flips it.
    account_required_pickup_delivery = models.BooleanField(
        default=False,
        help_text="Pickup/delivery orders require a signed-in client account (guest cash orders refused).",
    )
    receipt_message = models.CharField(
        max_length=300,
        blank=True,
        help_text="Optional thank-you note shown to the customer on their order confirmation page.",
    )
    vat_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        help_text=(
            "VAT/TVA rate as a percentage (e.g. 20.00 = 20%). Menu prices are treated "
            "as VAT-inclusive: the charged total is unchanged, and this rate is used "
            "only to break the VAT amount out on orders, receipts and invoices. "
            "0 = no VAT line shown."
        ),
    )
    vat_label = models.CharField(
        max_length=20,
        blank=True,
        default="",
        help_text="Label for the tax line on receipts (e.g. 'VAT', 'TVA'). Defaults to 'VAT' when blank.",
    )
    # ── Moroccan fiscal identity (16 Dec 2026) ─────────────────────────────
    # Printed on the fiscal receipt (facture) next to the sequential number
    # and the per-rate TVA breakdown. All optional: a menu-only tenant that
    # never issues receipts leaves them blank and nothing changes. ICE is
    # the 15-digit Identifiant Commun de l'Entreprise; RC = registre de
    # commerce, IF = identifiant fiscal, patente = taxe professionnelle.
    # FLAGGED: exact mandatory mentions need the owner's accountant check
    # before these receipts are relied on for tax filing.
    legal_name = models.CharField(
        max_length=200, blank=True, default="",
        help_text="Legal business name (raison sociale) printed on fiscal receipts. Blank = tenant name.",
    )
    ice = models.CharField(
        max_length=15, blank=True, default="",
        help_text="ICE — Identifiant Commun de l'Entreprise (15 digits), printed on fiscal receipts.",
    )
    rc_number = models.CharField(
        max_length=40, blank=True, default="",
        help_text="RC — registre de commerce number, printed on fiscal receipts.",
    )
    if_number = models.CharField(
        max_length=40, blank=True, default="",
        help_text="IF — identifiant fiscal, printed on fiscal receipts.",
    )
    patente_number = models.CharField(
        max_length=40, blank=True, default="",
        help_text="Patente / taxe professionnelle number, printed on fiscal receipts.",
    )
    MENU_THEME_CHOICES = [
        ("dark", "Dark (default)"),
        ("light", "Light"),
        ("warm", "Warm"),
    ]
    menu_theme = models.CharField(
        max_length=20,
        choices=MENU_THEME_CHOICES,
        default="dark",
        help_text="Visual colour theme for the public-facing menu page.",
    )
    sms_notifications_enabled = models.BooleanField(
        default=False,
        help_text="When enabled, customers receive an SMS when their order status changes to 'ready'. Requires Twilio credentials in environment.",
    )
    cod_enabled = models.BooleanField(
        default=False,
        help_text="Allow trusted repeat customers to pay cash on handover for pickup/delivery instead of prepaying from their wallet.",
    )
    cod_min_paid_orders = models.PositiveSmallIntegerField(
        default=3,
        help_text="Number of completed & paid orders a customer must have before cash-on-handover is offered to them.",
    )
    # Trusted-COD guards (21 Dec 2026 P1-next B): the trusted lane was
    # uncapped and blocklist-blind -- cod_min_paid_orders=0 silently
    # removed every guest-COD protection for account holders. Trusted
    # customers get a HIGHER cap than guests (300) and a daily rate,
    # both owner-configurable, 0 = off (same convention as guest COD).
    cod_max_total = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("1000.00"),
        help_text="Maximum order total for trusted cash-on-handover (MAD). 0 = no cap. Default 1000 (flagged).",
    )
    cod_max_orders_per_customer_per_day = models.PositiveSmallIntegerField(
        default=10,
        help_text="Max trusted cash-on-handover orders per customer per day. 0 = unlimited. Default 10 (flagged).",
    )
    # Guest COD (hardening 12 Dec 2026): cash-on-delivery WITHOUT an account
    # or OTP -- the Morocco COD norm. Default ON (FLAGGED reversible default:
    # the owner can switch it off per restaurant). A guest order is held in
    # confirmation_state=awaiting_call until staff phone the customer and
    # confirm/reject; it never auto-accepts and never dispatches before that.
    guest_cod_enabled = models.BooleanField(
        default=True,
        help_text="Allow guests (no account/OTP) to order cash-on-delivery/pickup. Staff confirm by phone before the kitchen starts. Default ON.",
    )
    guest_cod_max_total = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("300.00"),
        help_text="Maximum order total for a guest COD order (MAD). 0 = no cap. Default 300 (flagged).",
    )
    guest_cod_max_orders_per_phone_per_day = models.PositiveSmallIntegerField(
        default=3,
        help_text="Max guest COD orders per phone number per day. 0 = unlimited. Default 3 (flagged).",
    )
    guest_cod_max_orders_per_ip_per_hour = models.PositiveSmallIntegerField(
        default=5,
        help_text="Max guest COD orders per IP address per hour. 0 = unlimited. Default 5 (flagged).",
    )
    guest_cod_duplicate_window_minutes = models.PositiveSmallIntegerField(
        default=10,
        help_text="Reject an identical guest COD order from the same phone within this many minutes as a duplicate. 0 = off. Default 10 (flagged).",
    )
    guest_cod_no_show_block_threshold = models.PositiveSmallIntegerField(
        default=3,
        help_text="Block a guest phone after this many no-show/unreachable confirmation calls. 0 = never auto-block. Default 3 (flagged).",
    )
    # ── Menu-only product mode (14 Dec 2026, user direction) ────────────────
    # Bottom-layer product for clients who already have their own POS and
    # will not pay for ours: a simple online (QR) menu, orders taken over
    # WhatsApp, nothing else. Default OFF = the current full product,
    # unchanged. When ON: capabilities collapse to none (no tables / dine-in
    # / waiter / kitchen / reservations), entitlements become WhatsApp-only
    # (no in-system checkout / guest COD / marketplace order), and the
    # POS/staff/dispatch API surfaces are backend-guarded (tenancy.menu_only).
    # Set by the platform (admin / seed / provisioning), read-only for the
    # owner — flipping it is a product/billing change, not a preference.
    # Price is NOT encoded here (see tenancy.tiering PRODUCTS; full POS was
    # recommended at 249 MAD/mo, menu-only price undecided).
    menu_only_mode = models.BooleanField(
        default=False,
        help_text=(
            "Menu-only product: online QR menu + WhatsApp ordering only. "
            "Hides and backend-blocks POS/waiter/kitchen/driver/dispatch "
            "surfaces. Default off = full product."
        ),
    )
    auto_confirm_reservations = models.BooleanField(
        default=False,
        help_text="Automatically confirm (status → won) new reservation requests that are far enough in advance.",
    )
    auto_confirm_min_hours = models.PositiveSmallIntegerField(
        default=24,
        help_text="Minimum hours in advance a reservation must be booked to qualify for auto-confirm. 0 = always auto-confirm regardless of timing.",
    )
    max_covers_per_slot = models.PositiveSmallIntegerField(
        default=0,
        help_text="Maximum number of covers (guests) per time slot. 0 = unlimited — capacity management disabled.",
    )
    SLOT_DURATION_CHOICES = [
        (30, "30 minutes"),
        (60, "1 hour"),
        (90, "1.5 hours"),
        (120, "2 hours"),
    ]
    slot_duration_minutes = models.PositiveSmallIntegerField(
        default=60,
        choices=SLOT_DURATION_CHOICES,
        help_text="Duration of each reservation time slot in minutes. Used when max_covers_per_slot > 0.",
    )
    reservation_reminders_enabled = models.BooleanField(
        default=False,
        help_text="When enabled, customers receive an email (and SMS if configured) ~2 hours before their confirmed reservation.",
    )
    MENU_CARD_LAYOUT_CHOICES = [
        ("row",     "Row (image-right compact card — Wolt/Deliveroo style)"),
        ("card",    "Card (image-top grid card)"),
        ("compact", "Compact (name + price + add button, single line)"),
    ]
    menu_card_layout = models.CharField(
        max_length=10,
        choices=MENU_CARD_LAYOUT_CHOICES,
        default="row",
        help_text="Controls how dish items appear on the public menu page.",
    )
    # ── Platform directory & marketplace ─────────────────────────────────────
    directory_opt_in = models.BooleanField(
        default=True,
        help_text=(
            "Show this restaurant in the platform's public marketplace. ON by default "
            "(opt-out): a new business is listed once it publishes its menu "
            "(the marketplace query also requires is_menu_published=True, so an "
            "unpublished/incomplete business never appears prematurely). The owner can "
            "opt out by unchecking the directory toggle."
        ),
    )
    cuisine_type = models.CharField(
        max_length=60,
        blank=True,
        help_text="Cuisine category shown in the directory (e.g. Italian, Moroccan, Japanese).",
    )
    city = models.CharField(
        max_length=80,
        blank=True,
        help_text="City shown in the directory.",
    )
    # Coordinates for distance-aware marketplace sorting.
    lat = models.FloatField(
        null=True,
        blank=True,
        help_text="Latitude of the restaurant (decimal degrees). Used for distance sorting in the marketplace.",
    )
    lng = models.FloatField(
        null=True,
        blank=True,
        help_text="Longitude of the restaurant (decimal degrees). Used for distance sorting in the marketplace.",
    )
    # 1 = budget (€), 2 = mid-range (€€), 3 = premium (€€€)
    PRICE_TIER_CHOICES = [(1, "€"), (2, "€€"), (3, "€€€")]
    price_tier = models.PositiveSmallIntegerField(
        default=2,
        choices=PRICE_TIER_CHOICES,
        help_text="General price range indicator shown in the marketplace.",
    )
    # Freeform dietary / feature tags (e.g. ['vegetarian', 'halal', 'gluten-free'])
    tags = models.JSONField(
        default=list,
        blank=True,
        help_text="Dietary and feature tags used for marketplace filtering.",
    )
    # ── Denormalized rating summary (B8) ─────────────────────────────────────────
    # Ratings live per-tenant (menu.Rating), but the marketplace/directory list
    # over the PUBLIC Profile page used to switch into every tenant schema to
    # aggregate them — an O(N_tenants) cross-schema N+1 per request. These two
    # fields mirror that aggregate on the public row so the listing reads them
    # in-memory with no per-tenant schema switch. They are kept in sync by the
    # menu.Rating post_save/post_delete signals (see menu/ratings.py) and
    # populated for existing data by `manage.py backfill_profile_ratings`.
    rating_avg = models.DecimalField(
        max_digits=2,
        decimal_places=1,
        null=True,
        blank=True,
        help_text="Denormalized average rating (1dp) mirrored from this tenant's menu.Rating rows. Null = no ratings.",
    )
    rating_count = models.PositiveIntegerField(
        default=0,
        help_text="Denormalized count of this tenant's menu.Rating rows.",
    )

    # ── Denormalized promo badge schedule (B8-followup) ──────────────────────────
    # Promotions (menu.Promotion) are per-tenant, but the marketplace listing over
    # the PUBLIC Profile page used to switch into every tenant schema to fetch the
    # active promos and derive a "promo_badge" — another O(N_tenants) cross-schema
    # N+1 per request (the last one in the listing loop). This mirrors the SCHEDULE
    # of this tenant's is_active promos onto the public row; the listing then
    # evaluates "live now" in-memory at request time (same windowing rule as the
    # checkout path) with no per-tenant schema switch — exactly like the flash-sale
    # schedule denorm. Each entry holds ONLY the fields the badge needs, ordered the
    # SAME way the view selected on (highest discount first). Kept in sync by the
    # menu.Promotion post_save/post_delete signals (see menu/promos_denorm.py) and
    # populated for existing data by `manage.py backfill_profile_promos`.
    marketplace_promos = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "Denormalized schedule of this tenant's is_active promos for the marketplace "
            "promo badge. Each entry: {promo_type, discount_value (str), days, time_start, "
            "time_end, active_from (ISO|null), active_until (ISO|null)}. Ordered by highest "
            "discount first. 'Live now' is evaluated in-memory at request time."
        ),
    )
    # Denormalized list of ISO date strings on which the tenant is closed (ClosureDate rows
    # from the tenant schema, maintained by menu/signals.py post_save/post_delete).
    # Marketplace listing checks today's tenant-local date against this list in-memory
    # without a cross-schema query. Past dates are preserved (no cleanup on write) since
    # the list is typically short (< 20 entries / year) and date comparison is exact.
    closure_dates = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "Denormalized list of ISO date strings (YYYY-MM-DD) on which the tenant "
            "is closed. Auto-maintained by menu ClosureDate post_save/post_delete signals."
        ),
    )

    # ── Business type & capabilities (Kepoli super-app generalization seam) ─────
    # The platform began restaurant-only; business_type lets the same tenant
    # infrastructure serve other verticals (retail shops, bakeries, groceries) by
    # gating restaurant-specific features. Defaults to 'restaurant' so every
    # existing tenant keeps the full feature set — fully non-breaking. The heavy
    # catalog rename (Dish -> Item) is deferred; this is only the capability seam.
    class BusinessType(models.TextChoices):
        RESTAURANT = "restaurant", "Restaurant"
        CAFE = "cafe", "Café"
        BAKERY = "bakery", "Bakery"
        GROCERY = "grocery", "Grocery"
        RETAIL = "retail", "Retail / Shop"
        PHARMACY = "pharmacy", "Pharmacy / Parapharmacie"
        # Generic catalogue business (clothing, cosmetics, electronics,
        # hygiene B2B, ...): shop capabilities, catalogue wording.
        OTHER = "other", "Other business / Shop"

    business_type = models.CharField(
        max_length=20,
        choices=BusinessType.choices,
        default=BusinessType.RESTAURANT,
        help_text=(
            "Vertical this tenant operates in. Gates restaurant-only features "
            "(tables, dine-in, waiter, kitchen, reservations) for non-restaurant types."
        ),
    )

    # Restaurant-only capability flags derived from business_type. Restaurants and
    # cafés get the full dine-in service set; retail/grocery/bakery hide it and
    # operate as catalog + pickup/delivery shops. Exposed to the SPA via the
    # profile meta so the UI can hide irrelevant navigation and features.
    CAPABILITY_KEYS = ("tables", "dine_in", "waiter", "kitchen", "reservations")
    _FULL_CAPABILITIES = {k: True for k in CAPABILITY_KEYS}
    _SHOP_CAPABILITIES = {k: False for k in CAPABILITY_KEYS}
    _CAPABILITIES_BY_TYPE = {
        BusinessType.RESTAURANT: _FULL_CAPABILITIES,
        BusinessType.CAFE: _FULL_CAPABILITIES,
        # Bakeries prep in a kitchen but have no table service.
        BusinessType.BAKERY: {**_SHOP_CAPABILITIES, "kitchen": True},
        BusinessType.GROCERY: _SHOP_CAPABILITIES,
        BusinessType.RETAIL: _SHOP_CAPABILITIES,
        BusinessType.PHARMACY: _SHOP_CAPABILITIES,
        BusinessType.OTHER: _SHOP_CAPABILITIES,
    }

    @property
    def capabilities(self) -> dict:
        """Return the capability map for this tenant's business_type.

        Blank keeps the legacy full restaurant set (pre-business_type rows
        must never be silently downgraded). An unknown non-blank type fails
        CLOSED to the shop set: a typo or future type must never silently
        gain tables, dine-in, waiter, kitchen and reservations.
        """
        _bt = str(self.business_type or "").strip().lower()
        if not _bt:
            base = dict(self._FULL_CAPABILITIES)
        else:
            base = dict(self._CAPABILITIES_BY_TYPE.get(
                _bt, self._SHOP_CAPABILITIES))
        if getattr(self, "menu_only_mode", False):
            # P1 (19 Dec): menu builder only; orders AND reservations go
            # to the owner's WhatsApp, no dashboard surfaces.
            return dict(self._SHOP_CAPABILITIES)
        # P2 online ordering: no POS service capabilities, reservations
        # dashboard stays for restaurant/cafe types.
        try:
            plan_code = getattr(getattr(self.tenant, "plan", None), "code", "")
        except Exception:
            plan_code = ""
        if str(plan_code or "").lower() == "growth":
            caps = dict(self._SHOP_CAPABILITIES)
            caps["reservations"] = bool(base.get("reservations"))
            return caps
        return base

    # ── Delivery zone & radius ─────────────────────────────────────────────────
    delivery_zone_id = models.IntegerField(
        null=True, blank=True, db_index=True,
        help_text="ID of the DeliveryZone this restaurant is assigned to (public schema).",
    )
    delivery_radius_km = models.FloatField(
        null=True, blank=True,
        help_text="Maximum delivery distance in km from the restaurant's coordinates.",
    )
    delivery_commission_pct = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=0,
        help_text=(
            "Platform commission on each delivery fee, as a percentage (0–100). "
            "Admin-controlled (owners can't edit it); the driver is paid the fee "
            "minus this cut. Default 0 → the driver keeps 100% of the delivery fee."
        ),
    )
    # The PLATFORM's take rate on each marketplace order, as a fraction (NOT a
    # percentage): 0.10 = 10%. Mirrors delivery_commission_pct as an admin-only
    # revenue knob — owners CANNOT edit it (it's absent from the owner
    # ProfileSerializer and set only via the platform-admin endpoint). Default
    # 0.10 preserves the historical hard-coded 10% rate so behaviour is unchanged
    # unless the platform overrides it per tenant. Applied to the PRE-discount
    # food_subtotal at marketplace checkout; the rate used is snapshotted onto the
    # order (Order.commission_rate_applied) so each order can be re-audited even
    # after this rate later changes.
    marketplace_commission_pct = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0.10"),
        help_text=(
            "Platform take rate on each marketplace order, as a fraction (0.10 = "
            "10%). Admin-controlled (owners can't edit it). Default 0.10."
        ),
    )

    auto_reset_availability = models.BooleanField(
        default=False,
        help_text="Automatically re-enable all sold-out dishes at ~05:00 local time each day.",
    )

    # ── Service-day cutover hour (OPS-2 contract A) ────────────────────────────
    # The tenant-local hour (0..11) at which one service day rolls to the next.
    # Default 0 = calendar midnight → NO-OP, preserving existing behaviour.
    # A late-night venue (e.g. bar that closes at 4 am) sets this to 3 or 4 so
    # that orders placed after midnight are attributed to the *previous* service
    # day's cash drawer, not the new calendar day.
    # Validation: 0..11 only — no restaurant's service day rolls over at noon or later.
    service_day_cutover_hour = models.PositiveSmallIntegerField(
        default=0,
        help_text=(
            "Tenant-local hour (0–11) at which one service day rolls to the next. "
            "0 = calendar midnight (default, no behaviour change). "
            "Set to e.g. 3 for a late-night venue so 2 am orders belong to yesterday's shift."
        ),
    )

    # ── Win-back automation ────────────────────────────────────────────────────
    winback_enabled = models.BooleanField(
        default=False,
        help_text="Send a single re-engagement push to customers who haven't ordered recently.",
    )
    winback_inactive_weeks = models.PositiveSmallIntegerField(
        default=4,
        help_text="Nudge customers whose most-recent order is older than this many weeks (1–52).",
    )
    winback_message = models.CharField(
        max_length=200,
        blank=True,
        help_text="Push body text. Leave blank to use the default message.",
    )

    is_open = models.BooleanField(default=True)
    is_menu_temporarily_disabled = models.BooleanField(default=False)
    menu_disabled_note = models.CharField(max_length=180, blank=True)
    is_menu_published = models.BooleanField(default=False)
    daily_revenue_goal = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Owner-set daily revenue target. Shown as a progress bar on the home dashboard.",
    )
    published_at = models.DateTimeField(null=True, blank=True)

    # ── Referral programme settings ───────────────────────────────────────────
    referral_enabled = models.BooleanField(
        default=False,
        help_text="Enable the customer referral programme for this tenant.",
    )
    referral_reward_points = models.PositiveSmallIntegerField(
        default=100,
        help_text=(
            "Loyalty points awarded to both the referrer AND the referee when the "
            "referee completes their first paid order."
        ),
    )
    # ── Pre-order ETA ───────────────────────────────────────────────────────
    # Default kitchen prep time (minutes) used to quote a pre-order ETA on the
    # menu header and at checkout BEFORE the customer commits. It is the fallback
    # when there isn't yet enough recent order history to compute a rolling
    # average prep time. Nullable: when null a sensible platform default (~20)
    # is used. Additive / non-breaking.
    default_prep_minutes = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text=(
            "Typical kitchen prep time in minutes, used to quote a pre-order ETA "
            "('Ready in ~X–Y min') on the menu and at checkout. Falls back to the "
            "rolling average of recent orders, then to a platform default when blank."
        ),
    )

    # ── Busy mode / order throttling (Toast/Deliveroo parity) ─────────────────
    # During a rush an owner can temporarily stop NEW online orders and/or bump
    # the quoted prep time, with a TIMED auto-resume so ordering is never left
    # silently off. Both are purely time-based: enforced at order-placement and
    # surfaced via a live countdown in the owner UI. Additive / non-breaking —
    # null/0 means normal operation.
    orders_paused_until = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "When set to a FUTURE time, new online orders are rejected with a "
            "clear reason until this moment, then accepting auto-resumes. Null "
            "or past = ordering open. Set via the owner Busy-mode control."
        ),
    )
    busy_extra_minutes = models.PositiveSmallIntegerField(
        default=0,
        help_text=(
            "Extra minutes added to the quoted ready/ETA while the kitchen is "
            "slammed (e.g. +10 / +20). Applied only while busy_extra_until is in "
            "the future; 0 = no bump. Additive on top of the normal estimate."
        ),
    )
    busy_extra_until = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Time-based expiry for busy_extra_minutes. When this passes the prep "
            "bump auto-clears. Null or past = no bump regardless of minutes."
        ),
    )

    # ── SLA escalation (used by the server-side SLA push agent) ───────────────
    # Threshold (minutes) after which a still-'pending' order is considered to
    # have breached the owner's confirm SLA and a push nudge is sent. Nullable so
    # a sensible platform default applies when unset. Owned by the SLA agent; the
    # field is declared here to keep the tenancy migration chain linear.
    pending_sla_minutes = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text=(
            "Minutes a 'pending' order may wait before the server sends an SLA "
            "escalation push to owner/manager devices. Null = platform default."
        ),
    )

    # ── Pending auto-cancel (Wave M M-22) ──────────────────────────────────
    # After this many minutes, a still-'pending' order that was ALREADY escalated
    # (the owner was pushed first) is auto-refunded & cancelled by
    # escalate_stale_pending_orders, reusing the same idempotent path as the
    # owner's manual "refund & cancel". 0 = never (OFF, the default — today's
    # behaviour for existing tenants; new tenants default to 15). Must exceed
    # pending_sla_minutes to take effect: an order is
    # only auto-cancelled after it has been escalated, so the owner is always
    # warned before money moves.
    pending_auto_cancel_minutes = models.PositiveIntegerField(
        default=15,
        help_text=(
            "Minutes a 'pending' order may wait after being escalated before the "
            "platform auto-refunds & cancels it. 0 = never auto-cancel (OFF). "
            "Default 15 for new tenants (P2 marketplace norm: accept fast or the "
            "customer is refunded, never left hanging); existing tenants keep "
            "their stored value. Must exceed pending_sla_minutes to take effect."
        ),
    )

    # ── Stuck-delivery auto-refund (bounded money safety net) ─────────────────
    # Prepaid delivery money is otherwise stranded indefinitely when no driver ever
    # completes a job. After this many minutes, a delivery job that is STILL
    # pre-pickup (the food was never collected) AND provably unfulfillable — never
    # assigned, or abandoned after the re-dispatch cap is exhausted — is
    # auto-refunded & cancelled by sweep_delivery_jobs, reusing the SAME idempotent
    # path as the owner's manual "refund & cancel". A picked-up job is NEVER
    # auto-refunded (the food is with the driver — that stays an owner decision).
    # Owned by the sweep agent; declared here to keep the tenancy migration chain
    # linear (same convention as pending_sla_minutes above).
    delivery_auto_refund_minutes = models.PositiveIntegerField(
        default=30,
        help_text=(
            "Minutes a prepaid delivery order may stay stuck pre-pickup before the "
            "platform auto-refunds & cancels it. 0 = never auto-refund (the owner "
            "resolves every stuck delivery manually)."
        ),
    )

    # ── Auto-accept (Toast/Square parity) ─────────────────────────────────────
    # When enabled, incoming online orders skip the manual-confirm tap: they are
    # created directly in CONFIRMED with a quoted prep time (default_prep_minutes,
    # +busy bump) stamped at placement instead of sitting in 'pending' for an
    # owner tap. Default False preserves today's manual-confirm behaviour exactly —
    # existing tenants see no change unless they opt in. The owner can still
    # see/override every order. Additive / non-breaking.
    auto_accept_orders = models.BooleanField(
        default=False,
        help_text=(
            "When True, new online (pickup/delivery) orders are auto-confirmed at "
            "placement with a quoted prep time instead of requiring a manual "
            "Confirm tap. False (default) keeps the manual-confirm flow."
        ),
    )

    class Meta:
        indexes = [
            # The marketplace/directory list filters on these two flags on every
            # public request; without an index it's a full Profile seq-scan that
            # degrades linearly with tenant count.
            models.Index(
                fields=["directory_opt_in", "is_menu_published"],
                name="profile_marketplace_idx",
            ),
            # B8 pushes the min_rating filter to SQL as rating_avg__gte on top of the
            # same two discoverability flags; this composite backs that filtered scan.
            models.Index(
                fields=["directory_opt_in", "is_menu_published", "rating_avg"],
                name="profile_marketplace_rate_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"Profile for {self.tenant.slug}"
