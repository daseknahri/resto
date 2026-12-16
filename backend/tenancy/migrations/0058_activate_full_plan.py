"""Launch the full-POS plan for self-signup (16 Dec 2026 decisions).

Menu-only (starter/basic) 99 MAD and full POS (pro) 249 MAD are both
self-signup choices now, so pro must be active for provisioning.
Prices are only filled when missing — owner edits are never overwritten.
"""
from decimal import Decimal

from django.db import migrations


def forwards(apps, schema_editor):
    Plan = apps.get_model("tenancy", "Plan")
    Plan.objects.filter(code="pro").update(is_active=True)
    Plan.objects.filter(code="pro", price_monthly__isnull=True).update(
        price_monthly=Decimal("249.00"), currency="MAD"
    )
    Plan.objects.filter(code="starter", price_monthly__isnull=True).update(
        price_monthly=Decimal("99.00"), currency="MAD"
    )


def backwards(apps, schema_editor):
    # Deliberately no-op: deactivating a launched plan on rollback would
    # strand self-signup tenants; the owner can deactivate in admin.
    pass


class Migration(migrations.Migration):
    dependencies = [("tenancy", "0057_profile_menu_only_mode")]
    operations = [migrations.RunPython(forwards, backwards)]
