# Kepoli next6 Track A (22 Dec 2026): stored billing anchor day so
# month-end billing does not drift (Jan 31 -> Feb 28 -> Mar 31, never
# Mar 28). Backfilled from the trial end / subscription end / start
# date already on each row; applied only on throwaway DBs until the
# merge/deploy batch the user approves.

from django.db import migrations, models


def backfill_anchor_day(apps, schema_editor):
    Subscription = apps.get_model("sales", "Subscription")
    for sub in Subscription.objects.all().iterator():
        anchor = None
        if sub.trial_ends_at is not None:
            anchor = sub.trial_ends_at.date()
        elif sub.end_date is not None:
            anchor = sub.end_date
        elif sub.start_date is not None:
            anchor = sub.start_date
        if anchor is not None:
            sub.billing_anchor_day = anchor.day
            sub.save(update_fields=["billing_anchor_day"])


class Migration(migrations.Migration):

    dependencies = [
        ("sales", "0036_alter_adminauditlog_action"),
    ]

    operations = [
        migrations.AddField(
            model_name="subscription",
            name="billing_anchor_day",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.RunPython(backfill_anchor_day, migrations.RunPython.noop),
    ]
