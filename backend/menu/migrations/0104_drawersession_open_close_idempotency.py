from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("menu", "0103_analytics_session_id_hash"),
    ]

    operations = [
        migrations.AddField(
            model_name="drawersession",
            name="open_idempotency_key",
            field=models.CharField(
                blank=True, max_length=128, null=True, unique=True),
        ),
        migrations.AddField(
            model_name="drawersession",
            name="open_idempotency_fingerprint",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="drawersession",
            name="close_idempotency_key",
            field=models.CharField(
                blank=True, max_length=128, null=True, unique=True),
        ),
        migrations.AddField(
            model_name="drawersession",
            name="close_idempotency_fingerprint",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
    ]
