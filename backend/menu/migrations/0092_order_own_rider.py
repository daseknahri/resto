from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("menu", "0091_fiscal_receipt")]
    operations = [
        migrations.AddField(model_name="order", name="own_rider_name",
            field=models.CharField(blank=True, default="", max_length=80)),
        migrations.AddField(model_name="order", name="own_rider_phone",
            field=models.CharField(blank=True, default="", max_length=50)),
        migrations.AddField(model_name="order", name="own_rider_assigned_at",
            field=models.DateTimeField(blank=True, null=True)),
    ]
