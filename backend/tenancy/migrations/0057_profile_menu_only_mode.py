"""Menu-only product mode flag on Profile (14 Dec 2026). Additive only.

Default False: every existing tenant keeps the full product unchanged.
"""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tenancy", "0056_profile_guest_cod"),
    ]

    operations = [
        migrations.AddField(
            model_name="profile",
            name="menu_only_mode",
            field=models.BooleanField(
                default=False,
                help_text=(
                    "Menu-only product: online QR menu + WhatsApp ordering only. "
                    "Hides and backend-blocks POS/waiter/kitchen/driver/dispatch "
                    "surfaces. Default off = full product."
                ),
            ),
        ),
    ]
