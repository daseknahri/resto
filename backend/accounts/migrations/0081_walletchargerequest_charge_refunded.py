"""R7-03: visible "refunded" state for orphaned wallet charge requests.

When a CHARGED request can never land on its bill (order cancelled/completed/
settled before the first sync), the sync path now refunds the debit — this flag
records that the refund happened, so the request visibly reads "refunded".
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0080_deliveryjob_at_restaurant_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="walletchargerequest",
            name="charge_refunded",
            field=models.BooleanField(
                default=False,
                help_text="R7-03: True once an orphaned CHARGED request (order cancelled/completed/settled before the first sync) has been REFUNDED to the customer's wallet.",
            ),
        ),
    ]
