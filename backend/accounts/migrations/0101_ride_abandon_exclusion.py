from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0100_deliveryjob_earnings_hold")]
    operations = [
        migrations.AddField(
            "riderequest", "abandoned_by_driver_id",
            models.IntegerField(blank=True, null=True)),
        migrations.AddField(
            "riderequest", "abandon_exclusion_until",
            models.DateTimeField(blank=True, null=True)),
    ]
