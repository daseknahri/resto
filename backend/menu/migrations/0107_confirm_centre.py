# Confirm centre v1 (29 Dec 2026): attempt history + queue fields.
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("menu", "0106_push_auth_encrypted"),
    ]

    operations = [
        migrations.AddField(
            model_name="order",
            name="next_callback_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.AddField(
            model_name="order",
            name="last_attempt_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="order",
            name="attempt_count",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="order",
            name="first_confirmed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name="ConfirmationAttempt",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True,
                                          serialize=False, verbose_name="ID")),
                ("actor_user_id", models.IntegerField(blank=True, null=True)),
                ("actor_label", models.CharField(blank=True, default="",
                                                 max_length=150)),
                ("outcome", models.CharField(
                    choices=[("no_answer", "No answer"),
                             ("callback_later", "Call back later"),
                             ("confirmed", "Confirmed"),
                             ("cancelled", "Cancelled"),
                             ("unreachable", "Unreachable"),
                             ("snooze_cleared", "Snooze cleared")],
                    db_index=True, max_length=20)),
                ("channel", models.CharField(
                    choices=[("call", "Call"), ("whatsapp", "WhatsApp"),
                             ("manual", "Manual")],
                    default="manual", max_length=12)),
                ("snooze_until", models.DateTimeField(blank=True, null=True)),
                ("note", models.CharField(blank=True, default="",
                                          max_length=500)),
                ("idempotency_key", models.UUIDField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True,
                                                    db_index=True)),
                ("order", models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name="confirmation_attempts", to="menu.order")),
            ],
            options={
                "ordering": ("created_at", "id"),
                "indexes": [
                    models.Index(fields=["order", "created_at"],
                                 name="conf_attempt_order_time_idx"),
                    models.Index(fields=["outcome", "created_at"],
                                 name="conf_attempt_outcome_time_idx"),
                ],
                "constraints": [
                    models.UniqueConstraint(
                        condition=models.Q(
                            ("idempotency_key__isnull", False)),
                        fields=["order", "idempotency_key"],
                        name="uniq_conf_attempt_order_idem"),
                ],
            },
        ),
        migrations.AddIndex(
            model_name="order",
            index=models.Index(fields=["status", "next_callback_at"],
                               name="order_status_callback_idx"),
        ),
    ]
