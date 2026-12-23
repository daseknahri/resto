"""Staff/session payment tender-intent fingerprint (23 Dec 2026 heavy26-B).

Replay compared method + explicit amount only, so an omitted-amount
(full outstanding/balance) replay under the key of an explicit
partial silently returned the partial as success and the remainder
was never collected. The fingerprint binds omitted-vs-explicit
intent; blank legacy rows keep the stored-field checks.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("menu", "0101_drawertransaction_idempotency_key"),
    ]

    operations = [
        migrations.AddField(
            model_name="orderpayment",
            name="idempotency_fingerprint",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="sessionpayment",
            name="idempotency_fingerprint",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
    ]
