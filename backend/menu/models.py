from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class SuperCategory(models.Model):
    name = models.CharField(max_length=150)
    name_i18n = models.JSONField(default=dict, blank=True)
    slug = models.SlugField(max_length=160, unique=True)
    description = models.CharField(
        max_length=280,
        blank=True,
        help_text="Short tagline shown on the menu-selector card (e.g. 'Served 11 am – 3 pm').",
    )
    description_i18n = models.JSONField(default=dict, blank=True)
    image_url = models.URLField(
        blank=True,
        help_text="Cover image displayed on the menu-selector card.",
    )
    position = models.PositiveIntegerField(default=0)
    is_published = models.BooleanField(default=True)
    is_temporarily_disabled = models.BooleanField(default=False)
    disabled_note = models.CharField(max_length=180, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("position", "name")

    def __str__(self) -> str:
        return self.name


class Category(models.Model):
    super_category = models.ForeignKey(
        SuperCategory,
        on_delete=models.CASCADE,
        related_name="categories",
    )
    name = models.CharField(max_length=150)
    name_i18n = models.JSONField(default=dict, blank=True)
    slug = models.SlugField(max_length=160, unique=True)
    description = models.TextField(blank=True)
    description_i18n = models.JSONField(default=dict, blank=True)
    image_url = models.URLField(blank=True)
    position = models.PositiveIntegerField(default=0)
    is_published = models.BooleanField(default=True)
    is_temporarily_disabled = models.BooleanField(
        default=False,
        help_text=(
            "Temporarily hide this category and all its dishes from the customer menu "
            "without permanently unpublishing it — useful for mid-service pauses "
            "(e.g. a section is sold out for the evening). Set back to False to restore."
        ),
    )
    course = models.PositiveSmallIntegerField(
        default=0,
        help_text=(
            "Course number for dine-in sequencing (0 = no course / fire immediately; "
            "1–4 = starter → main → cheese → dessert). Dishes inherit this at order time."
        ),
    )
    station = models.CharField(
        max_length=40,
        blank=True,
        default="",
        help_text=(
            "Optional prep station name (e.g. 'bar', 'grill', 'cold'). "
            "Dishes in this category inherit the station at order placement time so the "
            "kitchen screen can filter by station. Leave blank to show everywhere."
        ),
    )
    tva_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        default=None,
        help_text=(
            "Per-category TVA rate % for the fiscal receipt breakdown "
            "(e.g. 10.00 restauration, 20.00 boissons/alcool in Morocco). "
            "Blank = use the profile default VAT rate. Prices stay TVA-inclusive."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("position", "name")

    def __str__(self) -> str:
        return self.name


class Dish(models.Model):
    category = models.ForeignKey(Category, on_delete=models.CASCADE, related_name="dishes")
    name = models.CharField(max_length=200)
    name_i18n = models.JSONField(default=dict, blank=True)
    slug = models.SlugField(max_length=210, unique=True)
    description = models.TextField(blank=True)
    description_i18n = models.JSONField(default=dict, blank=True)
    price = models.DecimalField(max_digits=8, decimal_places=2)
    currency = models.CharField(max_length=8, default="MAD")
    image_url = models.URLField(blank=True)
    position = models.PositiveIntegerField(default=0)
    tags = models.JSONField(default=list, blank=True)
    allergens = models.JSONField(
        default=list,
        blank=True,
        help_text="List of allergen keys present in this dish (e.g. ['gluten', 'eggs']).",
    )
    is_published = models.BooleanField(default=True)
    is_available = models.BooleanField(
        default=True,
        help_text=(
            "Temporary daily availability. False = sold out (still visible on menu "
            "but cannot be ordered). Use is_published=False to permanently hide the dish."
        ),
    )
    stock_qty = models.PositiveIntegerField(
        null=True,
        blank=True,
        default=None,
        help_text=(
            "Remaining stock count. null = unlimited. When an order is placed, "
            "the qty is decremented atomically. Reaching 0 automatically sets "
            "is_available=False so the dish shows as sold-out on the menu."
        ),
    )
    low_stock_threshold = models.PositiveSmallIntegerField(
        default=3,
        help_text=(
            "Stock level at or below which this dish appears in the low-stock alert list. "
            "Defaults to 3. Ignored when stock_qty is null (unlimited)."
        ),
    )
    cost_price = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        default=None,
        help_text=(
            "Operator-set cost / COGS per unit. Optional. Used to compute food-cost% "
            "on the owner dashboard. Leave blank for items whose cost is not tracked."
        ),
    )
    availability_schedule = models.JSONField(
        default=None,
        null=True,
        blank=True,
        help_text=(
            "Optional time-based availability window. "
            "Schema: {days: ['mon','tue',...], time_start: 'HH:MM', time_end: 'HH:MM'}. "
            "null = always available. Empty days list = any day."
        ),
    )
    attributes = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Retail product attributes (sku, barcode, brand, unit). "
            "Empty for restaurant dishes. Kepoli Phase 1 seam — see KEPOLI_ARCHITECTURE.md."
        ),
    )
    # Heavy24 A Phase2 shop depth: gallery + selling mode. piece = legacy
    # fixed-price unit; weight = price per kg, fractional qty, estimated
    # total with tolerance band; quote/service = request-only (never
    # fixed-price checkout, WhatsApp/structured request instead).
    gallery_urls = models.JSONField(
        default=list,
        blank=True,
        help_text="Extra product photos (max 8 URLs). image_url stays the cover.",
    )
    selling_mode = models.CharField(
        max_length=12,
        choices=[
            ("piece", "Piece / fixed unit"),
            ("weight", "By weight (per kg)"),
            ("quote", "Quote / devis"),
            ("service", "Service request"),
        ],
        default="piece",
        help_text="How this product is sold. quote/service are request-only.",
    )
    unit_step = models.DecimalField(
        max_digits=6, decimal_places=3, null=True, blank=True, default=None,
        help_text="Weight mode: qty step in kg (e.g. 0.250). Null outside weight mode.",
    )
    min_qty = models.DecimalField(
        max_digits=8, decimal_places=3, null=True, blank=True, default=None,
        help_text="Weight mode: minimum qty in kg. Null outside weight mode.",
    )
    weight_tolerance_pct = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True, default=None,
        help_text="Weight mode: +/- % band around the estimated total (final weighed price).",
    )
    # Heavy29 C Magic Stic R1: B2B shop depth. price_visibility
    # on_request = quote path only, price hidden from public payloads,
    # never cart-priced. pack_min/step = order in packs (piece mode).
    # stock_on_confirmation = decrement at owner confirmation, not at
    # placement (unconfirmed WhatsApp orders must not eat stock).
    # is_demo = seeded demo catalogue row, clearable in one click.
    price_visibility = models.CharField(
        max_length=12,
        choices=[("public", "Public price"), ("on_request", "Price on request")],
        default="public",
        help_text="on_request hides the price publicly and routes to quote.",
    )
    pack_min_qty = models.PositiveIntegerField(
        null=True, blank=True, default=None,
        help_text="Piece mode: minimum order qty (packs). Null = no minimum.",
    )
    pack_step_qty = models.PositiveIntegerField(
        null=True, blank=True, default=None,
        help_text="Piece mode: qty step (packs). Null = step 1.",
    )
    stock_on_confirmation = models.BooleanField(
        default=False,
        help_text="Decrement stock at owner confirmation, not placement.",
    )
    is_demo = models.BooleanField(
        default=False,
        help_text="Seeded demo catalogue row (marked DEMO, clearable).",
    )
    stock_auto_zeroed = models.BooleanField(
        default=False,
        help_text=(
            "Set to True when the automatic checkout stock decrement drives stock_qty to 0. "
            "Cleared when stock becomes positive again (restock/void/cancel) or when the "
            "owner explicitly writes stock_qty via the Inventory API. "
            "The 5 AM auto_reset_availability cron only re-enables dishes where this is "
            "True, avoiding unwanted re-enabling of intentionally zeroed dishes."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("position", "name")

    def __str__(self) -> str:
        return self.name


class ComboComponent(models.Model):
    """A fixed component of a combo dish.

    A combo IS a Dish (price, category, image, stock_qty, i18n names all inherited)
    that has one or more fixed component dishes (e.g. a burger + fries + drink combo).
    "Choose your drink" style choices use the EXISTING OptionGroup/DishOption mechanism
    on the combo dish itself — no per-component choice modelling is needed here.

    Constraints:
    - A component may NOT itself have combo_components (no nesting). Validated in the
      serializer's validate_combo_components; the DB on_delete=PROTECT on the component FK
      surfaces as a clear 409 "dish is part of combo X" if you try to delete a component dish.
    - Max 8 components per combo (validated in DishSerializer).
    """

    dish = models.ForeignKey(
        Dish,
        on_delete=models.CASCADE,
        related_name="combo_components",
        help_text="The combo dish that owns this component.",
    )
    component = models.ForeignKey(
        Dish,
        on_delete=models.PROTECT,
        related_name="part_of_combos",
        help_text="The component dish included in this combo.",
    )
    qty = models.PositiveSmallIntegerField(
        default=1,
        help_text="How many units of this component are included per combo ordered.",
    )
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("position", "id")
        unique_together = ("dish", "component")

    def __str__(self) -> str:
        return f"{self.dish.name} → {self.component.name} ×{self.qty}"


class OptionGroup(models.Model):
    dish = models.ForeignKey(Dish, on_delete=models.CASCADE, related_name="option_groups")
    name = models.CharField(max_length=150)
    name_i18n = models.JSONField(default=dict, blank=True)
    min_select = models.PositiveIntegerField(default=1)
    max_select = models.PositiveIntegerField(default=1)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("position", "name")

    def __str__(self) -> str:
        return f"{self.dish.name} / {self.name}"


class DishOption(models.Model):
    dish = models.ForeignKey(Dish, on_delete=models.CASCADE, related_name="options")
    group = models.ForeignKey(
        OptionGroup,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="options",
    )
    name = models.CharField(max_length=150)
    name_i18n = models.JSONField(default=dict, blank=True)
    price_delta = models.DecimalField(max_digits=7, decimal_places=2, default=0)
    is_required = models.BooleanField(default=False)
    max_select = models.PositiveIntegerField(default=1)
    position = models.PositiveIntegerField(default=0)
    # Heavy24 A: variant depth (size/colour/pack as a real stocked variant).
    sku = models.CharField(max_length=64, blank=True, default="")
    barcode = models.CharField(max_length=64, blank=True, default="")
    stock_qty = models.PositiveIntegerField(
        null=True, blank=True, default=None,
        help_text="Variant stock. null = unlimited. 0 = variant sold out at checkout.",
    )
    image_url = models.URLField(blank=True, default="")
    is_available = models.BooleanField(
        default=True,
        help_text="False = variant hidden/blocked at checkout even if stock remains.",
    )
    # Heavy29 C R1: absolute variant price replaces the base price
    # (null = legacy price_delta on top). brand/unit_label mirror the
    # product attributes at variant level (carton x12 etc.).
    price_absolute = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True, default=None,
        help_text="Absolute variant price replacing base. Null = use price_delta.",
    )
    brand = models.CharField(max_length=80, blank=True, default="")
    unit_label = models.CharField(max_length=40, blank=True, default="")

    class Meta:
        ordering = ("position", "name")

    def __str__(self) -> str:
        return f"{self.name} (+{self.price_delta})"


class TableSection(models.Model):
    """A floor zone grouping tables (e.g. 'Terrace', 'Main hall').

    Waiters are assigned to sections (via SectionServer); a dine-in order for a
    table in a section is routed to that section's servers. Tenant-scoped.
    """

    name = models.CharField(max_length=60)
    color = models.CharField(
        max_length=9,
        blank=True,
        help_text="Optional hex colour for the floor UI, e.g. #f59e0b.",
    )
    position = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    # Multi-branch (Phase 3): the location this floor section belongs to
    # (backfilled to the tenant's default branch; sections are inherently
    # per-location objects — tables, servers, shifts and waiter calls reach
    # the branch transitively through their section).
    branch = models.ForeignKey(
        "Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="table_sections",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("position", "name", "id")

    def __str__(self) -> str:
        return self.name


class TableLink(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        OCCUPIED = "occupied", "Occupied"
        DIRTY = "dirty", "Dirty"
        RESERVED = "reserved", "Reserved"

    label = models.CharField(max_length=40)
    slug = models.SlugField(max_length=55, unique=True)
    status = models.CharField(
        max_length=12,
        choices=Status.choices,
        default=Status.OPEN,
        db_index=True,
    )
    capacity = models.PositiveSmallIntegerField(
        default=4,
        help_text="Maximum number of covers this table can seat.",
    )
    position = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    # Floor section this table belongs to — drives which waiter sees its orders.
    section = models.ForeignKey(
        "menu.TableSection",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tables",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("position", "label", "id")
        indexes = [
            models.Index(fields=["section", "slug"], name="tablelink_section_slug_idx"),
        ]

    def __str__(self) -> str:
        return self.label


class SectionServer(models.Model):
    """Assignment of a staff member (waiter) to a floor section.

    ``user_id`` is a loose reference to accounts.User (public schema), matching
    Order.handled_by_user_id — avoids a tenant→public cross-app FK.
    """

    section = models.ForeignKey(
        "menu.TableSection",
        on_delete=models.CASCADE,
        related_name="servers",
    )
    user_id = models.IntegerField(
        db_index=True,
        help_text="accounts.User pk of the assigned waiter.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("section", "user_id")


class Shift(models.Model):
    """A single work shift for a staff member, tracked by clock-in and clock-out.

    Lives in the tenant schema (one restaurant's shifts never mix with another's).
    ``user_id`` is a loose reference to accounts.User (public schema), matching
    the Order.handled_by_user_id pattern to avoid a tenant→public cross-app FK.
    ``user_name`` is snapshotted at clock-in for reports that outlive staff changes.

    Labor cost is optional: only calculated when ``hourly_rate`` is non-null.
    """

    user_id = models.IntegerField(
        db_index=True,
        help_text="accounts.User pk of the staff member.",
    )
    user_name = models.CharField(
        max_length=150,
        blank=True,
        help_text="Name snapshot taken at clock-in for reporting.",
    )
    clock_in = models.DateTimeField(db_index=True)
    clock_out = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Null while the shift is still open (not yet clocked out).",
    )
    hourly_rate = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Optional hourly wage rate — used to compute labor cost on the Z-report.",
    )
    note = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-clock_in",)
        indexes = [
            models.Index(fields=("user_id", "clock_in"), name="menu_shift_user_clockin_idx"),
        ]

    def __str__(self) -> str:
        return f"Shift({self.user_name or self.user_id}, {self.clock_in:%Y-%m-%d %H:%M})"

    @property
    def duration_hours(self):
        """Decimal hours worked, or None if still open."""
        if not self.clock_out:
            return None
        return (self.clock_out - self.clock_in).total_seconds() / 3600


class WaiterCall(models.Model):
    """A dine-in customer's request for staff attention, raised from a table QR.

    Lives in the tenant schema (one restaurant's calls never mix with another's).
    Broadcast in real time to the owner/staff WebSocket group on create, and again
    on acknowledge so every staff device clears it together.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        ACKNOWLEDGED = "acknowledged", "Acknowledged"

    table_label = models.CharField(max_length=40, blank=True)
    table_slug = models.SlugField(max_length=55, blank=True)
    note = models.CharField(
        max_length=200,
        blank=True,
        help_text="Optional reason chosen by the customer (e.g. 'Bill', 'Water').",
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.ForeignKey(
        "accounts.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"WaiterCall({self.table_label or self.table_slug}, {self.status})"


class StaffMessage(models.Model):
    """A message on the restaurant's shared internal staff channel (owner + staff).

    Tenant-scoped, persisted for history, and broadcast in real time to the
    owner/staff WebSocket group so every device sees it instantly.
    """

    author = models.ForeignKey(
        "accounts.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    author_name = models.CharField(max_length=80, blank=True)
    body = models.CharField(max_length=1000)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"StaffMessage({self.author_name}: {self.body[:30]})"


class Order(models.Model):
    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Scheduled"  # advance order, not yet released to the kitchen
        PENDING = "pending", "Pending"
        CONFIRMED = "confirmed", "Confirmed"
        PREPARING = "preparing", "Preparing"
        READY = "ready", "Ready"
        OUT_FOR_DELIVERY = "out_for_delivery", "Out for delivery"  # delivery only
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    class FulfillmentType(models.TextChoices):
        PICKUP = "pickup", "Pickup"
        DELIVERY = "delivery", "Delivery"
        TABLE = "table", "Table"

    class PaymentStatus(models.TextChoices):
        UNPAID = "unpaid", "Unpaid"
        PAID = "paid", "Paid"

    # P3 table-session round gate: an unsigned QR round waits for the waiter
    # before it fires to the kitchen; signed/staff rounds confirm at once.
    class ConfirmState(models.TextChoices):
        NONE = "none", "Not a table round"
        PENDING_CONFIRM = "pending_confirm", "Awaiting waiter confirmation"
        CONFIRMED = "confirmed", "Confirmed"
        REJECTED = "rejected", "Rejected by waiter"

    # K-8: canned cancel-reason codes — a required pick-list for staff-initiated
    # cancellations (decline-new-order and cancel-in-progress). Backend stores the
    # CODE; the frontend renders localized labels and sends the code back.
    class CancelReason(models.TextChoices):
        OUT_OF_STOCK = "out_of_stock", "Out of stock"
        TOO_BUSY = "too_busy", "Too busy"
        CLOSING_SOON = "closing_soon", "Closing soon"
        ITEM_UNAVAILABLE = "item_unavailable", "Item unavailable"
        ADDRESS_ISSUE = "address_issue", "Address issue"
        CUSTOMER_REQUEST = "customer_request", "Customer request"
        CONFIRMATION_FAILED = "confirmation_failed", "Confirmation call failed"
        NO_RESPONSE = "no_response", "Restaurant did not confirm in time"
        OTHER = "other", "Other"

    order_number = models.CharField(max_length=20, unique=True, db_index=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING, db_index=True)
    # Platform-level customer link — null for anonymous orders, populated when the customer
    # has a platform account. Anonymous fields below are retained for backward compatibility.
    customer = models.ForeignKey(
        "accounts.Customer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="orders",
    )
    customer_name = models.CharField(max_length=80, blank=True)
    customer_phone = models.CharField(max_length=30, blank=True)
    # Last 9 digits of customer_phone, stored for btree-indexed exact-match search.
    # Auto-maintained by the pre_save signal in menu/signals.py.
    customer_phone_digits = models.CharField(max_length=9, blank=True, default="")
    customer_note = models.TextField(blank=True)
    fulfillment_type = models.CharField(max_length=20, choices=FulfillmentType.choices, blank=True)
    table_label = models.CharField(max_length=40, blank=True)
    table_slug = models.SlugField(max_length=55, blank=True)
    # P3: this order is one round of a table session (null = pickup/delivery
    # or legacy free-text table). table_label/slug stay as snapshots.
    session = models.ForeignKey(
        "menu.TableSession", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="rounds",
    )
    round_number = models.PositiveSmallIntegerField(default=0)
    confirm_state = models.CharField(
        max_length=16, choices=ConfirmState.choices,
        default=ConfirmState.NONE, db_index=True,
    )
    participant_label = models.CharField(max_length=40, blank=True, default="")
    # Multi-branch (Phase 3): the location this order belongs to. Stamped
    # at creation (dine-in via its TableSection's branch, otherwise the
    # storefront's selected branch or the tenant default); historical orders
    # were backfilled to the default branch. PROTECT: a branch with orders
    # can be deactivated but never deleted out from under them.
    branch = models.ForeignKey(
        "Branch",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="orders",
    )
    delivery_address = models.TextField(blank=True)
    delivery_location_url = models.URLField(max_length=500, blank=True)
    delivery_lat = models.FloatField(null=True, blank=True)
    delivery_lng = models.FloatField(null=True, blank=True)
    # Wave D-C: structured dropoff detail (landmark-first addressing).
    delivery_quarter = models.CharField(max_length=120, blank=True)
    delivery_landmark = models.CharField(max_length=200, blank=True)
    delivery_floor = models.CharField(max_length=60, blank=True)
    delivery_instructions = models.CharField(max_length=300, blank=True)
    # Proof of delivery — a short code generated for delivery orders. The customer shows
    # it to the driver, who must enter it to mark the delivery complete. Optional photo URL.
    delivery_code = models.CharField(max_length=12, blank=True, db_index=True)
    delivery_proof_photo_url = models.URLField(max_length=500, blank=True)
    total = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    delivery_fee = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=0,
        help_text="Delivery fee snapshot captured at order placement time.",
    )
    currency = models.CharField(max_length=8, default="MAD")
    wallet_amount_paid = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        help_text="Amount deducted from the customer's wallet at order placement.",
    )
    # Payment state — deliberately distinct from the kitchen `status`. Pickup &
    # delivery are expected to pay up front (wallet at placement, or staff marks
    # cash collected); dine-in (table) runs as an open tab that is settled when
    # the customer leaves. UNPAID until fully covered.
    payment_status = models.CharField(
        max_length=12,
        choices=PaymentStatus.choices,
        default=PaymentStatus.UNPAID,
        db_index=True,
    )
    paid_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the order's bill was fully settled (paid).",
    )
    # K-8: staff-selected reason code for a cancelled order (decline-new-order or
    # cancel-in-progress, both handled by OwnerOrderStatusUpdateView). Blank when
    # the order isn't cancelled, or was cancelled without a reason (back-compat).
    cancel_reason = models.CharField(
        max_length=32,
        choices=CancelReason.choices,
        blank=True,
        default="",
        help_text="Canned reason code for a staff cancellation. Blank if not staff-cancelled.",
    )
    cancel_note = models.CharField(
        max_length=300,
        blank=True,
        default="",
        help_text="Free-text detail supplied when cancel_reason == 'other'.",
    )
    # Order source — 'direct' (QR/subdomain), 'marketplace' (platform unified checkout)
    class Source(models.TextChoices):
        DIRECT = "direct", "Direct"
        MARKETPLACE = "marketplace", "Marketplace"

    source = models.CharField(
        max_length=20,
        choices=Source.choices,
        default=Source.DIRECT,
        db_index=True,
        help_text="Whether this order originated from a direct QR/menu visit or the platform marketplace.",
    )
    commission_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        help_text="Platform commission for marketplace orders (rate × food subtotal).",
    )
    # Snapshot of the marketplace commission RATE (a fraction, 0.10 = 10%) that
    # was applied when this order was placed — copied from the tenant's
    # Profile.marketplace_commission_pct at creation. Persisting the rate means a
    # historical order can be re-audited even after the tenant's rate later
    # changes. Default 0 (non-marketplace orders carry no commission).
    commission_rate_applied = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0"),
        help_text="Snapshot of the commission rate applied (fraction, 0.10 = 10%).",
    )
    commission_captured = models.DecimalField(
        max_digits=10, decimal_places=2, default=0,
        help_text="Commission actually accrued into the platform balance for this order (capture at confirm, less reversals). The PlatformBalanceTransaction journal is the truth; reconcile_platform_balance asserts this equals the journal sum.",
    )
    promotion_discount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        help_text="Discount amount applied by a promotion at order placement time.",
    )
    applied_promotion_name = models.CharField(
        max_length=100,
        blank=True,
        help_text="Snapshot of the promotion name that was applied to this order.",
    )
    # Exact promotion whose use_count this order consumed (21 Dec 2026
    # P1-next B): the name snapshot alone cannot restore the counter on
    # a waiter-rejected table round (names are not unique). Bare integer
    # (not FK) so deleting a promotion never cascades into order
    # history; cleared when the use is restored, so restore runs once.
    applied_promotion_id = models.IntegerField(null=True, blank=True)
    # Exact platform flash sale whose redemption_count this order
    # consumed (21 Dec 2026 next2-B): marketplace checkout claimed the
    # slot but stamped only the sale NAME, so a cancellation could
    # never give the capped slot back. Bare integer, same contract as
    # applied_promotion_id; cleared when the use is restored.
    applied_flash_sale_id = models.IntegerField(null=True, blank=True)
    # Promotion ids merged in from other orders (staff merge / full
    # transfer): their discounts were added onto this order, so a
    # later cancel must restore EVERY consumed use, duplicates kept
    # (the same auto-promo on two rounds consumed two uses).
    merged_promotion_ids = models.JSONField(default=list, blank=True)
    # Heavy29 C R1: deferred (stock_on_confirmation) lines decrement
    # once at owner confirmation; the timestamp is the idempotency
    # marker, stock_shortage records the flagged over-stock lines.
    deferred_stock_decremented_at = models.DateTimeField(null=True, blank=True)
    # P0-5 Magic devis (31 Dec 2026): owner-answered price for the
    # quote/service lines of this order. Null = devis not priced yet
    # (confirm is refused); once set, order.total includes it and a
    # correction adjusts the total by the delta only.
    quote_price = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True)
    quote_priced_at = models.DateTimeField(null=True, blank=True)
    stock_shortage = models.JSONField(default=list, blank=True)
    owner_note = models.TextField(blank=True)
    estimated_ready_minutes = models.PositiveIntegerField(null=True, blank=True)
    # Absolute "ready by" target, stamped = now + estimated_ready_minutes whenever the ETA is
    # written (at placement AND when the owner sets/edits it later). The consumer countdown
    # anchors to THIS, not created_at: the owner means "ready in X minutes FROM NOW", so an ETA
    # set/edited after placement was otherwise measured from the wrong origin (target too early,
    # and raising the ETA to signal a delay moved the target into the past). Null = no ETA
    # (or a pre-migration order → the page falls back to created_at + estimated_ready_minutes).
    estimated_ready_at = models.DateTimeField(null=True, blank=True)
    scheduled_for = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        help_text=(
            "When the customer wants this advance order fulfilled (null = ASAP). "
            "While set and status=SCHEDULED the order is hidden from the kitchen until "
            "the release sweep moves it to PENDING shortly before this time."
        ),
    )
    predispatch_reminder_sent_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Stamped when the ~60-min pre-dispatch push reminder is sent to the customer. "
            "Null = not yet sent. Used to prevent double-sending."
        ),
    )
    sla_notified_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Stamped when the server-side SLA-escalation push is sent to owner/manager "
            "devices for an order left PENDING past Profile.pending_sla_minutes. "
            "Null = not yet escalated. Used so each stale order escalates at most once."
        ),
    )
    tip_amount = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=0,
        help_text="Optional gratuity added by the customer at checkout.",
    )
    points_earned = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Loyalty points credited to the customer for this order. Null = loyalty not active at placement time.",
    )
    loyalty_discount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        help_text="Discount applied by redeeming loyalty points at checkout.",
    )
    redeemed_loyalty_points = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Loyalty points spent on this order's checkout discount. Null = none redeemed.",
    )
    first_order_bonus_points_granted = models.PositiveIntegerField(
        default=0,
        help_text="R7-04: first-order loyalty bonus points granted on this order. Recorded so cancellation reverses the grant (place → cancel → place must not mint points with zero spend).",
    )
    birthday_bonus_points_granted = models.PositiveIntegerField(
        default=0,
        help_text="R7-04: birthday loyalty bonus points granted on this order. Recorded so cancellation reverses the grant.",
    )
    referral_reward_points_granted = models.PositiveIntegerField(
        default=0,
        help_text="R7-27: referral reward points granted on this order (to the referee; the referrer got the same amount). Recorded so cancellation reverses the grant for both sides.",
    )
    # Loose reference to accounts.User (public schema) — the staff member / owner who
    # last advanced this order's status. Powers per-staff work stats and the waiter's
    # own shift view. Loose IntegerField (not FK) to avoid a tenant→public cross-app FK,
    # matching PushSubscription.user_id.
    # Guest COD confirmation call (hardening 12 Dec 2026). A guest COD order
    # is created PENDING + awaiting_call: the kitchen/dispatch must not start
    # until staff phone the customer. Confirm -> confirmed + status CONFIRMED
    # (the normal confirm side-effects run); reject -> rejected + CANCELLED.
    # Non-guest orders stay "none" forever.
    class ConfirmationState(models.TextChoices):
        NONE = "none", "Not required"
        AWAITING_CALL = "awaiting_call", "Awaiting confirmation call"
        CONFIRMED = "confirmed", "Confirmed by phone"
        REJECTED = "rejected", "Rejected on confirmation call"

    confirmation_state = models.CharField(
        max_length=16, choices=ConfirmationState.choices,
        default=ConfirmationState.NONE, db_index=True,
    )
    is_guest_cod = models.BooleanField(default=False, db_index=True)
    # Confirmation-COD lane (guest OR signed-in untrusted, 21 Dec 2026
    # P1): the single counter key for cap/rate/duplicate/blocklist
    # guards. is_guest_cod stays guest-only (payload/badge semantics);
    # is_confirmation_cod is stamped on BOTH lanes so signed orders
    # count toward the same phone/IP caps and feed the blocklist.
    is_confirmation_cod = models.BooleanField(default=False, db_index=True)
    # Trusted cash-on-handover lane (21 Dec 2026 P1-next B): stamped at
    # placement so the trusted lane's per-customer daily cap counts
    # real orders (previously trusted COD was uncapped, uncounted and
    # blocklist-blind). Confirmation/guest lanes keep their own flags.
    is_trusted_cod = models.BooleanField(default=False, db_index=True)
    guest_ip = models.GenericIPAddressField(null=True, blank=True)
    confirmation_decided_at = models.DateTimeField(null=True, blank=True)
    confirmation_decided_by_user_id = models.IntegerField(null=True, blank=True)
    # Product1 own-rider snapshot, stamped at owner confirm.
    own_rider_name = models.CharField(max_length=80, blank=True, default="")
    own_rider_phone = models.CharField(max_length=50, blank=True, default="")
    own_rider_assigned_at = models.DateTimeField(null=True, blank=True)
    handled_by_user_id = models.IntegerField(
        null=True,
        blank=True,
        db_index=True,
        help_text="accounts.User pk of the staff/owner who last advanced this order.",
    )
    fired_course = models.PositiveSmallIntegerField(
        default=1,
        help_text=(
            "Highest course number that has been fired (sent to kitchen). "
            "Items with course <= fired_course are considered fired; items with course > fired_course "
            "are held. Course 0 items are always fired immediately. "
            "Default 1 means course-1 items fire on placement."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    status_updated_at = models.DateTimeField(null=True, blank=True)
    # Set when the post-meal review push has been sent, so the scheduled command
    # that nudges customers ~30 min after completion never double-sends.
    review_prompt_sent_at = models.DateTimeField(null=True, blank=True)
    # OPS-3: client-minted idempotency key for order placement. Allows the SPA
    # to safely retry a timed-out POST without creating a duplicate kitchen ticket.
    # Nullable so legacy orders (no key supplied) are unconstrained; when present
    # the conditional unique constraint below guarantees at-most-one order per key
    # within this tenant schema.
    idempotency_key = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        db_index=True,
        help_text="Client-minted UUIDv4 sent at placement time; used for retry-safe dedup.",
    )
    # next6-B: sha256 of the canonical checkout request that minted
    # idempotency_key (menu.order_service.checkout_idempotency_
    # fingerprint). A replay with a changed cart/customer/channel is
    # refused idempotency_mismatch instead of returning the first
    # order. Blank = legacy order placed before the stamp; replay
    # then lane-checks customer/phone/fulfillment only.
    idempotency_fingerprint = models.CharField(
        max_length=64, blank=True, default="")
    # Confirm centre v1 (29 Dec 2026): denormalised queue fields,
    # maintained only by menu.confirm_centre.record_attempt in the
    # same transaction as the attempt row. next_callback_at is
    # non-null only while PENDING; first_confirmed_at is stamped
    # once on the first PENDING -> CONFIRMED exit, never rewritten.
    next_callback_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    attempt_count = models.PositiveIntegerField(default=0)
    first_confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=("status", "created_at")),
            # Staff "?since=" delta-poll filters status + orders by updated_at (~300 req/min);
            # without this it scans all active rows every tick.
            models.Index(fields=("status", "updated_at")),
            # OPS-4 C: customer_phone used in CRM GROUP BY, win-back, return-rate, search
            # (4 scan paths). A plain db_index on the field alone conflicts with the field
            # definition, so it is expressed as a Meta index instead.
            models.Index(fields=("customer_phone",), name="order_customer_phone_idx"),
            # Indexed suffix-digits for exact-match phone search (btree-friendly).
            # customer_phone btree is useless for LIKE '%..%'; this column stores the
            # last 9 digits so searches hit a btree exact-match instead.
            models.Index(fields=("customer_phone_digits",), name="order_phone_digits_idx"),
            # OPS-4 C: Z-report / digest paid_at range queries filter on (status, paid_at).
            models.Index(fields=("status", "paid_at"), name="order_status_paid_at_idx"),
            models.Index(fields=("status", "next_callback_at"),
                         name="order_status_callback_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["idempotency_key"],
                condition=models.Q(idempotency_key__isnull=False),
                name="uniq_order_idempotency_key",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.order_number} ({self.status})"

    @property
    def requires_prepayment(self) -> bool:
        """Pickup & delivery are pay-now; table (dine-in) is an open tab paid at the end."""
        return self.fulfillment_type in (
            self.FulfillmentType.PICKUP,
            self.FulfillmentType.DELIVERY,
        )

    @property
    def is_paid(self) -> bool:
        return self.payment_status == self.PaymentStatus.PAID

    @property
    def is_scheduled(self) -> bool:
        """True for an advance order still waiting for its release time."""
        return self.status == self.Status.SCHEDULED

    def mark_paid(self, *, save: bool = True):
        """Settle the order's bill. Idempotent.

        R6-08 defence-in-depth: a CANCELLED order never flips to PAID here, no
        matter which caller reaches this method — the view-level 409 in
        OwnerOrderMarkPaidView is the loud guard; this is the backstop so no
        other settle path (void/comp flip, wallet-cover settle) can resurrect a
        cancelled-and-refunded bill.
        """
        from django.utils import timezone as _tz
        if self.status == self.Status.CANCELLED:
            return
        if self.payment_status != self.PaymentStatus.PAID:
            self.payment_status = self.PaymentStatus.PAID
            self.paid_at = _tz.now()
            if save:
                self.save(update_fields=["payment_status", "paid_at", "updated_at"])



class ConfirmationAttempt(models.Model):
    """Confirm centre v1 (29 Dec 2026): append-only owner action log
    on a pending order. Rows are never edited/deleted by the UI; a
    correction is a new row. Recording an outcome never moves the
    order status by itself -- only the existing confirm/cancel paths
    do, and they write their decision row in the same transaction.
    Actor is a loose user id + label snapshot (public-schema user,
    tenant-schema order), matching handled_by_user_id."""

    class Outcome(models.TextChoices):
        NO_ANSWER = "no_answer", "No answer"
        CALLBACK_LATER = "callback_later", "Call back later"
        CONFIRMED = "confirmed", "Confirmed"
        CANCELLED = "cancelled", "Cancelled"
        UNREACHABLE = "unreachable", "Unreachable"
        SNOOZE_CLEARED = "snooze_cleared", "Snooze cleared"
        QUOTE_PRICED = "quote_priced", "Quote priced"
        CALL_STARTED = "call_started", "Call started"
        WHATSAPP_OPENED = "whatsapp_opened", "WhatsApp opened"

    class Channel(models.TextChoices):
        CALL = "call", "Call"
        WHATSAPP = "whatsapp", "WhatsApp"
        MANUAL = "manual", "Manual"

    order = models.ForeignKey(
        Order, on_delete=models.CASCADE, related_name="confirmation_attempts")
    actor_user_id = models.IntegerField(null=True, blank=True)
    actor_label = models.CharField(max_length=150, blank=True, default="")
    outcome = models.CharField(max_length=20, choices=Outcome.choices,
                               db_index=True)
    channel = models.CharField(max_length=12, choices=Channel.choices,
                               default=Channel.MANUAL)
    snooze_until = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=500, blank=True, default="")
    idempotency_key = models.UUIDField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("created_at", "id")
        indexes = [
            models.Index(fields=("order", "created_at"),
                         name="conf_attempt_order_time_idx"),
            models.Index(fields=("outcome", "created_at"),
                         name="conf_attempt_outcome_time_idx"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["order", "idempotency_key"],
                condition=models.Q(idempotency_key__isnull=False),
                name="uniq_conf_attempt_order_idem",
            ),
        ]

    def __str__(self) -> str:
        return f"attempt {self.outcome} order={self.order_id}"


class GuestCodPhoneFlag(models.Model):
    """Per-restaurant guest-COD phone reputation (hardening 12 Dec 2026).

    One row per phone (last-9-digits key, same normalisation as
    Order.customer_phone_digits). ``no_show_count`` increments when staff
    reject a guest order because the confirmation call was unreachable /
    a no-show; reaching Profile.guest_cod_no_show_block_threshold flips
    ``blocked`` and further guest COD orders from that phone are refused.
    Staff can also block/unblock manually (Django admin / future UI).
    """

    phone_digits = models.CharField(max_length=9, unique=True, db_index=True)
    phone = models.CharField(max_length=30, blank=True)
    no_show_count = models.PositiveIntegerField(default=0)
    blocked = models.BooleanField(default=False, db_index=True)
    reason = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-updated_at",)

    def __str__(self) -> str:
        return f"guest-cod {self.phone_digits} no_show={self.no_show_count} blocked={self.blocked}"


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="items")
    dish_slug = models.SlugField(max_length=210)
    dish_name = models.CharField(max_length=200)
    unit_price = models.DecimalField(max_digits=8, decimal_places=2)
    qty = models.PositiveIntegerField(default=1)
    note = models.CharField(max_length=120, blank=True)
    options = models.JSONField(default=list, blank=True)
    subtotal = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    # Per-item kitchen readiness — lets the kitchen tick off individual items on a
    # multi-item ticket instead of an all-or-nothing order status.
    is_ready = models.BooleanField(default=False)
    ready_at = models.DateTimeField(null=True, blank=True)
    # Dine-in item voiding — a waiter can remove a line item from an open tab
    # (e.g. customer changes mind) without cancelling the whole order.
    is_voided = models.BooleanField(default=False)
    voided_at = models.DateTimeField(null=True, blank=True)
    void_reason = models.CharField(max_length=120, blank=True)
    voided_by_user_id = models.IntegerField(null=True, blank=True)
    # V3 — per-item comp: mark a line item free (owner/staff goodwill gesture)
    # without voiding it off the ticket. Mirrors the is_voided/voided_at/void_reason/
    # voided_by_user_id fields above; a comped item stays on the ticket (kitchen still
    # sees it) but contributes 0 to the order total — see _recompute_order_totals.
    is_comped = models.BooleanField(default=False)
    comped_at = models.DateTimeField(null=True, blank=True)
    comp_reason = models.CharField(max_length=300, blank=True)
    comped_by_user_id = models.IntegerField(null=True, blank=True)
    # Course sequencing — snapshot of dish.category.course at placement/append time.
    # 0 = no course / fire immediately; 1–4 = course number held until staff fires it.
    course = models.PositiveSmallIntegerField(
        default=0,
        help_text=(
            "Course snapshot captured at order placement. 0 = fire immediately; "
            "1–4 = held until Order.fired_course reaches this value."
        ),
    )
    # Prep-station snapshot — mirrors Category.station at placement time.
    # Empty string means "no station / show everywhere".
    station = models.CharField(
        max_length=40,
        blank=True,
        default="",
        help_text="Prep station snapshot from Category.station at order placement.",
    )
    # Per-category TVA snapshot (16 Dec 2026): Category.tva_rate at placement
    # time, so a later category edit never rewrites a past receipt's tax
    # breakdown. Null = category had no own rate; the fiscal receipt falls
    # back to the profile default rate at issue time and freezes it there.
    tva_rate = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True, default=None,
        help_text="TVA rate % snapshot from the dish category at order placement. Null = profile default.",
    )
    # Seat-level ordering — captures which seat (cover) ordered this item at a
    # dine-in table.  0 = unassigned (default; today's behavior; one-bill flow).
    # 1..N = seat number set by the waiter at placement/append time.
    # Used by the "split by seat" settle mode: items are grouped per seat and
    # each seat's subtotal can be settled individually.
    # Additive & default-preserving: existing rows carry 0, every API caller that
    # omits the field gets 0, and seat-0 behaves identically to today.
    seat = models.PositiveSmallIntegerField(
        default=0,
        help_text=(
            "Which seat (cover) ordered this item. 0 = unassigned / one bill. "
            "Set by the waiter at placement or append time for split-by-seat billing."
        ),
    )
    # Combo snapshot — when the ordered dish is a combo, this captures the fixed
    # components at placement time so receipt/kitchen views can render sub-lines
    # even if the combo definition changes later. Empty list for non-combo dishes.
    # Schema: [{dish_id, name, qty}] where qty is the per-unit component qty
    # (not pre-multiplied by item.qty — restock math multiplies by item.qty).
    combo_components = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "Placement snapshot of combo components. "
            "Each entry: {dish_id, name, qty} where qty is per-unit (×item.qty to get total). "
            "Empty for non-combo dishes."
        ),
    )

    # Heavy24 A weight-line snapshot: qty stays the legacy integer line
    # count (1 for a weight line); qty_decimal is the real kg amount and
    # subtotal is the ESTIMATED total, bounded by estimated_low/high
    # (tolerance band) until the final weighing. Null/blank = piece line.
    qty_decimal = models.DecimalField(
        max_digits=10, decimal_places=3, null=True, blank=True, default=None,
    )
    unit_label = models.CharField(max_length=40, blank=True, default="")
    selling_mode = models.CharField(max_length=12, blank=True, default="")
    estimated_low = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, default=None,
    )
    estimated_high = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, default=None,
    )
    # Heavy29 C R1 snapshot: stock for this line decrements at owner
    # confirmation (dish.stock_on_confirmation at placement), so a
    # cancel/void before confirmation must not restock it.
    stock_deferred = models.BooleanField(default=False)

    class Meta:
        ordering = ("id",)
        indexes = [
            models.Index(
                condition=models.Q(is_voided=True),
                fields=["voided_at"],
                name="menu_orderitem_voided_at_idx",
            ),
            # Declared to match migration 0066's AddIndex — without it makemigrations
            # wanted to DROP this (still-useful) prep-station filter index.
            models.Index(
                fields=["station"],
                name="menu_orderitem_station_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.qty}x {self.dish_name}"


class OrderPayment(models.Model):
    """Individual payment instalment toward an Order (split-bill / partial settle).

    A single order can carry multiple OrderPayment rows — one per cash or wallet
    instalment.  The authoritative paid total is sum(payments.amount); the legacy
    order.wallet_amount_paid field is kept in sync for wallet payments so that
    daily-digest queries and dashboards that read that column continue to work.

    Note: the one-shot settle endpoints (StaffSettleView, WalletSettleView, etc.)
    do NOT write ledger rows — they simply flip order.payment_status to PAID and
    (for wallet) increment wallet_amount_paid.  For those orders amount_paid
    derives from wallet_amount_paid alone and the payments list is empty.  The
    split-bill endpoint (StaffOrderPaymentView) always writes a row here AND
    keeps wallet_amount_paid consistent, so both read paths remain accurate.
    Exception: OwnerOrderMarkPaidView DOES write a CASH row for the full total
    when the order has no tracked payment at all (POS-UX-2) — the owner's
    "Mark paid" click is the attestation that the cash was collected.
    """

    class Method(models.TextChoices):
        WALLET = "wallet", "Wallet"
        CASH = "cash", "Cash"
        # Daily-readiness: offline card terminal (TPE) recording only —
        # no CMI/online processing; excluded from drawer expected cash.
        CARD = "card", "Card (TPE)"

    order = models.ForeignKey(
        "Order", on_delete=models.CASCADE, related_name="payments"
    )
    amount = models.DecimalField(max_digits=8, decimal_places=2)
    method = models.CharField(max_length=8, choices=Method.choices)
    recorded_by_user_id = models.IntegerField(null=True, blank=True)
    recorded_by_name = models.CharField(max_length=80, blank=True)
    note = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    # OPS-3 contract D: client idempotency key for the DB-level replay backstop.
    # When present, a UniqueConstraint guarantees that the same key cannot produce
    # two OrderPayment rows even if the Redis cache is down and the short-circuit
    # check misses. The endpoint catches IntegrityError on a duplicate and returns
    # the existing row instead of failing or double-charging.
    idempotency_key = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        help_text="Client-minted key; uniqueness enforced by DB constraint when non-null.",
    )
    # Heavy26 B: hash of the tender intent the key was minted for
    # (method + explicit amount vs omitted/full-outstanding). An
    # omitted-amount replay of an explicit partial used to silently
    # return the partial as success, stranding the remainder.
    # Blank = legacy row (stored-field checks only).
    idempotency_fingerprint = models.CharField(
        max_length=64, blank=True, default="")

    # ── Payment-method correction audit trail (OPS-2 contract D) ──────────────
    # A staff member may have recorded the wrong tender type (cash vs wallet).
    # These fields allow relabelling without touching the wallet ledger.
    # Boundary: changing `method` here only affects the Z-report cash/wallet split
    # and the owner order-detail view. It does NOT move money: the WalletTransaction
    # and Customer.wallet_balance are NEVER updated by a correction.
    original_method = models.CharField(
        max_length=8,
        blank=True,
        help_text=(
            "The method value before the first correction. "
            "Blank = this payment has never been corrected."
        ),
    )
    corrected_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the method was last corrected.",
    )
    corrected_by_name = models.CharField(
        max_length=80,
        blank=True,
        help_text="Display name of the staff member who corrected the method.",
    )

    class Meta:
        ordering = ("created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["idempotency_key"],
                condition=models.Q(idempotency_key__isnull=False),
                name="uniq_orderpayment_idempotency_key",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.method} {self.amount} for order {self.order_id}"


class AnalyticsEvent(models.Model):
    event_type = models.CharField(max_length=48, db_index=True)
    path = models.CharField(max_length=320, blank=True)
    category_slug = models.SlugField(max_length=160, blank=True)
    dish_slug = models.SlugField(max_length=210, blank=True)
    source = models.CharField(max_length=48, blank=True)
    session_id = models.CharField(max_length=64, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=("event_type", "created_at")),
            models.Index(fields=("category_slug", "created_at")),
            models.Index(fields=("dish_slug", "created_at")),
        ]

    def __str__(self) -> str:
        return f"{self.event_type} @ {self.created_at:%Y-%m-%d %H:%M:%S}"


class Campaign(models.Model):
    """Owner broadcast push campaign to past customers of this tenant.

    ``created_by_user_id`` is a bare integer reference to the public-schema
    accounts.User — no cross-schema FK. audience_count is set at creation;
    sent_count is updated best-effort after dispatch (fire-and-forget).
    """

    title = models.CharField(max_length=80)
    message = models.CharField(max_length=200)
    created_by_user_id = models.IntegerField(null=True)
    audience_count = models.IntegerField(default=0)
    sent_count = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"Campaign({self.title!r}, {self.created_at:%Y-%m-%d})"


class ClosureDate(models.Model):
    """
    A specific calendar date on which the restaurant is closed.
    Any date listed here will cause get_is_open_now (in tenancy/serializers.py)
    to return False regardless of the weekly business-hours schedule.
    """

    date = models.DateField(
        unique=True,
        db_index=True,
        help_text="The calendar date on which the restaurant is closed (YYYY-MM-DD).",
    )
    label = models.CharField(
        max_length=100,
        blank=True,
        help_text="Optional reason / holiday name shown to the owner (e.g. 'Christmas Day').",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("date",)

    def __str__(self) -> str:
        suffix = f" — {self.label}" if self.label else ""
        return f"Closure {self.date}{suffix}"


class Rating(models.Model):
    """
    Customer rating for a completed order — tenant-scoped (stored per restaurant schema).

    One rating per order, enforced by the OneToOneField.  Score is 1–5.
    Comment is optional.  No auth required — any caller who knows the order
    number and the order is completed can post a rating.
    """

    order = models.OneToOneField(
        Order,
        on_delete=models.CASCADE,
        related_name="rating",
    )
    # Platform-level customer link — populated when the customer has an account.
    # Enables per-customer rating history without exposing anonymous ratings.
    customer = models.ForeignKey(
        "accounts.Customer",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="restaurant_ratings",
    )
    score = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(5)],
    )
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    # Owner reply — the restaurant can post a public response visible to the customer.
    owner_reply = models.TextField(blank=True, default="")
    owner_reply_at = models.DateTimeField(null=True, blank=True)

    # Moderation (14 Dec 2026, anti review-burying): owner report ->
    # "reported" (comment suppressed publicly, score STILL counts);
    # platform admin confirm -> "hidden" (excluded from every public
    # read/average); admin restore or owner withdraw -> "visible".
    # The case + audit trail live in accounts.RatingModerationReport.
    class ModerationStatus(models.TextChoices):
        VISIBLE = "visible", "Visible"
        REPORTED = "reported", "Reported — pending admin review"
        HIDDEN = "hidden", "Hidden by platform admin"

    moderation_status = models.CharField(
        max_length=12, choices=ModerationStatus.choices,
        default=ModerationStatus.VISIBLE, db_index=True,
    )
    moderation_reason = models.CharField(max_length=16, blank=True, default="")
    moderation_reported_at = models.DateTimeField(null=True, blank=True)
    moderation_reported_by_user_id = models.IntegerField(null=True, blank=True)
    moderation_hidden_at = models.DateTimeField(null=True, blank=True)
    moderation_hidden_by_user_id = models.IntegerField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"Rating {self.score}/5 for {self.order.order_number}"


class WaitlistEntry(models.Model):
    """
    Customer waitlist entry for a fully-booked time slot.
    Tenant-scoped — stored per restaurant schema.
    """

    class Status(models.TextChoices):
        WAITING = "waiting", "Waiting"
        NOTIFIED = "notified", "Notified"
        CONVERTED = "converted", "Converted"
        EXPIRED = "expired", "Expired"

    booked_for = models.DateTimeField(
        help_text="The desired date/time slot the customer is waiting for.",
        db_index=True,
    )
    party_size = models.PositiveSmallIntegerField(default=1)
    name = models.CharField(max_length=150)
    phone = models.CharField(max_length=50, blank=True)
    email = models.EmailField(blank=True)
    notes = models.TextField(blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.WAITING,
        db_index=True,
    )
    notified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("created_at",)

    def __str__(self) -> str:
        return f"Waitlist: {self.name} for {self.booked_for} (party of {self.party_size})"


class Promotion(models.Model):
    """
    Restaurant-level promotion (discount applied automatically at checkout).

    Promotions are tenant-scoped. The best (highest discount) currently-active
    promotion is applied when a customer places an order. The discount amount is
    snapshotted on the Order and the use_count is incremented atomically inside
    the order-placement transaction.

    Types:
      - percentage   → discount_value % off the food subtotal
      - fixed        → discount_value fixed amount off the food subtotal
      - free_delivery → waive the delivery fee entirely
    """

    class Type(models.TextChoices):
        PERCENTAGE = "percentage", "Percentage off"
        FIXED = "fixed", "Fixed amount off"
        FREE_DELIVERY = "free_delivery", "Free delivery"

    name = models.CharField(max_length=100)
    description = models.CharField(max_length=200, blank=True)
    promo_type = models.CharField(max_length=20, choices=Type.choices, default=Type.PERCENTAGE)
    discount_value = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=0,
        help_text="Percentage (0–100) for percentage type; fixed amount for fixed type. Ignored for free_delivery.",
    )
    min_order_amount = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=0,
        help_text="Minimum food subtotal required to apply this promotion.",
    )
    days = models.JSONField(
        default=list,
        blank=True,
        help_text="Days active: ['mon','tue',...]. Empty list = every day.",
    )
    time_start = models.CharField(
        max_length=5,
        blank=True,
        help_text="HH:MM — start of active time window. Blank = all day.",
    )
    time_end = models.CharField(
        max_length=5,
        blank=True,
        help_text="HH:MM — end of active time window. Blank = all day.",
    )
    active_from = models.DateField(
        null=True,
        blank=True,
        help_text="Start date (inclusive). Null = no start boundary.",
    )
    active_until = models.DateField(
        null=True,
        blank=True,
        help_text="End date (inclusive). Null = no end boundary.",
    )
    is_active = models.BooleanField(default=True, db_index=True)
    max_uses = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Maximum number of orders this promotion applies to. Null = unlimited.",
    )
    use_count = models.PositiveIntegerField(default=0)
    code = models.CharField(
        max_length=20,
        blank=True,
        db_index=True,
        help_text=(
            "Optional customer-redeemable code (e.g. WELCOME10). "
            "When set, the promotion is NOT applied automatically — the customer must enter it at checkout. "
            "Leave blank for auto-applied promotions."
        ),
    )
    is_platform_flash = models.BooleanField(
        default=False,
        help_text="True if created by the platform as a flash sale campaign.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"{self.name} ({self.promo_type})"


class PushSubscription(models.Model):
    """
    Browser Web Push subscription for a tenant owner/staff member.
    Stored in the tenant schema so each restaurant's subscriptions are isolated.
    Subscriptions are registered from the owner dashboard and used to send
    native OS notifications when a new order arrives, even when the tab is closed.
    """

    # Loose integer reference to accounts.User — avoids cross-app FK at model level.
    user_id = models.IntegerField(db_index=True, help_text="accounts.User pk")
    # W3C Push API subscription fields. Heavy29-D: auth secret is
    # Fernet-encrypted at rest (auth_encrypted; auth property keeps
    # the API, legacy plaintext rows still read).
    endpoint = models.TextField(unique=True)
    p256dh = models.TextField(help_text="Client public key (URL-safe base64)")
    auth_encrypted = models.CharField(
        max_length=512, blank=True, default="",
        help_text="Auth secret, Fernet-encrypted (heavy29-D)",
    )

    @property
    def auth(self) -> str:
        from config.secret_crypto import decrypt_push_auth

        return decrypt_push_auth(self.auth_encrypted)

    @auth.setter
    def auth(self, raw) -> None:
        from config.secret_crypto import encrypt_push_auth

        self.auth_encrypted = encrypt_push_auth(raw)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self) -> str:
        return f"PushSubscription user={self.user_id} {self.endpoint[:60]}"


class LoyaltyConfig(models.Model):
    """
    Per-tenant loyalty programme configuration.
    Only one row should exist per tenant schema (enforced in the view layer).
    """

    enabled = models.BooleanField(
        default=False,
        help_text="Whether the loyalty programme is active for this restaurant.",
    )
    points_per_unit = models.PositiveIntegerField(
        default=10,
        help_text="Loyalty points earned per 1 unit of currency spent (e.g. 10 = 10 pts per $1).",
    )
    redeem_threshold = models.PositiveIntegerField(
        default=100,
        help_text="Minimum points balance required before a customer can redeem.",
    )
    points_value = models.DecimalField(
        max_digits=8,
        decimal_places=4,
        default="0.0100",
        help_text="Currency value of one loyalty point (e.g. 0.01 = 1 pt is worth $0.01).",
    )
    # ── C3: Tier progression ─────────────────────────────────────────────────
    tier_enabled = models.BooleanField(
        default=False,
        help_text="Enable Bronze/Silver/Gold tier progression. Silver and Gold members earn points faster.",
    )
    tier_silver_threshold = models.PositiveIntegerField(
        default=500,
        help_text="Lifetime points required to reach Silver tier.",
    )
    tier_gold_threshold = models.PositiveIntegerField(
        default=2000,
        help_text="Lifetime points required to reach Gold tier.",
    )
    tier_silver_multiplier = models.DecimalField(
        max_digits=4, decimal_places=2, default="1.50",
        help_text="Points-per-unit multiplier for Silver members (e.g. 1.5 = 50% bonus).",
    )
    tier_gold_multiplier = models.DecimalField(
        max_digits=4, decimal_places=2, default="2.00",
        help_text="Points-per-unit multiplier for Gold members (e.g. 2.0 = double points).",
    )
    # ── C3: Bonus events ─────────────────────────────────────────────────────
    first_order_bonus_points = models.PositiveIntegerField(
        default=0,
        help_text="Bonus points awarded on a customer's first order at this restaurant. 0 = disabled.",
    )
    birthday_bonus_points = models.PositiveIntegerField(
        default=0,
        help_text="Bonus points awarded when a customer orders on their birthday. 0 = disabled.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Loyalty Config"

    def __str__(self) -> str:
        return f"LoyaltyConfig (enabled={self.enabled}, {self.points_per_unit}pts/unit)"


class LoyaltyTransaction(models.Model):
    """R7-26: audit trail for manual loyalty-point adjustments.

    The owner grant endpoint used to bump Customer.loyalty_points with no record
    of who, how much, or why — a silent balance edit with no audit trail. Every
    manual adjustment now writes one row here, in the same atomic block as the
    balance update, so the ledger can never diverge from the balance.
    """

    customer = models.ForeignKey(
        "accounts.Customer",
        on_delete=models.CASCADE,
        related_name="loyalty_transactions",
        help_text="Customer whose global loyalty balance was adjusted.",
    )
    delta = models.IntegerField(
        help_text="Points granted (+) or deducted (-).",
    )
    balance_after = models.IntegerField(
        help_text="Customer.loyalty_points immediately after this adjustment.",
    )
    reason = models.CharField(
        max_length=500,
        blank=True,
        default="",
        help_text="Why the adjustment was made (owner-supplied).",
    )
    actor_user_id = models.IntegerField(
        null=True,
        blank=True,
        help_text="Id of the owner/staff user who made the adjustment.",
    )
    actor_name = models.CharField(
        max_length=120,
        blank=True,
        default="",
        help_text="Display name of the user who made the adjustment.",
    )
    # Heavy24 B: client dedupe for the grant call -- a lost-response
    # retry replays this row instead of granting twice. The view
    # namespaces the key with the tenant schema.
    idempotency_key = models.CharField(
        max_length=120, null=True, blank=True, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        verbose_name = "Loyalty Transaction"

    def __str__(self) -> str:
        return f"LoyaltyTransaction customer={self.customer_id} delta={self.delta}"


class CurrencyRate(models.Model):
    """
    Platform-wide exchange rates anchored to MAD (Moroccan Dirham).

    mad_per_unit: how many MAD equal 1 unit of this currency.
      e.g.  EUR → 10.90  means 1 EUR = 10.90 MAD
            MAD →  1.00  (always 1, the base currency)

    To convert a MAD price to display currency:
        display_price = mad_price / mad_per_unit

    Updated daily via the `fetch_currency_rates` management command,
    or manually through the Django admin.
    """

    code = models.CharField(max_length=3, unique=True, help_text="ISO 4217 code, e.g. EUR")
    name = models.CharField(max_length=60)
    symbol = models.CharField(max_length=10, help_text="Display symbol, e.g. €")
    mad_per_unit = models.DecimalField(
        max_digits=12,
        decimal_places=6,
        help_text="How many MAD equal 1 unit of this currency (1 for MAD itself).",
    )
    is_active = models.BooleanField(default=True, help_text="Shown to customers when active.")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["code"]
        verbose_name = "Currency Rate"
        verbose_name_plural = "Currency Rates"

    def __str__(self) -> str:
        return f"{self.code} — 1 {self.code} = {self.mad_per_unit} MAD"


class HappyHour(models.Model):
    """Time-based pricing rule: discount *percent_off* % from dish.price during the window.

    Semantics (enforced in menu/pricing.py):
    - percent_off applies to dish.price ONLY; option price_delta is never discounted.
    - When several active rules match a dish, the LARGEST percent_off wins.
    - Empty categories M2M = rule covers ALL categories.
    - Overnight windows: start_time > end_time → wraps midnight.
    - Time source = tenant-local wall-clock (_profile_now in menu/views.py).
    - Max 8 rows per tenant (validated in HappyHourSerializer on create).
    """

    name = models.CharField(max_length=80)
    days = models.JSONField(
        default=list,
        help_text="List of weekday ints — 0=Monday … 6=Sunday (Python weekday() convention).",
    )
    start_time = models.TimeField()
    end_time = models.TimeField()
    percent_off = models.PositiveSmallIntegerField(
        help_text="Percentage discount applied to dish.price (1–90).",
    )
    categories = models.ManyToManyField(
        Category,
        blank=True,
        related_name="happy_hours",
        help_text="Restrict rule to these categories. Empty = all categories.",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)

    def __str__(self) -> str:
        return f"HappyHour({self.name!r}, -{self.percent_off}%)"


class CustomerNote(models.Model):
    """Private, per-tenant note about a customer.

    Lives in the tenant schema so it is never shared across restaurants.
    ``customer_id`` is a bare integer reference to the public-schema
    ``accounts.Customer.id`` (no FK constraint across schemas).

    At most one row per customer per tenant (enforced by unique_together).
    """

    customer_id = models.IntegerField(
        db_index=True,
        help_text="Refers to accounts.Customer.id (public schema) — no DB-level FK.",
    )
    notes = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("customer_id",)]
        ordering = ["-updated_at"]

    def __str__(self) -> str:  # pragma: no cover
        return f"CustomerNote customer_id={self.customer_id}"


class Ingredient(models.Model):
    """Stock-tracked ingredient used in dish recipes.

    B3 Phase 2: Owners define ingredients (flour, chicken breast, etc.) with
    a unit and a per-unit cost.  When a RecipeLine links a dish to this
    ingredient with a quantity, every confirmed order automatically depletes
    stock_quantity by (recipe_line.quantity × ordered_qty) inside the
    PlaceOrder / MarketplacePlaceOrder atomic transaction.
    """

    UNIT_CHOICES = [
        ("g", "g"),
        ("kg", "kg"),
        ("ml", "ml"),
        ("L", "L"),
        ("unit", "unit"),
        ("oz", "oz"),
        ("lb", "lb"),
        ("tsp", "tsp"),
        ("tbsp", "tbsp"),
    ]

    name = models.CharField(max_length=120)
    unit = models.CharField(max_length=8, choices=UNIT_CHOICES, default="unit")
    stock_quantity = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        default=Decimal("0.000"),
        help_text="Current stock level in the ingredient's unit.",
    )
    low_stock_threshold = models.DecimalField(
        max_digits=12,
        decimal_places=3,
        null=True,
        blank=True,
        help_text="Alert when stock_quantity falls at or below this value. null = no alert.",
    )
    cost_per_unit = models.DecimalField(
        max_digits=10,
        decimal_places=4,
        null=True,
        blank=True,
        help_text="Cost per unit in the venue's default currency. Used for food-cost% on Z-report.",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return f"{self.name} ({self.unit})"


class RecipeLine(models.Model):
    """One ingredient line in a dish's recipe (bill of materials).

    Quantity is measured in the Ingredient's unit.
    Unique per (dish, ingredient) pair — use PATCH to change the quantity.
    """

    dish = models.ForeignKey(Dish, on_delete=models.CASCADE, related_name="recipe_lines")
    ingredient = models.ForeignKey(
        Ingredient, on_delete=models.CASCADE, related_name="recipe_lines"
    )
    quantity = models.DecimalField(
        max_digits=10,
        decimal_places=3,
        help_text="Amount of the ingredient consumed per one serving of this dish.",
    )

    class Meta:
        unique_together = [("dish", "ingredient")]

    def __str__(self) -> str:
        return f"{self.dish.name}: {self.quantity} {self.ingredient.unit} {self.ingredient.name}"


# ── Cash Drawer ───────────────────────────────────────────────────────────────


class DrawerSession(models.Model):
    """A single cash-drawer shift session (Toast/Square parity).

    An owner opens the drawer with an opening float, records pay-ins/pay-outs
    during the day, and closes it with a blind count (no peeking at the expected
    amount first). The system then computes expected = opening_float + cash
    collected since open and records the over/short variance.

    Default-preserving: tenants that never open a drawer have no rows here and
    see no change in any existing behaviour.

    Status lifecycle:
      open  →  closed
    Only one session may be OPEN at a time (enforced in the view).
    """

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        CLOSED = "closed", "Closed"

    # Loose reference to accounts.User (public schema) — avoids cross-schema FK.
    opened_by_user_id = models.IntegerField(
        null=True,
        blank=True,
        db_index=True,
        help_text="accounts.User pk of the owner/staff who opened the drawer.",
    )
    opened_by_name = models.CharField(
        max_length=150,
        blank=True,
        help_text="Display-name snapshot taken at open time.",
    )
    opening_float = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Cash placed in the drawer before service begins (float/seed money).",
    )
    opened_at = models.DateTimeField(db_index=True)
    status = models.CharField(
        max_length=8,
        choices=Status.choices,
        default=Status.OPEN,
        db_index=True,
    )
    closed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the drawer was closed (blind count submitted).",
    )
    closed_by_user_id = models.IntegerField(
        null=True,
        blank=True,
        help_text="accounts.User pk of the owner/staff who closed the drawer.",
    )
    closed_by_name = models.CharField(
        max_length=150,
        blank=True,
    )
    # Blind-count close: the closer counts bills/coins and enters the total
    # WITHOUT seeing the expected amount first.
    counted_total = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Physical count entered by the closer (blind — before seeing expected).",
    )
    # Computed at close time and stored for fast Z-report reads.
    # expected = opening_float + sum(cash payments since opened_at) + sum(pay-in amounts) - sum(pay-out amounts)
    expected_total = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Expected drawer balance computed at close: float + cash sales + pay-ins − pay-outs.",
    )
    # over_short = counted_total − expected_total (positive = over, negative = short)
    over_short = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Variance: counted − expected. Positive = overage, negative = shortage.",
    )
    note = models.CharField(max_length=300, blank=True)
    # Heavy29 B: durable open/close idempotency. Open/close had no
    # key at all -- an exact close retry after a new session opened
    # closed the NEW session with the old counted total, and an
    # open retry 409'd indistinguishably from another manager's
    # session. Unique per tenant schema; replay is payload-bound
    # (float/note for open, counted/note fingerprint for close).
    open_idempotency_key = models.CharField(
        max_length=128, null=True, blank=True, unique=True)
    open_idempotency_fingerprint = models.CharField(
        max_length=64, blank=True, default="")
    close_idempotency_key = models.CharField(
        max_length=128, null=True, blank=True, unique=True)
    close_idempotency_fingerprint = models.CharField(
        max_length=64, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-opened_at",)
        indexes = [
            models.Index(fields=("status", "opened_at"), name="menu_drawer_status_opened_idx"),
        ]

    def __str__(self) -> str:
        return f"DrawerSession(opened={self.opened_at:%Y-%m-%d %H:%M}, status={self.status})"


class DrawerTransaction(models.Model):
    """A manual cash movement against an open DrawerSession.

    ``kind`` = pay_in  → cash added to drawer (e.g. paid petty-cash in)
    ``kind`` = pay_out → cash removed from drawer (e.g. paid supplier)

    These affect the expected total at close:
      expected += sum(pay_in.amount) − sum(pay_out.amount)
    """

    class Kind(models.TextChoices):
        PAY_IN = "pay_in", "Pay-in"
        PAY_OUT = "pay_out", "Pay-out"

    session = models.ForeignKey(
        DrawerSession,
        on_delete=models.CASCADE,
        related_name="transactions",
    )
    kind = models.CharField(max_length=8, choices=Kind.choices, db_index=True)
    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        help_text="Positive value. Direction is determined by ``kind``.",
    )
    reason = models.CharField(
        max_length=200,
        blank=True,
        help_text="Free-text reason for this cash movement (e.g. 'Milk supplier', 'Petty cash').",
    )
    recorded_by_user_id = models.IntegerField(null=True, blank=True)
    recorded_by_name = models.CharField(max_length=150, blank=True)
    at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    # Heavy25 B: durable idempotency (was a 5-minute cache marker --
    # a retry after TTL/flush, or a concurrent double-tap, recorded
    # the cash movement twice and skewed the close expected total).
    # Unique per tenant schema; replay compares session/kind/amount/
    # reason and refuses a changed payload.
    idempotency_key = models.CharField(
        max_length=128, null=True, blank=True, unique=True)

    class Meta:
        ordering = ("at", "id")

    def __str__(self) -> str:
        return f"DrawerTransaction({self.kind} {self.amount} @ {self.at:%H:%M})"


# ── Phase 3: immutable commission statements ──────────────────────────────
# The owner commission statement (menu.commission_statement) used to be
# recomputed from live Order rows on every fetch, so a later void/cancel
# silently rewrote a prior month's invoiced total. Once a month is ISSUED,
# these two models hold the frozen snapshot the statement serves instead.
# Tenant-schema models (menu is a TENANT app): every tenant gets its own
# statement history. See DESIGN-PHASE3.md §2.


class CommissionStatement(models.Model):
    """One issued (frozen) monthly commission statement — one row per
    (year, month, revision). Reissuing a month creates revision N+1 and
    marks revision N ``superseded``; the superseded rows are retained as
    the audit trail and are never served or mutated again."""

    class Status(models.TextChoices):
        ISSUED = "issued", "Issued"
        SUPERSEDED = "superseded", "Superseded"

    year = models.PositiveIntegerField()
    month = models.PositiveSmallIntegerField()
    revision = models.PositiveIntegerField(default=1)
    issued_at = models.DateTimeField(auto_now_add=True)
    # Platform-level user id (accounts.User lives in the public schema) —
    # stored as a bare int, service-layer resolved, per the codebase's
    # cross-schema reference pattern (cf. CustomerOrderRef).
    issued_by = models.BigIntegerField(null=True, blank=True)
    # Required when revision > 1 (enforced by the issue flow): why the
    # month was reissued.
    reissue_reason = models.TextField(blank=True, default="")
    # The timezone the month bucket was computed in (tenant-local).
    tz_name = models.CharField(max_length=64, blank=True, default="")
    # The exact summary / per-currency dicts served by the API at issue
    # time — frozen verbatim so a served statement can never drift.
    summary = models.JSONField(default=dict)
    per_currency = models.JSONField(default=list)
    status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.ISSUED, db_index=True
    )

    class Meta:
        ordering = ("year", "month", "revision")
        constraints = [
            models.UniqueConstraint(
                fields=("year", "month", "revision"),
                name="unique_commission_statement_revision",
            )
        ]

    def __str__(self) -> str:
        return (
            f"CommissionStatement({self.year}-{self.month:02d} "
            f"rev{self.revision} {self.status})"
        )


class CommissionStatementLine(models.Model):
    """One frozen statement row — a verbatim copy of one served order row
    at issue time. ``order_id`` is a bare int (not an FK) so the frozen row
    survives even if the order row is later deleted; money fields are
    Decimals mirroring the served row shape."""

    statement = models.ForeignKey(
        CommissionStatement,
        on_delete=models.CASCADE,
        related_name="lines",
    )
    order_number = models.CharField(max_length=20)
    order_id = models.BigIntegerField(db_index=True)
    created_at = models.DateTimeField()
    customer_name = models.CharField(max_length=80, blank=True, default="")
    total = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    delivery_fee = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    commission_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    commission_rate_applied = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0")
    )
    commission_captured = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    # "captured" | "partial" | "reversed" | "pending" — capture state at freeze time.
    capture_status = models.CharField(max_length=16, blank=True, default="")
    net_payout = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    currency = models.CharField(max_length=8, default="MAD")
    status = models.CharField(max_length=20, blank=True, default="")
    # D-01 (Run 8): payment state at freeze time — under G1 placement billing
    # an unpaid COD order is billed like a paid one, so the frozen row must
    # record which billed rows are still-uncollected cash. "" = frozen before
    # this column existed (served without a payment marker).
    payment_status = models.CharField(max_length=12, blank=True, default="")
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ("sort_order", "id")

    def __str__(self) -> str:
        return f"CommissionStatementLine({self.order_number} {self.total} {self.currency})"


# R6-07: the per-branch availability and staff-assignment models were
# deleted as dead — no code read them and the multi-branch wiring they
# implied was never built. Branch itself stays: one
# physical location of a tenant account (DESIGN-PHASE3.md §1, Option B).
# Wiring multi-branch is a separate future phase, not this one.


class Branch(models.Model):
    """One physical location of a tenant account. Exactly one branch per
    tenant is the default (enforced in save()); every tenant got one from
    the backfill migration, built from its Profile."""

    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True)
    address = models.TextField(blank=True)
    phone = models.CharField(max_length=30, blank=True)
    whatsapp = models.CharField(max_length=30, blank=True)
    # Blank → the account Profile's timezone / hours apply (Profile stays
    # the account-level fallback; these fields are stored but never
    # evaluated — R7-19: the per-branch override was never wired).
    timezone = models.CharField(max_length=64, blank=True)
    business_hours_schedule = models.JSONField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    is_default = models.BooleanField(default=False)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("sort_order", "name")

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if self.is_default:
            # Exactly one default per tenant: promoting this branch demotes
            # any other. (Done after save so the row itself is persisted.)
            Branch.objects.exclude(pk=self.pk).filter(is_default=True).update(
                is_default=False
            )

    def __str__(self) -> str:
        return self.name


class FiscalCounter(models.Model):
    """Sequential fiscal-receipt numbering, one row per calendar year.

    Moroccan factures must carry a continuous sequential number. The counter
    row is locked with select_for_update inside the issue transaction, so
    concurrent issues can never mint the same number or skip one on rollback
    (the increment rolls back with the receipt). Tenant-schema scoped: each
    restaurant numbers its own receipts from 1 each year.
    """

    year = models.PositiveIntegerField(unique=True)
    last_number = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"fiscal {self.year}: {self.last_number}"


class FiscalReceipt(models.Model):
    """Issued fiscal receipt (facture) for one order — immutable snapshot.

    Issued once per order (re-issue returns the same receipt/number: a
    reprint is not a new facture). ``snapshot`` freezes everything printed:
    legal identity (name/ICE/RC/IF/patente/address), lines, per-rate TVA
    breakdown (HT/TVA/TTC), payment methods and totals, so later profile or
    menu edits never alter an issued document.
    """

    order = models.OneToOneField(Order, on_delete=models.PROTECT, related_name="fiscal_receipt")
    year = models.PositiveIntegerField(db_index=True)
    number = models.PositiveIntegerField()
    snapshot = models.JSONField(default=dict)
    issued_by_user_id = models.IntegerField(null=True, blank=True)
    issued_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ("-issued_at",)
        constraints = [
            models.UniqueConstraint(fields=["year", "number"], name="uniq_fiscal_year_number"),
        ]

    @property
    def display_number(self) -> str:
        # Next142 A fresh (next141 residual lead): the
        # facture filename/PDF/payload served the stored
        # year/number verbatim -- a garbage year
        # (0/1999/2101/99999, non-int respelling) or
        # number (0/negative/non-int/huge) printed as a
        # facture identity. Plain write shape only
        # (year 2000-2100, the commission period range;
        # number a plain positive id, no six-digit cap
        # on the sequential counter); garbage reads 0.
        _year = self.year
        if isinstance(_year, bool) \
                or not isinstance(_year, int) \
                or not 2000 <= _year <= 2100:
            _year = 0
        _number = self.number
        if isinstance(_number, bool) \
                or not isinstance(_number, int) \
                or not 1 <= _number <= 10 ** 18:
            _number = 0
        return f"{_year}-{_number:06d}"

    def __str__(self) -> str:
        return f"Facture {self.display_number} (order {self.order_id})"


# P3 table-session models live in their own module (parallel-track diff
# hygiene); imported here so the menu app registry + migrations see them.
from .table_session_models import (  # noqa: E402,F401
    SessionParticipant,
    SessionPayment,
    TableSession,
)
