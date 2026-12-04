"""Seed a dedicated TEST tenant with full, clearly-marked test data.

Rostoy TEST-seed programme (1 Dec 2026, user direction: full test data
first, test everything, before launch). The Chez Hassan owner call waits
until the seed + test pass is done.

Ground rules (see ~/workspace/rostoy-waveM/test-seed-plan-2026-12-01.md):
- TEST tenant ONLY. This command is hard-coded to slug/schema ``test``;
  it takes no tenant argument, so it can never be pointed at ``demo``
  (live staged order + waiter call for the user's rehearsal) or at any
  real restaurant tenant.
- Every seeded row is TEST-marked: order numbers ``TEST-...``, customer
  names/emails ``test-*``, wallet notes ``TEST SEED``.
- Create-only by default: re-running tops up missing rows, never
  duplicates, never overwrites owner edits (same policy as
  ``tenancy/management/commands/seed_plans.py``). ``--reset`` wipes ONLY
  the ``test`` tenant and rebuilds from zero. ``purge_test_data`` deletes
  the whole TEST tenant.
- Seeded staff users share one documented TEST-only password
  (``TEST_STAFF_PASSWORD``) so the test pass can log in as owner, waiter,
  or clocked-out staff; set on every run, not just first creation.
- The seed finishes by publishing the TEST menu (GAP-3): the public
  storefront gate requires ``Profile.is_menu_published``.
- Seeded reservations carry ``source="reservation"`` (GAP-6): the owner
  reservations list only shows Leads whose source is in
  ``sales/sla.py``'s ``RESERVATION_SOURCES``; set on every run, not just
  first creation, so an operator-cleared source is restored.
- No notifications: the seeder writes rows directly through the ORM; it
  never calls a view, task, or notifier. As a guard it forces the TEST
  tenant's Profile notification switches OFF and sets every seeded
  customer's notify_* flags False before seeding anything.
- All amounts MAD, French menu (tagines, couscous, pastilla, mint tea).
  No real phones/emails/customers: test phones live in +212 600 971 xxx.
"""

from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.utils import timezone
from django_tenants.utils import schema_context

from tenancy.models import Domain, Plan, Profile, Tenant

TEST_SLUG = "test"
TEST_SCHEMA = "test"
TEST_DOMAIN = "test.menu.ibnbatoutaweb.com"
TEST_TENANT_NAME = "Restaurant Test — Chez Test"
TEST_TZ = ZoneInfo("Africa/Casablanca")
TEST_MARK = "TEST SEED"

# Fixed seed-day clock (2026-12-01 08:00 UTC): shifts and drawer sessions
# key on it, so a re-run on any later day still finds the same rows
# instead of minting a second shift/session per day.
SEED_DAY_OPEN = datetime(2026, 12, 1, 8, 0, tzinfo=dt_timezone.utc)
SEED_DAY_BEFORE_OPEN = datetime(2026, 11, 30, 8, 0, tzinfo=dt_timezone.utc)

# Test phones live in +212 600 971 xxx — distinct from every PG test
# file's phone-sequence base (600910010 ... 600970010 reserved so far).
TEST_PHONE_PREFIX = "+212600971"
CLIENT_PHONE = TEST_PHONE_PREFIX + "001"
DRIVER_PHONE = TEST_PHONE_PREFIX + "002"
DRIVER_ZERO_PHONE = TEST_PHONE_PREFIX + "003"

# TEST-only staff password (GAP-2 fix, 2026-12-02): the three seeded staff
# users (test-owner / test-waiter / test-staff-out @rostoy.test) are
# throwaway accounts in the TEST tenant only — they share one documented
# password so the test pass (and any operator) can log in as any of them.
# NEVER a real credential. Set unconditionally on every seed run (not just
# first creation) so a create-only re-run restores login. Customers have no
# password path (phone OTP / Google only) — no SMS is ever sent, so no
# customer password exists to set here.
TEST_STAFF_PASSWORD = "test-rostoy-2026"

# Seeded-reservation source (GAP-6 fix, 2026-12-02): the owner reservations
# list (`_owner_reservations_queryset`, sales/views.py) only shows Leads
# whose source is in sales/sla.py's RESERVATION_SOURCES
# ("table_reservation", "reservation", "reserve_table"). The Lead model's
# source field defaults to "" (blank), so a seeded reservation without an
# explicit source is invisible to every owner surface even though the row
# exists (live: GET /api/owner/reservations/ returned 200 with 0 rows while
# table-1 detail surfaced reservation id 19). Set unconditionally on every
# seed run (not just first creation), same pattern as the GAP-2 password —
# so an operator-cleared source is restored by a plain re-run.
RESERVATION_SOURCE = "reservation"

# ── Money plan (MAD) ──────────────────────────────────────────────────────
# Client wallet, in application order (the ledger is replayed in this
# order on every run, so balance_after is deterministic and idempotent):
#   +500 top-up; -75 TEST-011; -85 TEST-013; -40 TEST-015; -60 TEST-018
#   +60 refund TEST-018; +80 refund-as-wallet-credit TEST-019 (D2: no cash
#   refunds); -120 TEST-020; +30 partial refund TEST-020; -75 TEST-023;
#   +75 refund TEST-023; -55 TEST-024; -55 TEST-026; +55 refund TEST-026
# Final client balance: 235.00. Driver: +300 top-up, +8 earning TEST-014
# = 308.00. Zero-balance driver: 0.00. Owner float: FUND 2000 - 500
# distribution to the client = 1500.00.
# NOTE: TEST-020 is wallet-paid (not cash) on purpose — a cash order
# partially refunded in wallet credit has no wallet leg for the M2 split
# to net against (see test_r10_money_reads.py: the ledger path nets the
# refund off the order's own wallet leg only).
CLIENT_MOVEMENTS = [
    ("topup", "500.00", "TEST-CLIENT-TOPUP", "test-seed-topup-client"),
    ("payment", "75.00", "TEST-011", "test-seed-pay-011"),
    ("payment", "85.00", "TEST-013", "test-seed-pay-013"),
    ("payment", "40.00", "TEST-015", "test-seed-pay-015"),
    ("payment", "60.00", "TEST-018", "test-seed-pay-018"),
    ("refund", "60.00", "TEST-018", "test-seed-refund-018"),
    ("refund", "80.00", "TEST-019", "test-seed-refund-019"),
    ("payment", "120.00", "TEST-020", "test-seed-pay-020"),
    # Partial refund of TEST-020 is a VOID refund (the order carries a
    # voided harira line): the key MUST carry the `voiditem:` prefix, or
    # the R9-04/M2 split netting never sees it (menu/revenue.py only nets
    # REFUND rows keyed voiditem:/compitem:).
    ("refund", "30.00", "TEST-020", "voiditem:TEST-020:test-seed"),
    ("payment", "75.00", "TEST-023", "test-seed-pay-023"),
    ("refund", "75.00", "TEST-023", "test-seed-refund-023"),
    ("payment", "55.00", "TEST-024", "test-seed-pay-024"),
    ("payment", "55.00", "TEST-026", "test-seed-pay-026"),
    ("refund", "55.00", "TEST-026", "test-seed-refund-026"),
]
EXPECTED_CLIENT_BALANCE = Decimal("235.00")
EXPECTED_DRIVER_BALANCE = Decimal("308.00")
EXPECTED_FLOAT_BALANCE = Decimal("1500.00")

