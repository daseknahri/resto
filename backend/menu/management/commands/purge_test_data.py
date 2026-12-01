"""Delete the whole TEST tenant (slug 'test') and all its seeded rows.

Companion to seed_test_data.py: removes the tenant schema, the tenant
row, its domain, and every public-schema row the seeder created (test
customers, test users, delivery jobs, float ledger, reservations,
customer-order mirrors). Never touches any other tenant — the slug is
hard-coded, exactly like the seeder, so it cannot be pointed at demo
or at a real restaurant.
"""

from django.core.management.base import BaseCommand

from menu.management.commands.seed_test_data import TEST_SLUG, _wipe_test_tenant


class Command(BaseCommand):
    help = "Delete the whole TEST tenant (slug 'test') and its seeded rows."

    def handle(self, *args, **options):
        _wipe_test_tenant()
        self.stdout.write(
            self.style.SUCCESS(f"TEST tenant '{TEST_SLUG}' purged.")
        )
