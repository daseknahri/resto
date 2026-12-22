"""Order idempotency fingerprint (22 Dec 2026 next6-B).

Stamps the canonical checkout-request hash beside the client
idempotency key so a replay with a changed cart/customer/channel is
refused instead of returning the first order. No backfill: legacy
orders keep a blank fingerprint and replay lane-checks
customer/phone/fulfillment only.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("menu", "0097_order_applied_flash_sale_id_merged_promotion_ids"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="idempotency_fingerprint",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
    ]
