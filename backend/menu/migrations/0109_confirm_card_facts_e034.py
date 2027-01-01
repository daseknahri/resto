# next142 (1 Jan 2027): confirm-card contact-tap outcomes
# (call_started / whatsapp_opened) + E034 index rename.
# tablesession_status_created_idx is 31 chars; Django E034 caps
# index names at 30 and blocks plain `migrate` system checks on
# tenant schemas. RenameIndex only renames in Postgres (63-char
# limit), no rebuild. Historical 0093 keeps the old name.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("menu", "0108_quote_price_door"),
    ]

    operations = [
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
                         ("quote_priced", "Quote priced"),
                         ("call_started", "Call started"),
                         ("whatsapp_opened", "WhatsApp opened")],
                db_index=True, max_length=20),
        ),
        migrations.RenameIndex(
            model_name="tablesession",
            new_name="tblsess_status_created_idx",
            old_name="tablesession_status_created_idx",
        ),
    ]
