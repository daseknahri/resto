"""Seed a menu-only demo tenant (14 Dec 2026).

Proves the bottom-layer product end to end: a published online QR menu,
``Profile.menu_only_mode=True``, orders taken over WhatsApp only — no POS,
waiter, kitchen, driver or dispatch surface.

Safety, mirroring ``seed_test_data``:
- Hard-coded slug/schema ``menu-only-demo``; takes no tenant argument, so
  it can never be pointed at a real restaurant.
- Create-only / idempotent: re-running tops up missing rows and re-asserts
  the demo profile switches; it never duplicates dishes.
- Clearly-marked demo data, TEST phone range (+212 600 971 xxx), no real
  customer, no notifications (rows are written through the ORM only).
- The demo owner shares a documented demo-only password so the owner
  surface (menu builder + WhatsApp number setting) can be walked live.
  NEVER a real credential.
"""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.utils import timezone
from django_tenants.utils import schema_context

from tenancy.models import Domain, Plan, Profile, Tenant

DEMO_SLUG = "menu-only-demo"
DEMO_SCHEMA = "menu_only_demo"
DEMO_DOMAIN = "menu-only-demo.localhost"
DEMO_NAME = "Menu Demo — WhatsApp Only"
DEMO_WHATSAPP = "+212600971900"
DEMO_OWNER_USERNAME = "menu-only-owner@rostoy.test"
DEMO_OWNER_PASSWORD = "menu-only-demo-123"  # demo-only, documented above

MENU = [
    # (super_slug, super_name, [(cat_slug, cat_name, [(dish_slug, name, price, desc)])])
    (
        "demo-menu",
        "Menu",
        [
            (
                "demo-mains",
                "Plats",
                [
                    ("demo-tagine-poulet", "Tagine poulet citron", "65.00",
                     "Poulet fermier, citron confit, olives."),
                    ("demo-couscous-legumes", "Couscous legumes", "55.00",
                     "Semoule fine, legumes de saison."),
                    ("demo-pastilla", "Pastilla poulet", "70.00",
                     "Feuille de brick, amandes, cannelle."),
                ],
            ),
            (
                "demo-drinks",
                "Boissons",
                [
                    ("demo-the-menthe", "The a la menthe", "15.00", "The vert, menthe fraiche."),
                    ("demo-jus-orange", "Jus d'orange", "20.00", "Oranges pressees."),
                ],
            ),
        ],
    )
]


