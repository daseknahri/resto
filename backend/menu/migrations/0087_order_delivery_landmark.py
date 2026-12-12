"""Wave D-C: structured dropoff detail on Order. Additive, reversible."""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("menu", "0086_order_commission_captured"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="delivery_quarter",
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name="order",
            name="delivery_landmark",
            field=models.CharField(blank=True, max_length=200),
        ),
        migrations.AddField(
            model_name="order",
            name="delivery_floor",
            field=models.CharField(blank=True, max_length=60),
        ),
        migrations.AddField(
            model_name="order",
            name="delivery_instructions",
            field=models.CharField(blank=True, max_length=300),
        ),
    ]
