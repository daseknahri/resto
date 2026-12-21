# 21 Dec 2026 hardening: constrain Plan.code to canonical codes + aliases
# so a typo'd admin-created plan cannot exist (unknown codes also fail
# closed to menu_whatsapp in tenancy.tiering.product_code_for_plan).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('tenancy', '0062_alter_profile_pending_auto_cancel_minutes'),
    ]

    operations = [
        migrations.AlterField(
            model_name='plan',
            name='code',
            field=models.SlugField(choices=[('starter', 'Starter (Menu + WhatsApp)'), ('growth', 'Growth (Online ordering)'), ('pro', 'Pro (Full POS)'), ('basic', 'Basic (alias of starter)'), ('menu_whatsapp', 'Menu + WhatsApp (alias of starter)'), ('online_ordering', 'Online ordering (alias of growth)'), ('full_pos', 'Full POS (alias of pro)')], unique=True),
        ),
    ]
