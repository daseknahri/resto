from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model

from tenancy.models import Domain, Plan, Tenant


class Command(BaseCommand):
    help = (
        "Seed default plans (create-only) and an optional demo tenant/superadmin. "
        "Plans are created with the seeded defaults ONLY when missing — an existing "
        "plan is never overwritten, so owner edits (prices, limits, is_active) "
        "survive every deploy. To change a seeded default, edit the plan in the "
        "admin / a data migration instead. "
        "NOTE: tenancy/migrations/0008 calls seed_plans the source of truth — "
        "that comment describes the SEED values, not a rewrite-on-deploy policy."
    )

    def add_arguments(self, parser):
        parser.add_argument("--with-demo", action="store_true", help="Create a demo tenant and superadmin user")
        parser.add_argument("--domain", default="demo.localhost", help="Domain for demo tenant")
        parser.add_argument("--email", default="admin@example.com", help="Email for platform superadmin")
        parser.add_argument("--password", default="admin123", help="Password for platform superadmin")

    def handle(self, *args, **options):
        self.stdout.write("Seeding plans...")
        starter, _ = Plan.objects.get_or_create(
            code="starter",
            defaults={
                "name": "Basic",
                "description": "QR menu + WhatsApp ordering for launch and validation",
                "can_checkout": False,
                "can_whatsapp_order": True,
                "max_languages": 3,
                "is_active": True,
                # Founding price (user decision 14 Dec 2026, reversible
                # config only — no billing launch): menu-only 99 MAD/mo.
                "price_monthly": "99.00",
                "currency": "MAD",
            },
        )
        growth, _ = Plan.objects.get_or_create(
            code="growth",
            defaults={
                "name": "Online ordering",
                "description": "Online orders dashboard + pickup/delivery, no POS",
                "can_checkout": True,
                "can_whatsapp_order": True,
                "max_languages": 3,
                "is_active": True,
                # PLACEHOLDER TBD (19 Dec): 149 MAD/mo suggested, not decided.
                "price_monthly": "149.00",
                "currency": "MAD",
            },
        )
        pro, _ = Plan.objects.get_or_create(
            code="pro",
            defaults={
                "name": "Pro",
                "description": "Checkout, analytics, and advanced controls",
                "can_checkout": True,
                "can_whatsapp_order": True,
                "max_languages": 4,
                # Full POS launched for self-signup auto-provision
                # (user decision 16 Dec 2026): menu-only 99 / full 249.
                "is_active": True,
                # Founding price (user decision 14 Dec 2026, reversible
                # config only — no billing launch): full Rostoy 249 MAD/mo.
                "price_monthly": "249.00",
                "currency": "MAD",
            },
        )
        self.stdout.write(self.style.SUCCESS("Plans ensured."))

        if options["with_demo"]:
            User = get_user_model()
            user, created = User.objects.get_or_create(
                username=options["email"],
                defaults={
                    "email": options["email"],
                    "role": User.Roles.PLATFORM_SUPERADMIN,
                    "is_staff": True,
                    "is_superuser": True,
                },
            )
            if created:
                user.set_password(options["password"])
                user.save()
                self.stdout.write(self.style.SUCCESS(f"Superadmin created: {options['email']}"))
            else:
                self.stdout.write("Superadmin already exists; skipping password set.")

            # Create the demo tenant WITHOUT letting get_or_create's implicit
            # transaction wrap schema creation: the tenant migrations include
            # AddIndexConcurrently (CREATE INDEX CONCURRENTLY), which Postgres forbids
            # inside a transaction. Build the row first, then the schema outside any
            # transaction (mirrors sales/services.provision_lead — MULTITENANCY-1).
            tenant = Tenant.objects.filter(slug="demo").first()
            if tenant is None:
                tenant = Tenant(
                    schema_name="demo",
                    slug="demo",
                    name="Demo Restaurant",
                    plan=starter,
                    owner=user,
                )
                tenant.auto_create_schema = False
                tenant.save()
                tenant.create_schema(check_if_exists=True)
            Domain.objects.get_or_create(
                domain=options["domain"],
                defaults={"tenant": tenant, "is_primary": True},
            )
            self.stdout.write(self.style.SUCCESS("Demo tenant and domain ensured."))

        self.stdout.write(self.style.SUCCESS("Seeding complete."))
