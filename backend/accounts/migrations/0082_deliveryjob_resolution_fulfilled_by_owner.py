"""R7-31: fulfilled-by-owner Resolution value for DeliveryJob.resolution.

When the owner completes an order themselves (FAILED job, or driverless
SEARCHING — the R6-04 case), complete_delivery_job_for_order stamps this so
the job carries its own resolution instead of every guard depending on a live
cross-schema order read (the FAILED re-alert scan only sees resolution="").
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0081_walletchargerequest_charge_refunded"),
    ]

    operations = [
        migrations.AlterField(
            model_name="deliveryjob",
            name="resolution",
            field=models.CharField(blank=True, choices=[("redispatched", "Re-dispatched"), ("refunded_cancelled", "Refunded & cancelled"), ("noshow_paid", "Driver paid (no-show)"), ("fulfilled_by_owner", "Fulfilled by owner")], max_length=20),
        ),
    ]
