"""Confirmation-COD counting (21 Dec 2026 P1).

Signed-in confirmation-COD orders never counted toward the guest
phone/IP/duplicate caps and never fed the no-show blocklist because
the counters keyed on is_guest_cod (guest lane only). Add the lane
flag stamped on both lanes and backfill it from the historical
markers: guest COD, or any order that ever entered the confirmation
call state (awaiting/confirmed/rejected -- only confirmation-COD
orders ever leave "none").
"""
from django.db import migrations, models


def backfill(apps, schema_editor):
    Order = apps.get_model("menu", "Order")
    Order.objects.filter(
        models.Q(is_guest_cod=True)
        | ~models.Q(confirmation_state="none")
    ).update(is_confirmation_cod=True)


class Migration(migrations.Migration):
    dependencies = [
        ("menu", "0094_alter_order_cancel_reason"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="is_confirmation_cod",
            field=models.BooleanField(db_index=True, default=False),
        ),
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