class Command(BaseCommand):
    help = "Seed the menu-only demo tenant (online menu + WhatsApp ordering only)."

    def handle(self, *args, **options):
        tenant = self._ensure_tenant()
        self._ensure_owner(tenant)
        self._seed_menu()
        self._publish(tenant)
        self.stdout.write(
            self.style.SUCCESS(
                f"Menu-only demo ready: tenant '{DEMO_SLUG}' at {DEMO_DOMAIN}, "
                f"WhatsApp {DEMO_WHATSAPP}, owner {DEMO_OWNER_USERNAME}."
            )
        )

    def _ensure_tenant(self):
        # Starter plan on purpose: menu-only mode must work without any
        # checkout entitlement (WhatsApp is the whole ordering channel).
        starter, _ = Plan.objects.get_or_create(
            code="starter",
            defaults={
                "name": "Basic",
                "description": "QR menu + WhatsApp ordering for launch and validation",
                "can_checkout": False,
                "can_whatsapp_order": True,
                "max_languages": 3,
                "is_active": True,
            },
        )
        tenant = Tenant.objects.filter(slug=DEMO_SLUG).first()
        if tenant is None:
            # Row first, schema outside any transaction (tenant migrations
            # include CREATE INDEX CONCURRENTLY) — mirrors seed_test_data.
            tenant = Tenant(
                schema_name=DEMO_SCHEMA,
                slug=DEMO_SLUG,
                name=DEMO_NAME,
                plan=starter,
            )
            tenant.auto_create_schema = False
            tenant.save()
            tenant.create_schema(check_if_exists=True, verbosity=0)
        else:
            with connection.cursor() as cur:
                cur.execute(
                    "SELECT 1 FROM information_schema.schemata WHERE schema_name = %s",
                    [DEMO_SCHEMA],
                )
                if cur.fetchone() is None:
                    tenant.create_schema(check_if_exists=True, verbosity=0)
        Domain.objects.get_or_create(
            domain=DEMO_DOMAIN,
            defaults={"tenant": tenant, "is_primary": True},
        )
        profile, _ = Profile.objects.get_or_create(
            tenant=tenant,
            defaults={"timezone": "Africa/Casablanca", "language": "fr"},
        )
        # Re-assert the demo switches every run (this tenant exists to demo
        # menu-only mode; an operator flip is restored by a plain re-run).
        profile.menu_only_mode = True
        profile.whatsapp = DEMO_WHATSAPP
        profile.phone = DEMO_WHATSAPP
        profile.city = "Tanger"
        # Brand readiness (tagline + resolvable WhatsApp) must read OK on the
        # publish tab — the demo is the onboarding reference.
        profile.tagline = "Cuisine marocaine, commande sur WhatsApp"
        profile.delivery_enabled = True
        profile.delivery_fee = Decimal("10.00")
        profile.platform_delivery_enabled = False
        profile.directory_opt_in = False
        profile.sms_notifications_enabled = False
        profile.reservation_reminders_enabled = False
        profile.is_open = True
        profile.save()
        return tenant

    def _ensure_owner(self, tenant):
        User = get_user_model()
        owner, _ = User.objects.get_or_create(
            username=DEMO_OWNER_USERNAME,
            defaults={
                "email": DEMO_OWNER_USERNAME,
                "first_name": "Menu Demo Owner",
                "role": User.Roles.TENANT_OWNER,
                "tenant": tenant,
            },
        )
        owner.role = User.Roles.TENANT_OWNER
        owner.tenant = tenant
        owner.set_password(DEMO_OWNER_PASSWORD)
        owner.save()
        if tenant.owner_id != owner.id:
            tenant.owner = owner
            tenant.save(update_fields=["owner"])

    def _seed_menu(self):
        from menu.models import Category, Dish, SuperCategory

        with schema_context(DEMO_SCHEMA):
            for super_slug, super_name, categories in MENU:
                super_cat, _ = SuperCategory.objects.get_or_create(
                    slug=super_slug,
                    defaults={"name": super_name, "is_published": True},
                )
                for cat_slug, cat_name, dishes in categories:
                    category, _ = Category.objects.get_or_create(
                        slug=cat_slug,
                        defaults={
                            "super_category": super_cat,
                            "name": cat_name,
                            "is_published": True,
                        },
                    )
                    for dish_slug, name, price, desc in dishes:
                        Dish.objects.get_or_create(
                            slug=dish_slug,
                            defaults={
                                "category": category,
                                "name": name,
                                "description": desc,
                                "price": Decimal(price),
                                "currency": "MAD",
                                "is_published": True,
                                "is_available": True,
                            },
                        )

    def _publish(self, tenant):
        from menu.models import Category, Dish
        from menu.visibility import (
            CUSTOMER_VISIBLE_CATEGORY_FILTER,
            CUSTOMER_VISIBLE_DISH_FILTER,
        )

        with schema_context(DEMO_SCHEMA):
            category_count = Category.objects.filter(
                **CUSTOMER_VISIBLE_CATEGORY_FILTER
            ).count()
            dish_count = Dish.objects.filter(**CUSTOMER_VISIBLE_DISH_FILTER).count()
        if category_count < 1 or dish_count < 1:
            raise CommandError(
                "Menu-only demo publish gate not satisfied: "
                f"{category_count} visible categories, {dish_count} visible dishes."
            )
        profile = Profile.objects.filter(tenant=tenant).first()
        profile.is_menu_published = True
        profile.published_at = timezone.now()
        profile.save(update_fields=["is_menu_published", "published_at"])
        try:
            from tenancy.api import _bust_tenant_meta_cache

            _bust_tenant_meta_cache(DEMO_SLUG)
        except Exception:
            pass
