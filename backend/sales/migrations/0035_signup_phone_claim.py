# Kepoli P1-next A (21 Dec 2026): atomic signup phone claim.
# Backfill from existing Profiles (whatsapp first, then phone),
# normalising inline (migrations must not import app code that may
# change). First tenant wins a duplicated number; later duplicates
# keep their Profile display number but hold no claim -- exactly the
# pre-existing ambiguity, now visible instead of racy.

from django.db import migrations, models
import django.db.models.deletion


def _normalize_e164(raw, default_dial_code="212"):
    cleaned = "".join(ch for ch in (raw or "") if ch.isdigit() or ch == "+")
    if not cleaned:
        return ""
    if cleaned.startswith("+"):
        digits = cleaned[1:]
    elif cleaned.startswith("00"):
        digits = cleaned[2:]
    elif cleaned.startswith("0"):
        digits = default_dial_code + cleaned[1:]
    else:
        return ""
    if not digits.isdigit() or len(digits) < 6:
        return ""
    return "+" + digits


def backfill_claims(apps, schema_editor):
    Profile = apps.get_model("tenancy", "Profile")
    SignupPhoneClaim = apps.get_model("sales", "SignupPhoneClaim")
    seen = set()
    rows = []
    for profile in Profile.objects.all().order_by("id").iterator():
        for raw in (profile.whatsapp, profile.phone):
            phone = _normalize_e164(raw)
            if phone and phone not in seen:
                seen.add(phone)
                rows.append(
                    SignupPhoneClaim(
                        phone_e164=phone,
                        tenant_id=profile.tenant_id,
                        source="backfill_profile",
                    )
                )
    SignupPhoneClaim.objects.bulk_create(rows, ignore_conflicts=True)


class Migration(migrations.Migration):

    dependencies = [
        ("sales", "0034_p1_billing_owner_2026_12_21"),
        ("tenancy", "0063_plan_code_choices"),
    ]

    operations = [
        migrations.CreateModel(
            name="SignupPhoneClaim",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("phone_e164", models.CharField(db_index=True, max_length=20, unique=True)),
                ("source", models.CharField(blank=True, default="", max_length=32)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "tenant",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="signup_phone_claims",
                        to="tenancy.tenant",
                    ),
                ),
            ],
            options={"ordering": ("-created_at", "-id")},
        ),
        migrations.RunPython(backfill_claims, migrations.RunPython.noop),
    ]
