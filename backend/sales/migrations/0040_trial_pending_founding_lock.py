# P0-6 (31 Dec 2026): trial-from-first-publish + founding price lock.
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("sales", "0039_lead_cancel_token_hash"),
    ]

    operations = [
        migrations.AddField(
            model_name="subscription",
            name="trial_pending_publish",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="subscription",
            name="founding_locked_price",
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=10, null=True),
        ),
        migrations.AddField(
            model_name="subscription",
            name="founding_locked_until",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="subscription",
            name="founding_locked_plan",
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="founding_locked_subscriptions",
                to="tenancy.plan"),
        ),
    ]
