"""R7-26: audit trail for manual loyalty-point adjustments.

The owner grant endpoint bumped Customer.loyalty_points with no record of who,
how much, or why. Every manual adjustment now writes a LoyaltyTransaction row
in the same atomic block as the balance update.
"""

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("menu", "0083_order_loyalty_bonus_granted"),
    ]

    operations = [
        migrations.CreateModel(
            name="LoyaltyTransaction",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("delta", models.IntegerField(help_text="Points granted (+) or deducted (-).")),
                ("balance_after", models.IntegerField(help_text="Customer.loyalty_points immediately after this adjustment.")),
                ("reason", models.CharField(blank=True, default="", help_text="Why the adjustment was made (owner-supplied).", max_length=500)),
                ("actor_user_id", models.IntegerField(blank=True, help_text="Id of the owner/staff user who made the adjustment.", null=True)),
                ("actor_name", models.CharField(blank=True, default="", help_text="Display name of the user who made the adjustment.", max_length=120)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("customer", models.ForeignKey(help_text="Customer whose global loyalty balance was adjusted.", on_delete=django.db.models.deletion.CASCADE, related_name="loyalty_transactions", to="accounts.customer")),
            ],
            options={
                "ordering": ("-created_at",),
                "verbose_name": "Loyalty Transaction",
            },
        ),
    ]
