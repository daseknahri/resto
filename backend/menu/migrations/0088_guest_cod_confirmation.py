"""Guest COD confirmation call (hardening 12 Dec 2026). Additive only."""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("menu", "0087_order_delivery_landmark"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="confirmation_state",
            field=models.CharField(
                choices=[
                    ("none", "Not required"),
                    ("awaiting_call", "Awaiting confirmation call"),
                    ("confirmed", "Confirmed by phone"),
                    ("rejected", "Rejected on confirmation call"),
                ],
                db_index=True,
                default="none",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="order",
            name="is_guest_cod",
            field=models.BooleanField(db_index=True, default=False),
        ),
        migrations.AddField(
            model_name="order",
            name="guest_ip",
            field=models.GenericIPAddressField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="order",
            name="confirmation_decided_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="order",
            name="confirmation_decided_by_user_id",
            field=models.IntegerField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="order",
            name="cancel_reason",
            field=models.CharField(
                blank=True,
                choices=[
                    ("out_of_stock", "Out of stock"),
                    ("too_busy", "Too busy"),
                    ("closing_soon", "Closing soon"),
                    ("item_unavailable", "Item unavailable"),
                    ("address_issue", "Address issue"),
                    ("customer_request", "Customer request"),
                    ("confirmation_failed", "Confirmation call failed"),
                    ("other", "Other"),
                ],
                default="",
                help_text="Canned reason code for a staff cancellation. Blank if not staff-cancelled.",
                max_length=32,
            ),
        ),
        migrations.CreateModel(
            name="GuestCodPhoneFlag",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("phone_digits", models.CharField(db_index=True, max_length=9, unique=True)),
                ("phone", models.CharField(blank=True, max_length=30)),
                ("no_show_count", models.PositiveIntegerField(default=0)),
                ("blocked", models.BooleanField(db_index=True, default=False)),
                ("reason", models.CharField(blank=True, default="", max_length=200)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ("-updated_at",)},
        ),
    ]
