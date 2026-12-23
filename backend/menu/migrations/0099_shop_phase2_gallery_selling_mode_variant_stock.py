"""Phase2 shop depth (23 Dec 2026 heavy24 A).

Additive only: Dish gallery + selling_mode (piece/weight/quote/service)
+ weight knobs, DishOption variant sku/barcode/stock/image/availability,
OrderItem weight-line snapshot (qty_decimal + estimated band). Legacy
rows default to piece mode with empty gallery; no backfill.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("menu", "0098_order_idempotency_fingerprint"),
    ]

    operations = [
        migrations.AddField(
            model_name="dish",
            name="gallery_urls",
            field=models.JSONField(
                blank=True,
                default=list,
                help_text="Extra product photos (max 8 URLs). image_url stays the cover.",
            ),
        ),
        migrations.AddField(
            model_name="dish",
            name="selling_mode",
            field=models.CharField(
                choices=[
                    ("piece", "Piece / fixed unit"),
                    ("weight", "By weight (per kg)"),
                    ("quote", "Quote / devis"),
                    ("service", "Service request"),
                ],
                default="piece",
                help_text="How this product is sold. quote/service are request-only.",
                max_length=12,
            ),
        ),
        migrations.AddField(
            model_name="dish",
            name="unit_step",
            field=models.DecimalField(
                blank=True,
                decimal_places=3,
                default=None,
                help_text="Weight mode: qty step in kg (e.g. 0.250). Null outside weight mode.",
                max_digits=6,
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="dish",
            name="min_qty",
            field=models.DecimalField(
                blank=True,
                decimal_places=3,
                default=None,
                help_text="Weight mode: minimum qty in kg. Null outside weight mode.",
                max_digits=8,
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="dish",
            name="weight_tolerance_pct",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                default=None,
                help_text="Weight mode: +/- % band around the estimated total (final weighed price).",
                max_digits=5,
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="dishoption",
            name="sku",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="dishoption",
            name="barcode",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="dishoption",
            name="stock_qty",
            field=models.PositiveIntegerField(
                blank=True,
                default=None,
                help_text="Variant stock. null = unlimited. 0 = variant sold out at checkout.",
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="dishoption",
            name="image_url",
            field=models.URLField(blank=True, default=""),
        ),
        migrations.AddField(
            model_name="dishoption",
            name="is_available",
            field=models.BooleanField(
                default=True,
                help_text="False = variant hidden/blocked at checkout even if stock remains.",
            ),
        ),
        migrations.AddField(
            model_name="orderitem",
            name="qty_decimal",
            field=models.DecimalField(
                blank=True, decimal_places=3, default=None, max_digits=10, null=True
            ),
        ),
        migrations.AddField(
            model_name="orderitem",
            name="unit_label",
            field=models.CharField(blank=True, default="", max_length=40),
        ),
        migrations.AddField(
            model_name="orderitem",
            name="selling_mode",
            field=models.CharField(blank=True, default="", max_length=12),
        ),
        migrations.AddField(
            model_name="orderitem",
            name="estimated_low",
            field=models.DecimalField(
                blank=True, decimal_places=2, default=None, max_digits=10, null=True
            ),
        ),
        migrations.AddField(
            model_name="orderitem",
            name="estimated_high",
            field=models.DecimalField(
                blank=True, decimal_places=2, default=None, max_digits=10, null=True
            ),
        ),
    ]
