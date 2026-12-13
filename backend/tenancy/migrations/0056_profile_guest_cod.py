"""Guest COD settings on Profile (hardening 12 Dec 2026). Additive only.

guest_cod_enabled defaults True (flagged reversible default); the guard
limits default to cap 300 MAD, 3 orders/phone/day, 5 orders/IP/hour,
10-minute duplicate window, block after 3 no-shows.
"""
from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tenancy", "0055_profile_timezone_default"),
    ]

    operations = [
        migrations.AddField(
            model_name="profile",
            name="guest_cod_enabled",
            field=models.BooleanField(
                default=True,
                help_text="Allow guests (no account/OTP) to order cash-on-delivery/pickup. Staff confirm by phone before the kitchen starts. Default ON.",
            ),
        ),
        migrations.AddField(
            model_name="profile",
            name="guest_cod_max_total",
            field=models.DecimalField(
                decimal_places=2,
                default=Decimal("300.00"),
                help_text="Maximum order total for a guest COD order (MAD). 0 = no cap. Default 300 (flagged).",
                max_digits=10,
            ),
        ),
        migrations.AddField(
            model_name="profile",
            name="guest_cod_max_orders_per_phone_per_day",
            field=models.PositiveSmallIntegerField(
                default=3,
                help_text="Max guest COD orders per phone number per day. 0 = unlimited. Default 3 (flagged).",
            ),
        ),
        migrations.AddField(
            model_name="profile",
            name="guest_cod_max_orders_per_ip_per_hour",
            field=models.PositiveSmallIntegerField(
                default=5,
                help_text="Max guest COD orders per IP address per hour. 0 = unlimited. Default 5 (flagged).",
            ),
        ),
        migrations.AddField(
            model_name="profile",
            name="guest_cod_duplicate_window_minutes",
            field=models.PositiveSmallIntegerField(
                default=10,
                help_text="Reject an identical guest COD order from the same phone within this many minutes as a duplicate. 0 = off. Default 10 (flagged).",
            ),
        ),
        migrations.AddField(
            model_name="profile",
            name="guest_cod_no_show_block_threshold",
            field=models.PositiveSmallIntegerField(
                default=3,
                help_text="Block a guest phone after this many no-show/unreachable confirmation calls. 0 = never auto-block. Default 3 (flagged).",
            ),
        ),
    ]