# WalletTransaction.Type direction: True = money IN to the customer wallet.
_WALLET_IN = {"topup", "refund", "bonus", "loyalty", "transfer_in", "earning"}
_WALLET_OUT = {"payment", "transfer_out", "cashout", "adjustment"}


def _ledger_balance(customer, tenant_id):
    """Signed sum of the ACTUAL wallet ledger for one customer (+ tenant).

    R11-M6 / R11-D6: the stored wallet_balance is derived from the DB ledger,
    never from the seeder's own movement list — a hand-added row (e.g. a D4
    cancel refund minted outside the seed) must survive a plain re-seed
    instead of being silently dropped from the stored balance. Direction
    follows _WALLET_IN (in = +, everything else = −), the same convention
    the balance readers use.
    """
    from accounts.models import WalletTransaction

    total = Decimal("0.00")
    for tx_type, amount in WalletTransaction.objects.filter(
        customer=customer, tenant_id=tenant_id
    ).values_list("type", "amount"):
        total += amount if tx_type in _WALLET_IN else -amount
    return total

# ── Menu (MAD, French) ────────────────────────────────────────────────────
SUPER_CATEGORIES = [
    # slug, name, published, temporarily_disabled
    ("test-plats", "Plats Marocains", True, False),
    ("test-boissons", "Boissons", True, False),
    # Paused super-category (R10-03): its dishes are auto-unpublished.
    ("test-pause", "Pause — Test", True, True),
]
CATEGORIES = [
    # slug, super_slug, name, published, disabled
    ("test-tagines", "test-plats", "Tagines", True, False),
    ("test-couscous", "test-plats", "Couscous", True, False),
    ("test-pastilla", "test-plats", "Pastilla", True, False),
    ("test-boissons-cat", "test-boissons", "Boissons", True, False),
    ("test-pause-cat", "test-pause", "Plats en pause", False, True),
]
DISHES = [
    # slug, category_slug, name, price, published, available, stock_qty, image
    ("test-tagine-poulet", "test-tagines", "Tajine poulet citron", "65.00", True, True, None, ""),
    ("test-tagine-agneau", "test-tagines", "Tajine agneau pruneaux", "85.00", True, True, None, ""),
    ("test-tagine-kefta", "test-tagines", "Tajine kefta", "58.00", True, False, 0, ""),
    ("test-couscous-legumes", "test-couscous", "Couscous légumes", "55.00", True, True, None, ""),
    ("test-couscous-poulet", "test-couscous", "Couscous poulet", "60.00", True, True, None, ""),
    ("test-pastilla-poulet", "test-pastilla", "Pastilla poulet", "45.00", True, True, None, ""),
    ("test-pastilla-mer", "test-pastilla", "Pastilla fruits de mer", "70.00", True, True, None, ""),
    ("test-harira", "test-tagines", "Harira", "18.00", True, True, None, ""),
    ("test-the-menthe", "test-boissons-cat", "Thé à la menthe", "12.00", True, True, None, ""),
    ("test-jus-avocat", "test-boissons-cat", "Jus d'avocat", "20.00", True, True, None, ""),
    ("test-msemen", "test-tagines", "Msemen", "10.00", True, True, None, ""),
    # Draft dish: never published.
    ("test-chebakia", "test-tagines", "Chebakia", "15.00", False, True, None, ""),
    # Paused super-category dish: unpublished by the R10-03 backstop shape.
    ("test-tagine-pause", "test-pause-cat", "Tajine spécial pause", "75.00", False, True, None, ""),
    # Dish with a missing image: blank image_url renders the placeholder.
    ("test-tagine-sans-image", "test-tagines", "Tajine sans image", "50.00", True, True, None, ""),
]

