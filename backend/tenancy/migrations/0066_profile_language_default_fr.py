"""New tenants default to French (flawfix gap 4, 29 Dec 2026).

Signup already forces profile.language="fr" (sales/billing_views);
the model default was still "en", so every other creation path
(admin, import, template, other-business) started English-first
for a Morocco-first product. Default-only change: existing rows
keep their language, no data migration.
"""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tenancy", "0065_other_business_type"),
    ]

    operations = [
        migrations.AlterField(
            model_name="profile",
            name="language",
            field=models.CharField(default="fr", max_length=5),
        ),
    ]
