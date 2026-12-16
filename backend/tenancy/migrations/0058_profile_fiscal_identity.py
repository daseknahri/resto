"""Moroccan fiscal identity on Profile (16 Dec 2026). Additive only.

legal_name / ICE / RC / IF / patente printed on the fiscal receipt.
All blank-default: tenants that never issue receipts are unchanged.
"""
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("tenancy", "0057_profile_menu_only_mode"),
    ]

    operations = [
        migrations.AddField(
            model_name="profile",
            name="legal_name",
            field=models.CharField(
                blank=True,
                default="",
                help_text="Legal business name (raison sociale) printed on fiscal receipts. Blank = tenant name.",
                max_length=200,
            ),
        ),
        migrations.AddField(
            model_name="profile",
            name="ice",
            field=models.CharField(
                blank=True,
                default="",
                help_text="ICE — Identifiant Commun de l'Entreprise (15 digits), printed on fiscal receipts.",
                max_length=15,
            ),
        ),
        migrations.AddField(
            model_name="profile",
            name="rc_number",
            field=models.CharField(
                blank=True,
                default="",
                help_text="RC — registre de commerce number, printed on fiscal receipts.",
                max_length=40,
            ),
        ),
        migrations.AddField(
            model_name="profile",
            name="if_number",
            field=models.CharField(
                blank=True,
                default="",
                help_text="IF — identifiant fiscal, printed on fiscal receipts.",
                max_length=40,
            ),
        ),
        migrations.AddField(
            model_name="profile",
            name="patente_number",
            field=models.CharField(
                blank=True,
                default="",
                help_text="Patente / taxe professionnelle number, printed on fiscal receipts.",
                max_length=40,
            ),
        ),
    ]
