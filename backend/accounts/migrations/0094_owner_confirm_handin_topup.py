"""P1-6 owner-confirm hand-in top-up flag (hardening 12 Dec 2026).

Additive only. Default False: owner-confirmed hand-ins do not top up the
partner wallet (owner kept the cash); admin-confirmed still do.
"""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0093_delivery_wave_dd_scale"),
    ]

    operations = [
        migrations.AddField(
            model_name="platformconfig",
            name="owner_confirm_handin_tops_up_wallet",
            field=models.BooleanField(default=False),
        ),
        migrations.AlterField(
            model_name="drivercashhandin",
            name="wallet_topup_status",
            field=models.CharField(
                choices=[
                    ("not_attempted", "Not attempted"),
                    ("credited", "Partner wallet credited"),
                    ("skipped_no_partner_link", "No linked partner wallet"),
                    ("skipped_unverified_wallet", "Partner wallet unverified"),
                    ("skipped_owner_kept_cash", "Owner kept the cash (no top-up)"),
                    ("failed", "Top-up failed"),
                ],
                default="not_attempted",
                max_length=32,
            ),
        ),
    ]
