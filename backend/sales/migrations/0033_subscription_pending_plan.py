# Proration ruling (20 Dec 2026): scheduled downgrade at renewal.
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("sales", "0032_subscriptioninvoice"),
    ]

    operations = [
        migrations.AddField(
            model_name="subscription",
            name="pending_plan",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="pending_subscriptions",
                to="tenancy.plan",
            ),
        ),
        migrations.AddField(
            model_name="subscription",
            name="pending_plan_effective_date",
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="adminauditlog",
            name="action",
            field=models.CharField(
                choices=[
                    ("lead_provisioned", "Lead provisioned"),
                    ("activation_resent", "Activation resent"),
                    ("onboarding_package_sent", "Onboarding package sent"),
                    ("tenant_settings_exported", "Tenant settings exported"),
                    ("tenant_settings_imported", "Tenant settings imported"),
                    ("tenant_settings_import_dry_run", "Tenant settings import dry-run"),
                    ("tier_upgrade_requested", "Tier upgrade requested"),
                    ("tier_upgrade_approved", "Tier upgrade approved"),
                    ("tier_upgrade_rejected", "Tier upgrade rejected"),
                    ("tier_downgrade_scheduled", "Tier downgrade scheduled"),
                    ("lead_archived", "Lead archived"),
                    ("user_role_changed", "User role changed"),
                    ("tenant_deactivated", "Tenant deactivated"),
                    ("tenant_reactivated", "Tenant reactivated"),
                    ("wallet_bonus_issued", "Wallet bonus issued"),
                    ("tenant_float_funded", "Tenant float funded"),
                    ("customer_wallet_credited", "Customer wallet credited"),
                    ("voucher_issued", "Wallet voucher issued"),
                    ("voucher_revoked", "Wallet voucher revoked"),
                    ("driver_approved", "Driver approved"),
                    ("driver_rejected", "Driver rejected"),
                    ("driver_payout_recorded", "Driver payout recorded"),
                    ("platform_settings_updated", "Platform settings updated"),
                    ("tenant_live_orders_viewed", "Tenant live orders viewed"),
                    ("customer_pii_viewed", "Customer PII viewed"),
                    ("customer_driver_toggled", "Customer driver toggled"),
                    ("delivery_job_created", "Delivery job created"),
                    ("tenant_deletion_requested", "Tenant deletion requested"),
                    ("plan_feature_flags_updated", "Plan feature flags updated"),
                    ("ride_pii_viewed", "Ride PII viewed"),
                    ("car_docs_viewed", "Car docs viewed"),
                    ("delivery_job_pii_viewed", "Delivery job PII viewed"),
                    ("customer_erased", "Customer PII erased"),
                    ("flash_sale_created", "Flash sale created"),
                    ("flash_sale_updated", "Flash sale updated"),
                    ("flash_sale_deleted", "Flash sale deleted"),
                    ("delivery_zone_created", "Delivery zone created"),
                    ("delivery_zone_updated", "Delivery zone updated"),
                    ("delivery_zone_deleted", "Delivery zone deleted"),
                    ("tenant_delivery_pricing_updated", "Tenant delivery pricing updated"),
                    ("customer_suspended", "Customer suspended"),
                    ("customer_profile_updated", "Customer profile updated"),
                    ("partner_cash_topup", "Partner cash top-up"),
                    ("owner_wallet_topup", "Owner wallet top-up"),
                    ("commission_settled", "Commission settled"),
                    ("commission_settlement_reversed", "Commission settlement reversed"),
                    ("tenant_customer_linked", "Tenant customer linked"),
                    ("tenant_customer_unlinked", "Tenant customer unlinked"),
                    ("subscription_cash_recorded", "Subscription cash recorded"),
                    ("self_signup_provisioned", "Self-signup provisioned"),
                ],
                max_length=64,
            ),
        ),
    ]
