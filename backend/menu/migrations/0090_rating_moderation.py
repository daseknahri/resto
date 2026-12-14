from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("menu", "0089_alter_orderpayment_method")]

    operations = [
        migrations.AddField(model_name="rating", name="moderation_status",
            field=models.CharField(choices=[("visible", "Visible"), ("reported", "Reported — pending admin review"), ("hidden", "Hidden by platform admin")], db_index=True, default="visible", max_length=12)),
        migrations.AddField(model_name="rating", name="moderation_reason",
            field=models.CharField(blank=True, default="", max_length=16)),
        migrations.AddField(model_name="rating", name="moderation_reported_at",
            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="rating", name="moderation_reported_by_user_id",
            field=models.IntegerField(blank=True, null=True)),
        migrations.AddField(model_name="rating", name="moderation_hidden_at",
            field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="rating", name="moderation_hidden_by_user_id",
            field=models.IntegerField(blank=True, null=True)),
    ]
