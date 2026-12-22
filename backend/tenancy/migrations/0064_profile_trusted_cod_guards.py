"""Trusted-COD cap + daily rate (21 Dec 2026 P1-next B).

Defaults are flagged/reversible: trusted cap 1000 MAD (guest cap is
300), 10 trusted COD orders per customer per day, 0 = off for both
(same convention as the guest-COD guards).
"""
from decimal import Decimal

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tenancy", "0063_plan_code_choices"),
    ]

    operations = [
        migrations.AddField(
            model_name="profile",
            name="cod_max_total",
            field=models.DecimalField(
                decimal_places=2,
                default=Decimal("1000.00"),
                help_text="Maximum order total for trusted cash-on-handover (MAD). 0 = no cap. Default 1000 (flagged).",
                max_digits=10,
            ),
        ),
        migrations.AddField(
            model_name="profile",
            name="cod_max_orders_per_customer_per_day",
            field=models.PositiveSmallIntegerField(
                default=10,
                help_text="Max trusted cash-on-handover orders per customer per day. 0 = unlimited. Default 10 (flagged).",
            ),
        ),
    ]
