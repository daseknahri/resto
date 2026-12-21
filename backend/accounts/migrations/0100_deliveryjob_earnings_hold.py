from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0099_proof_photo_cash_review_gps_accuracy")]
    operations = [
        migrations.AddField(
            "deliveryjob", "earnings_hold_until",
            models.DateTimeField(blank=True, null=True)),
        migrations.AddField(
            "deliveryjob", "earnings_released_at",
            models.DateTimeField(blank=True, null=True)),
        migrations.AddField(
            "deliveryjob", "earnings_release_source",
            models.CharField(blank=True, default="", max_length=12)),
    ]
