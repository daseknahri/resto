from django.db import migrations, models
import django.db.models.deletion


def backfill(apps, schema_editor):
    Customer = apps.get_model("accounts", "Customer")
    for c in Customer.objects.all().iterator():
        if c.is_suspended and c.is_driver:
            status = "suspended"
        elif c.driver_approved:
            status = "approved"
        elif c.driver_rejected_at:
            status = "rejected"
        elif c.is_driver:
            status = "pending"
        else:
            status = "none"
        if c.driver_verification_status != status:
            c.driver_verification_status = status
            c.save(update_fields=["driver_verification_status"])


class Migration(migrations.Migration):
    dependencies = [("accounts", "0097_customer_driver_locale")]
    operations = [
        migrations.AddField("customer", "driver_verification_status",
            models.CharField(choices=[("none","None"),("pending","Pending"),("approved","Approved"),("rejected","Rejected"),("suspended","Suspended")], db_index=True, default="none", max_length=16)),
        migrations.AddField("customer", "driver_plate", models.CharField(blank=True, default="", max_length=30)),
        migrations.AddField("customer", "driver_zone_name", models.CharField(blank=True, default="", max_length=80)),
        migrations.AddField("customer", "driver_id_doc_url", models.URLField(blank=True, default="")),
        migrations.AddField("customer", "driver_registration_url", models.URLField(blank=True, default="")),
        migrations.AddField("customer", "driver_papers_submitted_at", models.DateTimeField(blank=True, null=True)),
        migrations.AddField("customer", "driver_reviewed_at", models.DateTimeField(blank=True, null=True)),
        migrations.AddField("customer", "driver_reviewed_by_user_id", models.IntegerField(blank=True, null=True)),
        migrations.CreateModel("SharedWalletEntry", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("group_key", models.CharField(db_index=True, max_length=160)),
            ("kind", models.CharField(choices=[("counter_topup","Counter top-up"),("order_payment","Order payment"),("refund","Refund"),("reversal","Reversal"),("owner_payout","Owner payout")], max_length=24)),
            ("account", models.CharField(choices=[("customer_wallet","Customer wallet"),("owner_settlement","Owner settlement"),("platform_clearing","Platform clearing")], max_length=24)),
            ("signed_amount", models.DecimalField(decimal_places=2, max_digits=12)),
            ("tenant_id", models.IntegerField(blank=True, db_index=True, null=True)),
            ("actor_user_id", models.IntegerField(blank=True, null=True)),
            ("reference", models.CharField(blank=True, default="", max_length=160)),
            ("note", models.CharField(blank=True, default="", max_length=200)),
            ("currency", models.CharField(default="MAD", max_length=8)),
            ("created_at", models.DateTimeField(auto_now_add=True)),
            ("customer", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="shared_wallet_entries", to="accounts.customer")),
        ], options={"ordering": ("id",)}),
        migrations.CreateModel("OwnerSettlementPayout", fields=[
            ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
            ("tenant_id", models.IntegerField(db_index=True)),
            ("amount", models.DecimalField(decimal_places=2, max_digits=12)),
            ("method", models.CharField(choices=[("cash","Cash"),("bank_transfer","Bank transfer")], default="cash", max_length=16)),
            ("reference", models.CharField(blank=True, default="", max_length=160)),
            ("idempotency_key", models.CharField(max_length=160, unique=True)),
            ("actor_user_id", models.IntegerField(blank=True, null=True)),
            ("currency", models.CharField(default="MAD", max_length=8)),
            ("created_at", models.DateTimeField(auto_now_add=True)),
        ], options={"ordering": ("-created_at",)}),
        migrations.AddIndex("sharedwalletentry", models.Index(fields=("tenant_id","account","created_at"), name="sharedwal_tid_acct_idx")),
        migrations.AddConstraint("sharedwalletentry", models.UniqueConstraint(fields=("group_key","account"), name="sharedwal_group_acct_uniq")),
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
