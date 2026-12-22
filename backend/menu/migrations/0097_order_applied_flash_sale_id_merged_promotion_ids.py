"""Flash-sale stamp + merged promotion ids (21 Dec 2026 next2-B).

applied_flash_sale_id records exactly which platform flash sale's
redemption_count a marketplace order consumed (previously only the
sale name was stamped, so a cancellation could never give the capped
slot back). merged_promotion_ids carries promotion ids merged in
from other orders by staff merge / full transfer, duplicates kept,
so a later cancel restores every consumed use once. No backfill:
historical flash uses stay consumed (conservative, same as 0096).
"""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("menu", "0096_order_is_trusted_cod_applied_promotion_id"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="applied_flash_sale_id",
            field=models.IntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="order",
            name="merged_promotion_ids",
            field=models.JSONField(blank=True, default=list),
        ),
    ]
