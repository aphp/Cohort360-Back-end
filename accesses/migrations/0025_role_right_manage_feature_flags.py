from django.db import migrations, models

RIGHT_NAME = "right_manage_feature_flags"


def load_right_manage_feature_flags(apps, schema_editor):
    Right = apps.get_model("accesses", "Right")
    Role = apps.get_model("accesses", "Role")
    Right.objects.get_or_create(
        name=RIGHT_NAME,
        defaults={
            "label": "Gérer les fonctionnalités de Cohort360",
            "category": "Administration",
            "is_global": True,
        },
    )
    # Full admins pass user_can_manage_feature_flags anyway: the right is ticked on their roles only so that the Portail does not show it unticked
    Role.objects.filter(right_full_admin=True).update(**{RIGHT_NAME: True})


def remove_right_manage_feature_flags(apps, schema_editor):
    Right = apps.get_model("accesses", "Right")
    Right.objects.filter(name=RIGHT_NAME).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("accesses", "0024_role_right_extract_export_purposes"),
    ]

    operations = [
        migrations.AddField(
            model_name="role",
            name=RIGHT_NAME,
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(code=load_right_manage_feature_flags, reverse_code=remove_right_manage_feature_flags),
    ]
