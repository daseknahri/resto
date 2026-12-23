"""Generic 'other' business type (other-business Phase 1, 23 Dec 2026).

Additive choices change only: existing rows keep their type, the
restaurant default is unchanged, no data migration.
"""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tenancy", "0064_profile_trusted_cod_guards"),
    ]

    operations = [
        migrations.AlterField(
            model_name="profile",
            name="business_type",
            field=models.CharField(
                choices=[
                    ("restaurant", "Restaurant"),
                    ("cafe", "Café"),
                    ("bakery", "Bakery"),
                    ("grocery", "Grocery"),
                    ("retail", "Retail / Shop"),
                    ("pharmacy", "Pharmacy / Parapharmacie"),
                    ("other", "Other business / Shop"),
                ],
                default="restaurant",
                help_text=(
                    "Vertical this tenant operates in. Gates restaurant-only features "
                    "(tables, dine-in, waiter, kitchen, reservations) for non-restaurant types."
                ),
                max_length=20,
            ),
        ),
    ]
