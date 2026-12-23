"""Heavy27-D: analytics session_id hashed at rest.

Hashes every stored raw browser session id in place (SHA-256 hex, same
digest the ingest serializer now stores), preserving distinct-session
counts while removing the raw cross-visit correlator from owner-visible
rows. Runs per tenant schema. Reverse is a noop.
"""
import hashlib

from django.db import migrations


def hash_session_ids(apps, schema_editor):
    AnalyticsEvent = apps.get_model("menu", "AnalyticsEvent")
    batch = []
    for row in AnalyticsEvent.objects.exclude(session_id="").iterator(chunk_size=1000):
        row.session_id = hashlib.sha256(
            str(row.session_id).encode("utf-8")
        ).hexdigest()
        batch.append(row)
        if len(batch) >= 1000:
            AnalyticsEvent.objects.bulk_update(batch, ["session_id"])
            batch = []
    if batch:
        AnalyticsEvent.objects.bulk_update(batch, ["session_id"])


class Migration(migrations.Migration):

    dependencies = [
        ("menu", "0102_money_idempotency_fingerprint"),
    ]

    operations = [
        migrations.RunPython(hash_session_ids, migrations.RunPython.noop),
    ]
