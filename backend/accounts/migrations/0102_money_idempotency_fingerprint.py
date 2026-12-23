"""Payload-bound money idempotency (23 Dec 2026 heavy24-B).

Stamps a hash of the money payload beside the idempotency key on the
wallet/float/platform/receipt/voucher ledgers so a replay with a
changed amount/target/reference is refused instead of returning the
first movement. DriverCashoutRequest gains the create-call dedupe key
it never had. No backfill: legacy rows keep a blank fingerprint and
replay checks the stored fields (amount/type/identity/reference).
"""
from django.db import migrations, models


def _fp():
    return models.CharField(blank=True, default="", max_length=64)


class Migration(migrations.Migration):

    dependencies = [
        ("accounts", "0101_ride_abandon_exclusion"),
    ]

    operations = [
        migrations.AddField(
            model_name="wallettransaction",
            name="idempotency_fingerprint",
            field=_fp(),
        ),
        migrations.AddField(
            model_name="tenantfloattransaction",
            name="idempotency_fingerprint",
            field=_fp(),
        ),
        migrations.AddField(
            model_name="platformbalancetransaction",
            name="idempotency_fingerprint",
            field=_fp(),
        ),
        migrations.AddField(
            model_name="partnercashreceipt",
            name="idempotency_fingerprint",
            field=_fp(),
        ),
        migrations.AddField(
            model_name="voucherbatch",
            name="idempotency_fingerprint",
            field=_fp(),
        ),
        migrations.AddField(
            model_name="drivercashoutrequest",
            name="idempotency_key",
            field=models.CharField(
                blank=True, max_length=120, null=True, unique=True),
        ),
    ]
