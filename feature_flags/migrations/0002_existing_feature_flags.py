from django.db import migrations

from feature_flags.migration_helpers import create_feature_flag, rollback_feature_flag_creation

# The feature flags of Cohort360 that were read from its configuration, under the same keys.
# They are created closed, as in the default configuration of the front: each environment then sets its own values from the screen.
# The user lists hold real identifiers: they are never written in a migration, they are filled from the screen.
EXISTING_FLAGS = [
    {
        "key": "exportPurpose",
        "label": "Saisie de la finalité à l'export",
        "description": "Demande la finalité de l'export et les détails du projet de recherche dans le formulaire d'export.",
        "is_temporary": True,
    },
    {
        "key": "onboarding",
        "label": "Parcours d'accueil",
        "description": "Affiche le parcours d'accueil des nouveaux utilisateurs.",
        "is_temporary": True,
    },
    {
        "key": "contact",
        "label": "Lien de contact",
        "description": "Affiche le lien « Contact » dans le menu de gauche.",
        "is_temporary": False,
    },
    {
        "key": "locationMap",
        "label": "Carte des patients",
        "description": "Affiche la carte de répartition des patients dans l'aperçu d'une cohorte.",
        "is_temporary": False,
    },
]


def create_existing_flags(apps, schema_editor):
    for flag in EXISTING_FLAGS:
        create_feature_flag(apps, **flag)


def rollback_existing_flags(apps, schema_editor):
    for flag in EXISTING_FLAGS:
        rollback_feature_flag_creation(apps, key=flag["key"])


class Migration(migrations.Migration):
    dependencies = [
        ("feature_flags", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(code=create_existing_flags, reverse_code=rollback_existing_flags),
    ]
