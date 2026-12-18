from django.db import migrations, models


def grandfather(apps, schema_editor):
    Profile = apps.get_model("tenancy", "Profile")
    for p in Profile.objects.all().iterator():
        if p.platform_delivery_enabled:
            p.delivery_provider = "platform"
        elif p.delivery_enabled:
            # Was already offering delivery: presumed own rider, owner
            # confirms name/phone at next profile save (warning shown).
            p.delivery_provider = "own"
        else:
            continue
        p.save(update_fields=["delivery_provider"])


class Migration(migrations.Migration):
    dependencies = [("tenancy", "0059_profile_fiscal_identity")]
    operations = [
        migrations.AddField(model_name="profile", name="delivery_provider",
            field=models.CharField(blank=True, choices=[("", "Not declared"), ("own", "Own delivery rider"), ("platform", "Platform signed riders")], default="", max_length=10,
                help_text="Who carries delivery orders: own rider or platform signed riders. Blank = delivery cannot activate.")),
        migrations.AddField(model_name="profile", name="own_rider_name",
            field=models.CharField(blank=True, default="", max_length=80)),
        migrations.AddField(model_name="profile", name="own_rider_phone",
            field=models.CharField(blank=True, default="", max_length=50)),
        migrations.AddField(model_name="profile", name="account_required_pickup_delivery",
            field=models.BooleanField(default=False,
                help_text="Pickup/delivery orders require a signed-in client account (guest cash orders refused).")),
        migrations.AlterField(model_name="profile", name="delivery_enabled",
            field=models.BooleanField(default=False,
                help_text="When False, the delivery fulfillment option is hidden from the customer checkout.")),
        migrations.RunPython(grandfather, migrations.RunPython.noop),
    ]
