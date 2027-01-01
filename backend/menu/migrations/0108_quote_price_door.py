# P0-5 Magic devis price door (31 Dec 2026).
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("menu", "0107_confirm_centre"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="quote_price",
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=10, null=True),
        ),
        migrations.AddField(
            model_name="order",
            name="quote_priced_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="confirmationattempt",
            name="outcome",
            field=models.CharField(
                choices=[("no_answer", "No answer"),
                         ("callback_later", "Call back later"),
                         ("confirmed", "Confirmed"),
                         ("cancelled", "Cancelled"),
                         ("unreachable", "Unreachable"),
                         ("snooze_cleared", "Snooze cleared"),
                         ("quote_priced", "Quote priced")],
                db_index=True, max_length=20),
        ),
    ]
