# Driver language option C (user decision 14 Dec 2026): ask once, remember
# on the account. Blank = never asked.
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0096_staff_pin_rating_moderation"),
    ]

    operations = [
        migrations.AddField(
            model_name="customer",
            name="driver_locale",
            field=models.CharField(blank=True, default="", max_length=10),
        ),
    ]