# ── Order matrix: 20 plan rows + 6 lifecycle extras ───────────────────────
# (number, status, fulfillment, payment_status, total, wallet_paid,
#  delivery_fee, items, payments)
# items: (dish_slug, qty, seat, is_comped, is_voided)
# payments: (method, amount) — method wallet|cash
ORDER_MATRIX = [
    ("TEST-001", "scheduled", "table", "unpaid", "65.00", "0.00", "0.00",
     [("test-tagine-poulet", 1, 0, False, False)], []),
    ("TEST-002", "pending", "table", "unpaid", "72.00", "0.00", "0.00",
     [("test-couscous-poulet", 1, 0, False, False), ("test-the-menthe", 1, 0, False, False)], []),
    ("TEST-003", "pending", "pickup", "unpaid", "63.00", "0.00", "0.00",
     [("test-pastilla-poulet", 1, 0, False, False), ("test-harira", 1, 0, False, False)], []),
    ("TEST-004", "pending", "delivery", "unpaid", "95.00", "0.00", "10.00",
     [("test-tagine-agneau", 1, 0, False, False)], []),
    ("TEST-005", "confirmed", "table", "unpaid", "75.00", "0.00", "0.00",
     [("test-couscous-legumes", 1, 0, False, False), ("test-jus-avocat", 1, 0, False, False)], []),
    ("TEST-006", "confirmed", "pickup", "unpaid", "75.00", "0.00", "0.00",
     [("test-tagine-poulet", 1, 0, False, False), ("test-msemen", 1, 0, False, False)], []),
    ("TEST-007", "preparing", "table", "unpaid", "70.00", "0.00", "0.00",
     [("test-pastilla-mer", 1, 0, False, False), ("test-harira", 1, 0, False, True)], []),
    ("TEST-008", "preparing", "delivery", "unpaid", "82.00", "0.00", "10.00",
     [("test-couscous-poulet", 1, 0, False, False), ("test-the-menthe", 1, 0, False, False)], []),
    ("TEST-009", "ready", "pickup", "unpaid", "65.00", "0.00", "0.00",
     [("test-tagine-poulet", 1, 0, False, False)], []),
    ("TEST-010", "ready", "table", "unpaid", "140.00", "0.00", "0.00",
     [("test-tagine-agneau", 1, 1, False, False), ("test-couscous-legumes", 1, 2, False, False)], []),
    ("TEST-011", "out_for_delivery", "delivery", "paid", "75.00", "75.00", "10.00",
     [("test-tagine-poulet", 1, 0, False, False)], [("wallet", "75.00")]),
    ("TEST-012", "completed", "table", "paid", "97.00", "0.00", "0.00",
     [("test-tagine-agneau", 1, 0, False, False), ("test-the-menthe", 1, 0, False, False)],
     [("cash", "97.00")]),
    ("TEST-013", "completed", "pickup", "paid", "85.00", "85.00", "0.00",
     [("test-pastilla-poulet", 1, 0, False, False), ("test-harira", 1, 0, False, False),
      ("test-msemen", 1, 0, False, False), ("test-the-menthe", 1, 0, False, False)],
     [("wallet", "85.00")]),
    ("TEST-014", "completed", "delivery", "paid", "90.00", "0.00", "10.00",
     [("test-couscous-poulet", 1, 0, False, False), ("test-jus-avocat", 1, 0, False, False)],
     [("cash", "90.00")]),
    ("TEST-015", "completed", "table", "paid", "120.00", "40.00", "0.00",
     [("test-tagine-poulet", 1, 0, False, False), ("test-couscous-legumes", 1, 0, False, False)],
     [("wallet", "40.00"), ("cash", "80.00")]),
    ("TEST-016", "completed", "table", "paid", "85.00", "0.00", "0.00",
     [("test-tagine-agneau", 1, 1, False, False), ("test-pastilla-poulet", 1, 2, True, False)],
     [("cash", "85.00")]),
    ("TEST-017", "cancelled", "table", "unpaid", "65.00", "0.00", "0.00",
     [("test-tagine-poulet", 1, 0, False, False)], []),
    ("TEST-018", "cancelled", "pickup", "paid", "60.00", "0.00", "0.00",
     [("test-couscous-poulet", 1, 0, False, False)], [("wallet", "60.00")]),
    ("TEST-019", "cancelled", "delivery", "paid", "80.00", "0.00", "10.00",
     [("test-pastilla-mer", 1, 0, False, False)], [("cash", "80.00")]),
    ("TEST-020", "completed", "table", "paid", "120.00", "90.00", "0.00",
     [("test-tagine-poulet", 1, 0, False, False), ("test-couscous-legumes", 1, 0, False, False),
      ("test-harira", 1, 0, False, True)],
     [("wallet", "120.00")]),
    # Extras: paused-super-category dish, loyalty/promotion, delivery dead-ends.
    ("TEST-021", "pending", "table", "unpaid", "75.00", "0.00", "0.00",
     [("test-tagine-pause", 1, 0, False, False)], []),
    ("TEST-022", "completed", "table", "paid", "50.00", "0.00", "0.00",
     [("test-couscous-poulet", 1, 0, False, False)], [("cash", "50.00")]),
    ("TEST-023", "cancelled", "delivery", "paid", "75.00", "0.00", "10.00",
     [("test-tagine-poulet", 1, 0, False, False)], [("wallet", "75.00")]),
    ("TEST-024", "out_for_delivery", "delivery", "paid", "55.00", "55.00", "10.00",
     [("test-pastilla-poulet", 1, 0, False, False)], [("wallet", "55.00")]),
    ("TEST-025", "completed", "delivery", "paid", "65.00", "0.00", "10.00",
     [("test-couscous-legumes", 1, 0, False, False)], [("cash", "65.00")]),
    ("TEST-026", "cancelled", "delivery", "paid", "55.00", "0.00", "10.00",
     [("test-pastilla-poulet", 1, 0, False, False)], [("wallet", "55.00")]),
]


def _wipe_test_tenant():
    """Delete every TEST-tenant row (public + tenant schema) — used by
    --reset and by purge_test_data. Never touches any other tenant.

    Cross-schema collector trap: deleting a public-schema Customer (or
    User) on the public schema makes Django's collector query every
    model with an FK to it — including tenant-only tables such as
    menu_loyaltytransaction, which do not exist in the public schema
    (ProgrammingError). The customer/user deletes therefore run INSIDE
    schema_context("test") while the schema exists, where the tenant
    tables resolve. When the schema is already gone, fall back to raw
    SQL deletes in dependency order (no collector involved).
    """
    from accounts.models import (
        Customer,
        CustomerOrderRef,
        DeliveryJob,
        TenantFloatTransaction,
        User,
    )
    from sales.models import Lead

    tenant = Tenant.objects.filter(slug=TEST_SLUG).first()
    tenant_id = tenant.id if tenant else None
    if tenant_id is not None:
        TenantFloatTransaction.objects.filter(tenant_id=tenant_id).delete()
        DeliveryJob.objects.filter(tenant_id=tenant_id).delete()
        Lead.objects.filter(tenant_id=tenant_id).delete()
        CustomerOrderRef.objects.filter(tenant_id=tenant_id).delete()
    with connection.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM information_schema.schemata WHERE schema_name = %s",
            [TEST_SCHEMA],
        )
        schema_exists = cur.fetchone() is not None
    if schema_exists:
        with schema_context(TEST_SCHEMA):
            Customer.objects.filter(phone__startswith=TEST_PHONE_PREFIX).delete()
            User.objects.filter(username__endswith="@rostoy.test").delete()
    else:
        with connection.cursor() as cur:
            cur.execute(
                "DELETE FROM accounts_wallettransaction WHERE customer_id IN "
                "(SELECT id FROM accounts_customer WHERE phone LIKE %s)",
                [TEST_PHONE_PREFIX + "%"],
            )
            cur.execute(
                "DELETE FROM accounts_driverpayout WHERE driver_id IN "
                "(SELECT id FROM accounts_customer WHERE phone LIKE %s)",
                [TEST_PHONE_PREFIX + "%"],
            )
            cur.execute(
                "DELETE FROM accounts_drivercashoutrequest WHERE driver_id IN "
                "(SELECT id FROM accounts_customer WHERE phone LIKE %s)",
                [TEST_PHONE_PREFIX + "%"],
            )
            cur.execute(
                "DELETE FROM accounts_customertopupattempt WHERE customer_id IN "
                "(SELECT id FROM accounts_customer WHERE phone LIKE %s)",
                [TEST_PHONE_PREFIX + "%"],
            )
            cur.execute(
                "DELETE FROM accounts_customer WHERE phone LIKE %s",
                [TEST_PHONE_PREFIX + "%"],
            )
            cur.execute(
                "DELETE FROM accounts_user WHERE username LIKE %s",
                ["%@rostoy.test"],
            )
    with connection.cursor() as cur:
        cur.execute(f'DROP SCHEMA IF EXISTS "{TEST_SCHEMA}" CASCADE')
    Domain.objects.filter(domain=TEST_DOMAIN).delete()
    if tenant is not None:
        tenant.delete()


