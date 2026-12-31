from django.db import migrations, models

RIGHT_NAME = "right_impersonate"


def load_right_impersonate(apps, schema_editor):
    Right = apps.get_model("accesses", "Right")
    Role = apps.get_model("accesses", "Role")
    Right.objects.get_or_create(
        name=RIGHT_NAME,
        defaults={
            "label": "Consulter le compte d'un utilisateur",
            "category": "Administration",
            "is_global": True,
        },
    )
    # The full admin right no longer allows impersonating: without this, nobody could impersonate after the deployment
    Role.objects.filter(right_full_admin=True).update(**{RIGHT_NAME: True})


def remove_right_impersonate(apps, schema_editor):
    Right = apps.get_model("accesses", "Right")
    Right.objects.filter(name=RIGHT_NAME).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("accesses", "0026_impersonation_session"),
    ]

    operations = [
        migrations.AddField(
            model_name="role",
            name=RIGHT_NAME,
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(code=load_right_impersonate, reverse_code=remove_right_impersonate),
    ]
