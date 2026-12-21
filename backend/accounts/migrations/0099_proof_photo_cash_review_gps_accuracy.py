from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0098_shared_wallet_driver_verification")]
    operations = [
        migrations.AddField(
            "customer", "driver_position_accuracy_m",
            models.FloatField(blank=True, null=True)),
        migrations.AddField(
            "deliveryjob", "proof_photo_sha256",
            models.CharField(blank=True, db_index=True, default="", max_length=64)),
        migrations.AddField(
            "deliveryjob", "proof_photo_at",
            models.DateTimeField(blank=True, null=True)),
        migrations.AddField(
            "deliveryjob", "proof_gps_distance_km",
            models.FloatField(blank=True, null=True)),
        migrations.AddField(
            "deliveryjob", "cash_short_amount",
            models.DecimalField(decimal_places=2, default=0, max_digits=8)),
        migrations.AddField(
            "deliveryjob", "cash_short_reason",
            models.CharField(blank=True, default="", max_length=300)),
        migrations.AddField(
            "deliveryjob", "delivery_review_flags",
            models.JSONField(blank=True, default=list)),
    ]