class Command(BaseCommand):
    help = (
        "Seed the dedicated TEST tenant (slug 'test', Pro plan) with full "
        "clearly-marked test data. Create-only by default; --reset wipes "
        "only the test tenant and rebuilds. Never touches demo or real tenants."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Wipe ONLY the test tenant first, then rebuild from zero.",
        )

    # ── entry point ──────────────────────────────────────────────────────
    def handle(self, *args, **options):
        if options["reset"]:
            _wipe_test_tenant()
            self.stdout.write("TEST tenant wiped (--reset).")
        tenant = self._ensure_tenant()
        self._ensure_notifications_off(tenant)
        ids = self._ensure_public_identities(tenant)
        self._seed_tenant_schema(tenant, ids)
        self._seed_public_rows(tenant, ids)
        self._publish_test_menu(tenant)
        self.stdout.write(
            self.style.SUCCESS(
                f"TEST seed complete: tenant '{TEST_SLUG}' (Pro), "
                f"{len(ORDER_MATRIX)} orders, 3 wallets, 8 delivery jobs."
            )
        )

    # ── tenant + plan ────────────────────────────────────────────────────
    def _ensure_tenant(self):
        # Pro plan, create-only (same defaults as seed_plans.py).
        pro, _ = Plan.objects.get_or_create(
            code="pro",
            defaults={
                "name": "Pro",
                "description": "Checkout, analytics, and advanced controls",
                "can_checkout": True,
                "can_whatsapp_order": True,
                "max_languages": 4,
                "is_active": False,
            },
        )
        tenant = Tenant.objects.filter(slug=TEST_SLUG).first()
        if tenant is None:
            # Build the row first, then the schema outside any transaction:
            # tenant migrations include AddIndexConcurrently, which Postgres
            # forbids inside a transaction (mirrors seed_plans.py --with-demo).
            tenant = Tenant(
                schema_name=TEST_SCHEMA,
                slug=TEST_SLUG,
                name=TEST_TENANT_NAME,
                plan=pro,
            )
            tenant.auto_create_schema = False
            tenant.save()
            tenant.create_schema(check_if_exists=True, verbosity=0)
            self.stdout.write(f"Created TEST tenant '{TEST_SLUG}' (Pro).")
        else:
            if tenant.plan_id != pro.id:
                tenant.plan = pro
                tenant.save(update_fields=["plan"])
                self.stdout.write("TEST tenant plan set to Pro.")
            with connection.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM information_schema.schemata WHERE schema_name = %s",
                    [TEST_SCHEMA],
                )
                if cur.fetchone() is None:
                    tenant.create_schema(check_if_exists=True, verbosity=0)
                    self.stdout.write("TEST tenant schema (re)created.")
        Domain.objects.get_or_create(
            domain=TEST_DOMAIN,
            defaults={"tenant": tenant, "is_primary": True},
        )
        Profile.objects.get_or_create(
            tenant=tenant,
            defaults={
                "timezone": "Africa/Casablanca",
                "language": "fr",
                "city": "Tanger",
                "delivery_enabled": True,
                "delivery_fee": Decimal("10.00"),
                "platform_delivery_enabled": True,
                "sms_notifications_enabled": False,
                "reservation_reminders_enabled": False,
            },
        )
        return tenant

    def _ensure_notifications_off(self, tenant):
        """Guard: no notifier may ever fire for the TEST tenant.

        The seeder only writes rows through the ORM (it never calls a view,
        task, or notifier), but the guard also forces the tenant's own
        notification switches off so a later sweep/cron can never pick up
        seeded rows. Raises instead of seeding if it cannot be enforced.
        """
        profile = Profile.objects.filter(tenant=tenant).first()
        if profile is None:
            raise CommandError("TEST tenant has no Profile; refusing to seed.")
        changed = []
        if profile.sms_notifications_enabled:
            profile.sms_notifications_enabled = False
            changed.append("sms_notifications_enabled")
        if profile.reservation_reminders_enabled:
            profile.reservation_reminders_enabled = False
            changed.append("reservation_reminders_enabled")
        if changed:
            profile.save(update_fields=changed)
            self.stdout.write(
                f"Notification guard: forced OFF on TEST profile ({', '.join(changed)})."
            )

    # ── publish the TEST menu (GAP-3) ───────────────────────────────────────────
    def _publish_test_menu(self, tenant):
        """Publish the TEST tenant menu — FINAL seed step (GAP-3 fix).

        Dishes are seeded ``is_published=True`` but ``Profile.is_menu_published``
        was never flipped, so every public storefront path 403/404'd on
        ``menu_unpublished`` (branches, table-context, place-order,
        marketplace menu). Runs last, after categories/dishes exist, so the
        fresh-publish gate is satisfied — the same gate the owner publish
        flow enforces (``tenancy.serializers.ProfileSerializer.validate``):
        at least 1 customer-visible category AND at least 1 customer-visible
        dish, counted with ``menu.visibility``'s own filters. Idempotent: a
        plain re-run re-publishes (if an operator unpublished the menu, the
        next seed run publishes it again — that is the TEST tenant's
        purpose). Does NOT touch the R10-03 auto-unpublish hook (it only
        fires on delete/visibility updates of an already-published menu).
        """
        from menu.models import Category, Dish
        from menu.visibility import (
            CUSTOMER_VISIBLE_CATEGORY_FILTER,
            CUSTOMER_VISIBLE_DISH_FILTER,
        )

        with schema_context(TEST_SCHEMA):
            category_count = Category.objects.filter(
                **CUSTOMER_VISIBLE_CATEGORY_FILTER
            ).count()
            dish_count = Dish.objects.filter(
                **CUSTOMER_VISIBLE_DISH_FILTER
            ).count()
        if category_count < 1 or dish_count < 1:
            raise CommandError(
                "TEST menu publish gate not satisfied: "
                f"{category_count} customer-visible categories, "
                f"{dish_count} customer-visible dishes."
            )
        profile = Profile.objects.filter(tenant=tenant).first()
        if profile is None:
            raise CommandError("TEST tenant has no Profile; refusing to publish.")
        profile.is_menu_published = True
        profile.published_at = timezone.now()
        profile.save(update_fields=["is_menu_published", "published_at"])
        # Mirror the R10-03 hook / ProfileView: bust the /api/meta/ cache so
        # the flip is visible immediately instead of waiting out its TTL.
        try:
            from tenancy.api import _bust_tenant_meta_cache

            _bust_tenant_meta_cache(TEST_SLUG)
        except Exception:
            pass
        self.stdout.write(
            "TEST menu published "
            f"({category_count} visible categories, {dish_count} visible dishes)."
        )

    # ── public-schema identities ─────────────────────────────────────────
    def _ensure_public_identities(self, tenant):
        from accounts.models import Customer, User

        def _user(username, name, role):
            user, _ = User.objects.get_or_create(
                username=username,
                defaults={
                    "email": username,
                    "first_name": name,
                    "role": role,
                    "tenant": tenant,
                },
            )
            # GAP-2: set the documented TEST-only password on EVERY run, so a
            # create-only re-run restores login instead of leaving the
            # get_or_create default (unusable password) in place.
            user.set_password(TEST_STAFF_PASSWORD)
            if user.tenant_id != tenant.id:
                user.tenant = tenant
            user.save()
            return user

        owner = _user("test-owner@rostoy.test", "Test Owner", User.Roles.TENANT_OWNER)
        waiter = _user("test-waiter@rostoy.test", "Test Waiter", User.Roles.TENANT_STAFF)
        staff_out = _user(
            "test-staff-out@rostoy.test", "Test Staff Out", User.Roles.TENANT_STAFF
        )

        def _customer(phone, name, email, **extra):
            cust, _ = Customer.objects.get_or_create(
                phone=phone,
                defaults={
                    "name": name,
                    "email": email,
                    "notify_order_updates": False,
                    "notify_review_prompts": False,
                    "notify_promotions": False,
                    **extra,
                },
            )
            return cust

        client = _customer(CLIENT_PHONE, "test-client", "test-client@rostoy.test")
        driver = _customer(
            DRIVER_PHONE, "test-driver", "test-driver@rostoy.test",
            is_driver=True, driver_approved=True, is_driver_online=True,
            driver_vehicle="Motorbike — TEST-01",
        )
        driver_zero = _customer(
            DRIVER_ZERO_PHONE, "test-driver-zero", "test-driver-zero@rostoy.test",
            is_driver=True, driver_approved=True, is_driver_online=True,
            driver_vehicle="Motorbike — TEST-00",
        )
        return {
            "owner": owner, "waiter": waiter, "staff_out": staff_out,
            "client": client, "driver": driver, "driver_zero": driver_zero,
        }

    # ── tenant-schema rows ───────────────────────────────────────────────
    def _seed_tenant_schema(self, tenant, ids):
        from menu.models import (
            Branch,
            Category,
            CustomerNote,
            Dish,
            DishOption,
            DrawerSession,
            DrawerTransaction,
            LoyaltyConfig,
            OptionGroup,
            Order,
            OrderItem,
            OrderPayment,
            Promotion,
            Rating,
            SectionServer,
            Shift,
            SuperCategory,
            TableLink,
            TableSection,
            WaiterCall,
        )

        now = timezone.now()
        client = ids["client"]
        with schema_context(TEST_SCHEMA):
            branch, _ = Branch.objects.get_or_create(
                slug="test-centre",
                defaults={"name": "Restaurant Test — Centre", "is_default": True, "is_active": True},
            )
            section, _ = TableSection.objects.get_or_create(
                name="Salle Test",
                defaults={"branch": branch, "position": 1, "is_active": True},
            )
            SectionServer.objects.get_or_create(
                section=section, user_id=ids["waiter"].id
            )

            super_by_slug = {}
            for slug, name, published, disabled in SUPER_CATEGORIES:
                sc, _ = SuperCategory.objects.get_or_create(
                    slug=slug,
                    defaults={
                        "name": name, "is_published": published,
                        "is_temporarily_disabled": disabled,
                    },
                )
                super_by_slug[slug] = sc
            cat_by_slug = {}
            for slug, super_slug, name, published, disabled in CATEGORIES:
                cat, _ = Category.objects.get_or_create(
                    slug=slug,
                    defaults={
                        "super_category": super_by_slug[super_slug],
                        "name": name, "is_published": published,
                        "is_temporarily_disabled": disabled,
                    },
                )
                cat_by_slug[slug] = cat
            dish_by_slug = {}
            for slug, cat_slug, name, price, published, avail, stock, image in DISHES:
                dish, _ = Dish.objects.get_or_create(
                    slug=slug,
                    defaults={
                        "category": cat_by_slug[cat_slug],
                        "name": name, "price": Decimal(price), "currency": "MAD",
                        "is_published": published, "is_available": avail,
                        "stock_qty": stock, "image_url": image,
                    },
                )
                dish_by_slug[slug] = dish
            # Options: required group on couscous poulet + loose options.
            group, _ = OptionGroup.objects.get_or_create(
                dish=dish_by_slug["test-couscous-poulet"], name="Accompagnement",
                defaults={"min_select": 1, "max_select": 1},
            )
            for name, delta, required in [
                ("Semoule supplémentaire", "10.00", True),
                ("Légumes grillés", "8.00", False),
            ]:
                DishOption.objects.get_or_create(
                    dish=dish_by_slug["test-couscous-poulet"], name=name,
                    defaults={
                        "group": group, "price_delta": Decimal(delta),
                        "is_required": required, "max_select": 1,
                    },
                )
            DishOption.objects.get_or_create(
                dish=dish_by_slug["test-tagine-poulet"], name="Olives supplémentaires",
                defaults={"price_delta": Decimal("5.00"), "is_required": False, "max_select": 1},
            )
            DishOption.objects.get_or_create(
                dish=dish_by_slug["test-tagine-poulet"], name="Pain supplémentaire",
                defaults={"price_delta": Decimal("3.00"), "is_required": False, "max_select": 1},
            )

            # Tables: free / occupied / reserved.
            tables = {}
            for slug, label, status in [
                ("test-table-1", "Table 1", TableLink.Status.OPEN),
                ("test-table-2", "Table 2", TableLink.Status.OCCUPIED),
                ("test-table-3", "Table 3", TableLink.Status.RESERVED),
            ]:
                link, _ = TableLink.objects.get_or_create(
                    slug=slug,
                    defaults={"label": label, "status": status, "capacity": 4, "section": section},
                )
                tables[slug] = link

            # Orders (the matrix) + items + payments.
            orders = {}
            for row in ORDER_MATRIX:
                (num, status, fulfill, pay_status, total, wallet_paid,
                 fee, items, payments) = row
                defaults = {
                    "status": status, "fulfillment_type": fulfill,
                    "payment_status": pay_status, "total": Decimal(total),
                    "wallet_amount_paid": Decimal(wallet_paid),
                    "delivery_fee": Decimal(fee), "currency": "MAD",
                    "customer": client, "customer_name": "test-client",
                    "customer_phone": CLIENT_PHONE, "source": Order.Source.DIRECT,
                    "table_label": "Table 2" if fulfill == "table" else "",
                    "table_slug": "test-table-2" if fulfill == "table" else "",
                    "branch": branch,
                }
                if num == "TEST-002":
                    # Demo-twin shape: anonymous walk-in, no platform customer.
                    defaults["customer"] = None
                    defaults["customer_name"] = "test-anonyme"
                    defaults["customer_phone"] = TEST_PHONE_PREFIX + "099"
                if num == "TEST-001":
                    defaults["scheduled_for"] = (
                        timezone.now() + timedelta(days=1)
                    ).astimezone(TEST_TZ).replace(
                        hour=12, minute=30, second=0, microsecond=0
                    )
                if num in ("TEST-003", "TEST-006"):
                    defaults["estimated_ready_minutes"] = 15
                    defaults["estimated_ready_at"] = now + timedelta(minutes=15)
                if num in ("TEST-004", "TEST-008", "TEST-023", "TEST-024",
                           "TEST-025", "TEST-026"):
                    defaults["delivery_address"] = "Test Adresse 1, Tanger"
                    defaults["delivery_lat"] = 35.7595
                    defaults["delivery_lng"] = -5.8339
                    defaults["delivery_code"] = "TST" + num[-3:]
                if num == "TEST-017":
                    defaults["cancel_reason"] = Order.CancelReason.CUSTOMER_REQUEST
                if num in ("TEST-018", "TEST-019", "TEST-023", "TEST-026"):
                    defaults["cancel_reason"] = Order.CancelReason.CUSTOMER_REQUEST
                if num == "TEST-022":
                    defaults["promotion_discount"] = Decimal("10.00")
                    defaults["applied_promotion_name"] = "TEST SEED — 10 MAD offerts"
                    defaults["points_earned"] = 40
                    defaults["first_order_bonus_points_granted"] = 50
                if pay_status == "paid":
                    defaults["paid_at"] = now
                order, created = Order.objects.get_or_create(
                    order_number=num, defaults=defaults
                )
                if created:
                    Order.objects.filter(pk=order.pk).update(status_updated_at=now)
                orders[num] = order
                for dish_slug, qty, seat, comped, voided in items:
                    dish = dish_by_slug[dish_slug]
                    item, _ = OrderItem.objects.get_or_create(
                        order=order, dish_slug=dish_slug, seat=seat,
                        defaults={
                            "dish_name": dish.name,
                            "unit_price": dish.price, "qty": qty,
                            "subtotal": dish.price * qty,
                            "is_comped": comped, "is_voided": voided,
                            "comp_reason": f"{TEST_MARK} — geste commercial" if comped else "",
                            "void_reason": f"{TEST_MARK} — client a changé d'avis" if voided else "",
                        },
                    )
                    if comped and not item.comped_at:
                        OrderItem.objects.filter(pk=item.pk).update(comped_at=now)
                    if voided and not item.voided_at:
                        OrderItem.objects.filter(pk=item.pk).update(voided_at=now)
                for method, amount in payments:
                    OrderPayment.objects.get_or_create(
                        idempotency_key=f"test-seed-payrow-{num}-{method}",
                        defaults={
                            "order": order, "method": method,
                            "amount": Decimal(amount),
                            "recorded_by_name": "Test Owner",
                            "note": f"{TEST_MARK} — {num}",
                        },
                    )

            # Staff: shifts (waiter + owner clocked in, one clocked out).
            # Fixed seed-day clock-in: re-runs on later days stay idempotent.
            day_open = SEED_DAY_OPEN
            Shift.objects.get_or_create(
                user_id=ids["waiter"].id, clock_in=day_open,
                defaults={"user_name": "Test Waiter", "note": f"{TEST_MARK} — service"},
            )
            Shift.objects.get_or_create(
                user_id=ids["owner"].id, clock_in=day_open,
                defaults={"user_name": "Test Owner", "note": f"{TEST_MARK} — service"},
            )
            Shift.objects.get_or_create(
                user_id=ids["staff_out"].id, clock_in=day_open,
                defaults={
                    "user_name": "Test Staff Out", "clock_out": day_open + timedelta(hours=8),
                    "note": f"{TEST_MARK} — fin de service",
                },
            )

            # Waiter calls: one pending, one acknowledged (= served; the model
            # has no SERVED status — acknowledged_at/by is the served state).
            WaiterCall.objects.get_or_create(
                table_slug="test-table-2", note=f"{TEST_MARK} — addition",
                defaults={
                    "table_label": "Table 2", "status": WaiterCall.Status.PENDING,
                },
            )
            WaiterCall.objects.get_or_create(
                table_slug="test-table-1", note=f"{TEST_MARK} — demande d'addition",
                defaults={
                    "table_label": "Table 1",
                    "status": WaiterCall.Status.ACKNOWLEDGED,
                    "acknowledged_at": now, "acknowledged_by": ids["waiter"],
                },
            )

            # Ratings: 5-star + reply, 1-star + reply, unreplied.
            for num, score, comment, reply in [
                ("TEST-012", 5, "Excellent tajine, merci !", "Merci beaucoup, à bientôt !"),
                ("TEST-013", 1, "Trop d'attente.", "Désolé pour l'attente, on s'améliore."),
                ("TEST-014", 4, "Bon couscous.", ""),
            ]:
                rating, _ = Rating.objects.get_or_create(
                    order=orders[num],
                    defaults={
                        "customer": client, "score": score, "comment": comment,
                        "owner_reply": reply,
                        "owner_reply_at": now if reply else None,
                    },
                )

            # Customer note (private, per-tenant).
            CustomerNote.objects.get_or_create(
                customer_id=client.id,
                defaults={"notes": f"{TEST_MARK} — client fidèle, préfère le tajine poulet."},
            )

            # Loyalty: exactly one config row per tenant — never mint a second.
            if not LoyaltyConfig.objects.exists():
                LoyaltyConfig.objects.create(
                    enabled=True, points_per_unit=10,
                    redeem_threshold=100, points_value=Decimal("0.0100"),
                    first_order_bonus_points=50, birthday_bonus_points=100,
                )
            Promotion.objects.get_or_create(
                name="TEST SEED — 10 MAD offerts",
                defaults={
                    "description": f"{TEST_MARK} — remise fixe de 10 MAD.",
                    "promo_type": Promotion.Type.FIXED,
                    "discount_value": Decimal("10.00"), "is_active": True,
                },
            )

            # Cash drawer: one OPEN session + one CLOSED with a discrepancy.
            open_session, _ = DrawerSession.objects.get_or_create(
                opened_by_user_id=ids["owner"].id, opened_at=day_open,
                status=DrawerSession.Status.OPEN,
                defaults={
                    "opened_by_name": "Test Owner",
                    "opening_float": Decimal("500.00"),
                    "note": f"{TEST_MARK} — caisse du jour",
                },
            )
            DrawerTransaction.objects.get_or_create(
                session=open_session, kind=DrawerTransaction.Kind.PAY_IN,
                amount=Decimal("100.00"),
                defaults={
                    "reason": f"{TEST_MARK} — appoint caisse",
                    "recorded_by_name": "Test Owner", "at": now,
                },
            )
            DrawerTransaction.objects.get_or_create(
                session=open_session, kind=DrawerTransaction.Kind.PAY_OUT,
                amount=Decimal("25.00"),
                defaults={
                    "reason": f"{TEST_MARK} — achat citron",
                    "recorded_by_name": "Test Owner", "at": now,
                },
            )
            closed_open = SEED_DAY_BEFORE_OPEN
            DrawerSession.objects.get_or_create(
                opened_by_user_id=ids["owner"].id, opened_at=closed_open,
                status=DrawerSession.Status.CLOSED,
                defaults={
                    "opened_by_name": "Test Owner",
                    "opening_float": Decimal("500.00"),
                    "closed_at": closed_open + timedelta(hours=8),
                    "closed_by_user_id": ids["owner"].id,
                    "closed_by_name": "Test Owner",
                    # Expected 500.00 (no cash sales recorded on that day in
                    # the seed) vs counted 487.50 → short 12.50.
                    "counted_total": Decimal("487.50"),
                    "expected_total": Decimal("500.00"),
                    "over_short": Decimal("-12.50"),
                    "note": f"{TEST_MARK} — clôture avec écart",
                },
            )
        self._orders = orders

    # ── public-schema rows (wallets, jobs, reservations) ──────────────────
    def _seed_public_rows(self, tenant, ids):
        from accounts.models import (
            Customer,
            CustomerTopUpAttempt,
            DeliveryJob,
            DriverCashoutRequest,
            DriverPayout,
            TenantFloatTransaction,
            WalletTransaction,
        )
        from sales.models import Lead, ReservationTimelineEvent

        now = timezone.now()
        client = ids["client"]
        driver = ids["driver"]
        driver_zero = ids["driver_zero"]

        # Owner float: FUND 2000 − DISTRIBUTION 500 (client top-up) = 1500.
        TenantFloatTransaction.objects.get_or_create(
            idempotency_key="test-seed-float-fund",
            defaults={
                "tenant_id": tenant.id, "type": TenantFloatTransaction.Type.FUND,
                "amount": Decimal("2000.00"), "balance_after": Decimal("2000.00"),
                "note": f"{TEST_MARK} — dotation initiale",
            },
        )
        TenantFloatTransaction.objects.get_or_create(
            idempotency_key="test-seed-float-dist-client",
            defaults={
                "tenant_id": tenant.id,
                "type": TenantFloatTransaction.Type.DISTRIBUTION,
                "amount": Decimal("500.00"), "balance_after": Decimal("1500.00"),
                "customer": client, "note": f"{TEST_MARK} — top-up client",
            },
        )
        Tenant.objects.filter(pk=tenant.pk).update(
            float_balance=EXPECTED_FLOAT_BALANCE
        )

        # Client wallet ledger — replayed in fixed order; get_or_create on
        # the idempotency key means a re-run can never double-count and an
        # interrupted run self-heals. R11-M6: the STORED balance is
        # recomputed from the DB ledger after the loop (not from this list
        # — the old comment claimed "recomputed from the ledger" but the
        # code summed the seeder's own movements, so a hand-added row was
        # silently dropped from the stored balance on re-seed). `running`
        # starts at the ledger total before the loop, so a newly minted
        # row's balance_after stays consistent with the ledger-derived
        # total; rows that already exist keep their stored balance_after.
        running = _ledger_balance(client, tenant.id)
        for tx_type, amount, reference, key in CLIENT_MOVEMENTS:
            amount = Decimal(amount)
            signed = amount if tx_type in _WALLET_IN else -amount
            _tx, created = WalletTransaction.objects.get_or_create(
                idempotency_key=key,
                defaults={
                    "customer": client, "type": tx_type, "amount": amount,
                    "reference": reference, "tenant_id": tenant.id,
                    "note": f"{TEST_MARK} — {tx_type} {reference}",
                    "balance_after": running + signed, "currency": "MAD",
                },
            )
            if created:
                running += signed
        Customer.objects.filter(pk=client.pk).update(
            wallet_balance=_ledger_balance(client, tenant.id), loyalty_points=120
        )

        # Driver wallet: top-up 300 + earning 8 (TEST-014 delivered) = 308.
        # GAP-8: the earning tx lives AFTER the delivery jobs are created
        # (below) so it can carry the reconciler key `earning:{job.id}`;
        # only the top-up is seeded here. The stored balance is updated
        # with the earning, in the same step.
        # R11-M6: same ledger-derived pattern as the client loop — the
        # top-up's balance_after continues the ledger total, and the stored
        # balance is recomputed from the ledger (with the earning, below)
        # instead of from this list.
        driver_running = _ledger_balance(driver, tenant.id)
        for tx_type, amount, reference, key in [
            ("topup", "300.00", "TEST-DRIVER-TOPUP", "test-seed-topup-driver"),
        ]:
            amount = Decimal(amount)
            signed = amount if tx_type in _WALLET_IN else -amount
            _tx, created = WalletTransaction.objects.get_or_create(
                idempotency_key=key,
                defaults={
                    "customer": driver, "type": tx_type, "amount": amount,
                    "reference": reference, "tenant_id": tenant.id,
                    "note": f"{TEST_MARK} — {tx_type} {reference}",
                    "balance_after": driver_running + signed, "currency": "MAD",
                },
            )
            if created:
                driver_running += signed
        Customer.objects.filter(pk=driver_zero.pk).update(wallet_balance=Decimal("0.00"))

        # Driver payout record for the delivered job + a PENDING cash-out
        # request (no money moves until the owner confirms it).
        DriverPayout.objects.get_or_create(
            idempotency_key="test-seed-payout-014",
            defaults={
                "driver": driver, "amount": Decimal("8.00"),
                "method": DriverPayout.Method.CASH,
                "reference": "TEST-014",
                "note": f"{TEST_MARK} — gain livraison TEST-014",
            },
        )
        DriverCashoutRequest.objects.get_or_create(
            code="TSTCASH1",
            status=DriverCashoutRequest.Status.PENDING,
            defaults={
                "driver": driver, "amount": Decimal("100.00"),
                "tenant_id": tenant.id,
                "expires_at": now + timedelta(hours=1),
            },
        )

        # Abandoned top-up (D4 clock): created, never credited → FAILED.
        CustomerTopUpAttempt.objects.get_or_create(
            session_id="test-seed-cs_abandoned",
            defaults={
                "customer": client, "amount": Decimal("200.00"),
                "currency": "MAD", "status": CustomerTopUpAttempt.Status.FAILED,
            },
        )

        # Delivery jobs — every state (plan §2.5).
        jobs = [
            ("TEST-004", DeliveryJob.Status.SEARCHING, None, {}),
            ("TEST-008", DeliveryJob.Status.ASSIGNED, driver,
             {"assigned_at": now - timedelta(minutes=20)}),
            ("TEST-011", DeliveryJob.Status.PICKED_UP, driver,
             {"assigned_at": now - timedelta(minutes=40),
              "picked_up_at": now - timedelta(minutes=10)}),
            ("TEST-014", DeliveryJob.Status.DELIVERED, driver,
             {"assigned_at": now - timedelta(hours=2),
              "picked_up_at": now - timedelta(hours=1, minutes=30),
              "delivered_at": now - timedelta(hours=1),
              "cash_collected": Decimal("90.00"),
              "driver_payout": Decimal("8.00"),
              "platform_commission": Decimal("2.00")}),
            ("TEST-023", DeliveryJob.Status.FAILED, driver,
             {"assigned_at": now - timedelta(hours=1),
              "failed_at": now - timedelta(minutes=30),
              "failure_reason": DeliveryJob.FailureReason.CUSTOMER_NO_SHOW,
              "failure_note": f"{TEST_MARK} — client injoignable",
              "resolution": DeliveryJob.Resolution.REFUNDED_CANCELLED}),
            # DELIVERED job whose order is still out_for_delivery (D3
            # reconciler path: failed completion).
            ("TEST-024", DeliveryJob.Status.DELIVERED, driver,
             {"assigned_at": now - timedelta(minutes=50),
              "picked_up_at": now - timedelta(minutes=20),
              "delivered_at": now - timedelta(minutes=10),
              "cash_collected": Decimal("0.00"),
              "driver_payout": Decimal("0.00"),
              "platform_commission": Decimal("0.00")}),
            # Stuck PICKED_UP with a COMPLETED order (rule (h) must not
            # alert hourly forever).
            ("TEST-025", DeliveryJob.Status.PICKED_UP, driver,
             {"assigned_at": now - timedelta(hours=3),
              "picked_up_at": now - timedelta(hours=2),
              "cash_collected": Decimal("0.00")}),
            # Admin-cancelled FAILED job (D1: must NOT resurrect via rule g).
            ("TEST-026", DeliveryJob.Status.CANCELLED, driver,
             {"assigned_at": now - timedelta(hours=1),
              "failed_at": now - timedelta(minutes=45),
              "cancelled_at": now - timedelta(minutes=40),
              "failure_reason": DeliveryJob.FailureReason.DRIVER_UNABLE,
              "resolution": DeliveryJob.Resolution.ADMIN_CANCELLED}),
        ]
        for num, status, drv, extra in jobs:
            fee = "10.00"
            defaults = {
                "status": status, "driver": drv,
                "pickup_address": "Restaurant Test — Centre, Tanger",
                "delivery_address": "Test Adresse 1, Tanger",
                "delivery_lat": 35.7595, "delivery_lng": -5.8339,
                "delivery_fee": Decimal(fee),
                "driver_payout": Decimal("0.00"),
                "platform_commission": Decimal("0.00"),
            }
            defaults.update(extra)
            DeliveryJob.objects.get_or_create(
                tenant_id=tenant.id, order_number=num, defaults=defaults
            )

        # GAP-8: driver earning for TEST-014 (delivered, payout 8.00).
        # The tx MUST carry the reconciler key `earning:{job.id}`:
        # reconcile_driver_earnings (Beat, every 15 min) looks for
        # exactly that key and re-runs _credit_driver_earnings when it
        # is missing. The old key `test-seed-earning-014` was invisible
        # to it, so the live run double-credited the 8.00 (tx 70,
        # 2026-12-02 01:14:25Z) and the driver balance read 316.00
        # instead of the designed 308.00. Real production earnings go
        # through _credit_driver_earnings with the correct key, so real
        # drivers were never affected — this is a TEST-seed artifact only.
        job_014 = DeliveryJob.objects.get(
            tenant_id=tenant.id, order_number="TEST-014"
        )
        earning_key = f"earning:{job_014.id}"
        # A DB seeded by the pre-fix seeder already holds the earning
        # under the old key: rename it onto the reconciler key instead
        # of minting a second 8.00 row. Guarded — when the reconciler
        # already credited (live: tx 70) the new key exists and the
        # rename must NOT run (idempotency_key is unique; a blind
        # rename would 500 on the duplicate key).
        if not WalletTransaction.objects.filter(idempotency_key=earning_key).exists():
            WalletTransaction.objects.filter(
                idempotency_key="test-seed-earning-014", customer=driver,
            ).update(idempotency_key=earning_key)
        # R11-M6: balance_after for a newly minted earning row is the
        # ledger-derived total (ledger before minting + 8.00); the stored
        # balance is recomputed from the ledger after the mint, so a
        # hand-added driver row survives a plain re-seed. (Do NOT add 8.00
        # to the top-up loop's running total: on a re-seed the earning is
        # already in the ledger and would be double-counted.)
        driver_ledger = _ledger_balance(driver, tenant.id)
        WalletTransaction.objects.get_or_create(
            idempotency_key=earning_key,
            defaults={
                "customer": driver, "type": "earning", "amount": Decimal("8.00"),
                "reference": "TEST-014", "tenant_id": tenant.id,
                "note": f"{TEST_MARK} — earning TEST-014",
                "balance_after": driver_ledger + Decimal("8.00"), "currency": "MAD",
            },
        )
        Customer.objects.filter(pk=driver.pk).update(
            wallet_balance=_ledger_balance(driver, tenant.id)
        )

        # Reservations (sales.Lead, R10-06 table link) — TEST tenant only.
        tomorrow = (now + timedelta(days=1)).astimezone(TEST_TZ).replace(
            hour=19, minute=0, second=0, microsecond=0
        )
        tonight = now.astimezone(TEST_TZ).replace(hour=20, minute=0, second=0, microsecond=0)
        yesterday = (now - timedelta(days=1)).astimezone(TEST_TZ).replace(
            hour=20, minute=0, second=0, microsecond=0
        )
        lead_new, _ = Lead.objects.get_or_create(
            tenant=tenant, name="Test Reservation Soir",
            booked_for=tomorrow,
            defaults={
                "email": "test-resa1@rostoy.test",
                "phone": TEST_PHONE_PREFIX + "101",
                "status": Lead.Status.NEW, "party_size": 4,
                "source": RESERVATION_SOURCE,
                "table_slug": "test-table-3", "table_label": "Table 3",
                "notes": f"{TEST_MARK} — réservation à venir",
            },
        )
        lead_won, _ = Lead.objects.get_or_create(
            tenant=tenant, name="Test Reservation Confirmée",
            booked_for=tonight,
            defaults={
                "email": "test-resa2@rostoy.test",
                "phone": TEST_PHONE_PREFIX + "102",
                "status": Lead.Status.WON, "party_size": 2,
                "source": RESERVATION_SOURCE,
                "table_slug": "test-table-1", "table_label": "Table 1",
                "notes": f"{TEST_MARK} — réservation confirmée",
            },
        )
        lead_absent, _ = Lead.objects.get_or_create(
            tenant=tenant, name="Test Reservation Absente",
            booked_for=yesterday,
            defaults={
                "email": "test-resa3@rostoy.test",
                "phone": TEST_PHONE_PREFIX + "103",
                "status": Lead.Status.NO_SHOW, "party_size": 6,
                "source": RESERVATION_SOURCE,
                "notes": f"{TEST_MARK} — client absent",
            },
        )
        # GAP-6: restore the reservation source on EVERY run —
        # get_or_create defaults only apply on first creation, so a
        # re-run would leave an operator-cleared (blank) source in place
        # and the row would stay invisible to the owner reservations list.
        for lead in (lead_new, lead_won, lead_absent):
            if lead.source != RESERVATION_SOURCE:
                lead.source = RESERVATION_SOURCE
                lead.save(update_fields=["source"])
        ReservationTimelineEvent.objects.get_or_create(
            lead=lead_won, action=ReservationTimelineEvent.Actions.STATUS_CHANGE,
            defaults={
                "tenant": tenant, "previous_status": Lead.Status.NEW,
                "new_status": Lead.Status.WON,
                "note": f"{TEST_MARK} — confirmée par le restaurant",
            },
        )
        ReservationTimelineEvent.objects.get_or_create(
            lead=lead_new, action=ReservationTimelineEvent.Actions.NOTE,
            defaults={
                "tenant": tenant,
                "note": f"{TEST_MARK} — demande reçue via le site",
            },
        )
