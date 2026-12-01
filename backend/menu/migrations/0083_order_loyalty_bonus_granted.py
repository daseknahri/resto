"""R7-04: record milestone loyalty bonuses on the Order so cancel reverses them.

The first-order / birthday bonuses were bare balance bumps — never stored on the
order, never reversed — so place → cancel → place minted redeemable points with
zero spend. These columns hold the granted amounts; _reverse_loyalty_for_cancelled_order
claws them back alongside points_earned.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("menu", "0082_delete_dishbranchstate_staffbranch"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="first_order_bonus_points_granted",
            field=models.PositiveIntegerField(
                default=0,
                help_text="R7-04: first-order loyalty bonus points granted on this order. Recorded so cancellation reverses the grant (place → cancel → place must not mint points with zero spend).",
            ),
        ),
        migrations.AddField(
            model_name="order",
            name="birthday_bonus_points_granted",
            field=models.PositiveIntegerField(
                default=0,
                help_text="R7-04: birthday loyalty bonus points granted on this order. Recorded so cancellation reverses the grant.",
            ),
        ),
    ]
