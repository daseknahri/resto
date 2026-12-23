"""Drawer pay-in/out durable idempotency key (23 Dec 2026 heavy25-B).

The drawer transaction endpoint deduped on a 5-minute cache marker
only: a lost-response retry after the TTL (or a cache flush, or two
concurrent double-taps that both missed the cache) recorded the cash
movement twice and skewed the close expected total. The row now
carries the client key, unique per tenant schema; replay compares
session/kind/amount/reason and refuses a changed payload.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("menu", "0100_loyaltytransaction_idempotency_key"),
    ]

    operations = [
        migrations.AddField(
            model_name="drawertransaction",
            name="idempotency_key",
            field=models.CharField(
                blank=True, max_length=128, null=True, unique=True),
        ),
    ]
