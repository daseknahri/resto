from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("menu", "0104_drawersession_open_close_idempotency"),
    ]

    operations = [
        migrations.AddField(
            model_name="dish",
            name="price_visibility",
            field=models.CharField(
                choices=[("public", "Public price"),
                         ("on_request", "Price on request")],
                default="public",
                help_text="on_request hides the price publicly and routes to quote.",
                max_length=12,
            ),
        ),
        migrations.AddField(
            model_name="dish",
            name="pack_min_qty",
            field=models.PositiveIntegerField(
                blank=True, default=None,
                help_text="Piece mode: minimum order qty (packs). Null = no minimum.",
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="dish",
            name="pack_step_qty",
            field=models.PositiveIntegerField(
                blank=True, default=None,
                help_text="Piece mode: qty step (packs). Null = step 1.",
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="dish",
            name="stock_on_confirmation",
            field=models.BooleanField(
                default=False,
                help_text="Decrement stock at owner confirmation, not placement.",
            ),
        ),
        migrations.AddField(
            model_name="dish",
            name="is_demo",
            field=models.BooleanField(
                default=False,
                help_text="Seeded demo catalogue row (marked DEMO, clearable).",
            ),
        ),
        migrations.AddField(
            model_name="dishoption",
            name="price_absolute",
            field=models.DecimalField(
                blank=True, decimal_places=2, default=None,
                help_text="Absolute variant price replacing base. Null = use price_delta.",
                max_digits=8, null=True,
            ),
        ),
        migrations.AddField(
            model_name="dishoption",
            name="brand",
            field=models.CharField(blank=True, default="", max_length=80),
        ),
        migrations.AddField(
            model_name="dishoption",
            name="unit_label",
            field=models.CharField(blank=True, default="", max_length=40),
        ),
        migrations.AddField(
            model_name="order",
            name="deferred_stock_decremented_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="order",
            name="stock_shortage",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="orderitem",
            name="stock_deferred",
            field=models.BooleanField(default=False),
        ),
    ]
