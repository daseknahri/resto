"""Wave D-C: structured dropoff detail on DeliveryJob + SavedAddress.

Additive only (blank CharFields) — reversible by dropping the columns.
"""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0091_delivery_wave_db"),
    ]

    operations = [
        migrations.AddField(
            model_name="deliveryjob",
            name="dropoff_quarter",
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name="deliveryjob",
            name="dropoff_landmark",
            field=models.CharField(blank=True, max_length=200),
        ),
        migrations.AddField(
            model_name="deliveryjob",
            name="dropoff_floor",
            field=models.CharField(blank=True, max_length=60),
        ),
        migrations.AddField(
            model_name="deliveryjob",
            name="dropoff_instructions",
            field=models.CharField(blank=True, max_length=300),
        ),
        migrations.AddField(
            model_name="savedaddress",
            name="quarter",
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name="savedaddress",
            name="landmark",
            field=models.CharField(blank=True, max_length=200),
        ),
        migrations.AddField(
            model_name="savedaddress",
            name="floor",
            field=models.CharField(blank=True, max_length=60),
        ),
        migrations.AddField(
            model_name="savedaddress",
            name="instructions",
            field=models.CharField(blank=True, max_length=300),
        ),
    ]
