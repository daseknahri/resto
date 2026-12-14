from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0095_deliveryjob_return_confirmed_at_and_more"),
        ("tenancy", "0057_profile_menu_only_mode"),
    ]

    operations = [
        migrations.AddField(model_name="user", name="staff_pin_hash",
            field=models.CharField(blank=True, default="", max_length=256)),
        migrations.AddField(model_name="user", name="pin_failed_attempts",
            field=models.PositiveSmallIntegerField(default=0)),
        migrations.AddField(model_name="user", name="pin_locked_until",
            field=models.DateTimeField(blank=True, null=True)),
        migrations.CreateModel(
            name="RatingModerationReport",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("rating_id", models.IntegerField(db_index=True)),
                ("order_number", models.CharField(blank=True, max_length=32)),
                ("score", models.PositiveSmallIntegerField()),
                ("comment_snapshot", models.TextField(blank=True)),
                ("reason", models.CharField(choices=[("abusive", "Abusive language"), ("fake", "Fake / not a real customer"), ("spam", "Spam"), ("other", "Other")], max_length=16)),
                ("status", models.CharField(choices=[("pending", "Pending admin review"), ("confirmed_hidden", "Confirmed hidden by admin"), ("restored", "Restored by admin"), ("withdrawn", "Withdrawn by owner")], db_index=True, default="pending", max_length=20)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("reviewed_at", models.DateTimeField(blank=True, null=True)),
                ("reported_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="rating_reports_made", to=settings.AUTH_USER_MODEL)),
                ("reviewed_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="rating_reports_reviewed", to=settings.AUTH_USER_MODEL)),
                ("tenant", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="rating_moderation_reports", to="tenancy.tenant")),
            ],
            options={"ordering": ("-created_at",)},
        ),
        migrations.AddConstraint(
            model_name="ratingmoderationreport",
            constraint=models.UniqueConstraint(
                condition=models.Q(status="pending"),
                fields=("tenant", "rating_id"),
                name="uniq_pending_rating_report_per_tenant",
            ),
        ),
    ]
