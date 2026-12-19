from decimal import Decimal
from django.db import migrations


def forwards(apps, schema_editor):
    Plan = apps.get_model("tenancy", "Plan")
    # P2 online ordering (19 Dec ruling). Price 149 is a TBD placeholder.
    Plan.objects.update_or_create(code="growth", defaults={
        "name": "Online ordering",
        "description": "Online orders dashboard + pickup/delivery, no POS",
        "can_checkout": True, "can_whatsapp_order": True,
        "max_languages": 3, "is_active": True,
        "price_monthly": Decimal("149.00"), "currency": "MAD",
    })
    Plan.objects.filter(code="starter").update(
        price_monthly=Decimal("99.00"), currency="MAD", is_active=True)
    Plan.objects.filter(code="pro").update(
        price_monthly=Decimal("249.00"), currency="MAD", is_active=True)


class Migration(migrations.Migration):
    dependencies = [("tenancy", "0060_product1_delivery_account")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
