"""Loyalty-grant idempotency key (23 Dec 2026 heavy24-B).

The owner grant endpoint had no dedupe: a lost-response retry granted
the points twice. The audit row now carries the (tenant-namespaced)
client key, unique per tenant schema; replay compares the stored
customer/delta/reason and refuses a changed payload.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("menu", "0099_shop_phase2_gallery_selling_mode_variant_stock"),
    ]

    operations = [
        migrations.AddField(
            model_name="loyaltytransaction",
            name="idempotency_key",
            field=models.CharField(
                blank=True, max_length=120, null=True, unique=True),
        ),
    ]
