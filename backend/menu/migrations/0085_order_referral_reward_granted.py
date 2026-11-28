"""R7-27: record referral reward points on the Order so cancel reverses them.

The referral reward was granted at placement with no payment check and never
stored on the order, so an unpaid COD order minted points and cancel kept them.
The granted amount is now recorded here; _reverse_loyalty_for_cancelled_order
claws it back from both the referee and the referrer.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("menu", "0084_loyaltytransaction"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="referral_reward_points_granted",
            field=models.PositiveIntegerField(
                default=0,
                help_text="R7-27: referral reward points granted on this order (to the referee; the referrer got the same amount). Recorded so cancellation reverses the grant for both sides.",
            ),
        ),
    ]
