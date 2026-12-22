"""Trusted-COD counting + exact promo restore (21 Dec 2026 P1-next B).

is_trusted_cod stamps the trusted cash-on-handover lane so its
per-customer daily cap can count orders. applied_promotion_id records
exactly which promotion's use_count an order consumed so a rejected
table round can restore it once (names are not unique). No backfill:
historical trusted orders are indistinguishable from wallet orders,
and historical promo uses stay consumed (conservative).
"""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("menu", "0095_order_is_confirmation_cod"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="is_trusted_cod",
            field=models.BooleanField(db_index=True, default=False),
        ),
        migrations.AddField(
            model_name="order",
            name="applied_promotion_id",
            field=models.IntegerField(blank=True, null=True),
        ),
    ]
