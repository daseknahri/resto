"""Moroccan fiscal receipt (16 Dec 2026). Additive only.

- Category.tva_rate: per-category TVA % (blank = profile default).
- OrderItem.tva_rate: placement snapshot of the category rate.
- FiscalCounter / FiscalReceipt: sequential numbering + immutable snapshot.
"""
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("menu", "0090_rating_moderation"),
    ]

    operations = [
        migrations.AddField(
            model_name="category",
            name="tva_rate",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                default=None,
                help_text=(
                    "Per-category TVA rate % for the fiscal receipt breakdown "
                    "(e.g. 10.00 restauration, 20.00 boissons/alcool in Morocco). "
                    "Blank = use the profile default VAT rate. Prices stay TVA-inclusive."
                ),
                max_digits=5,
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="orderitem",
            name="tva_rate",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                default=None,
                help_text="TVA rate % snapshot from the dish category at order placement. Null = profile default.",
                max_digits=5,
                null=True,
            ),
        ),
        migrations.CreateModel(
            name="FiscalCounter",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("year", models.PositiveIntegerField(unique=True)),
                ("last_number", models.PositiveIntegerField(default=0)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
        ),
        migrations.CreateModel(
            name="FiscalReceipt",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("year", models.PositiveIntegerField(db_index=True)),
                ("number", models.PositiveIntegerField()),
                ("snapshot", models.JSONField(default=dict)),
                ("issued_by_user_id", models.IntegerField(blank=True, null=True)),
                ("issued_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                (
                    "order",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="fiscal_receipt",
                        to="menu.order",
                    ),
                ),
            ],
            options={
                "ordering": ("-issued_at",),
                "constraints": [
                    models.UniqueConstraint(fields=["year", "number"], name="uniq_fiscal_year_number"),
                ],
            },
        ),
    ]
