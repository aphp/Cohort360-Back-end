import django.core.validators
from django.db import migrations, models
from django.db.models import F, Value
from django.db.models.functions import Concat

# Suffix completing a partial date to the first day of its year or month, by pattern of the partial date
PARTIAL_DATE_SUFFIXES = {r"^\d{4}$": "-01-01", r"^\d{4}-\d{2}$": "-01"}


def complete_partial_dates(apps, schema_editor):
    # Rollback only: the former date columns cannot hold a year or a month alone. They get the first day of it,
    # which keeps the year and the month, and the dates stay filled so that the migration can be applied again.
    # Full dates are left as is, so running it twice changes nothing.
    ExportProjectDetails = apps.get_model("exports", "ExportProjectDetails")
    # Checks the foreign keys right away: pending checks would forbid altering the table later in the same transaction
    schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    for field in ("start_date", "end_date"):
        for pattern, suffix in PARTIAL_DATE_SUFFIXES.items():
            ExportProjectDetails.objects.filter(**{f"{field}__regex": pattern}).update(**{field: Concat(F(field), Value(suffix))})
    schema_editor.execute("SET CONSTRAINTS ALL DEFERRED")


def fill_missing_dates(apps, schema_editor):
    # Dates were optional before: missing ones become empty strings so that the columns can be made required.
    # The base manager also covers the soft deleted rows, which the required columns apply to as well.
    ExportProjectDetails = apps.get_model("exports", "ExportProjectDetails")
    schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    for field in ("start_date", "end_date"):
        ExportProjectDetails._base_manager.filter(**{f"{field}__isnull": True}).update(**{field: ""})
    schema_editor.execute("SET CONSTRAINTS ALL DEFERRED")


def clear_empty_dates(apps, schema_editor):
    # Rollback only: the former date columns cannot hold empty strings, they get back to null
    ExportProjectDetails = apps.get_model("exports", "ExportProjectDetails")
    schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    for field in ("start_date", "end_date"):
        ExportProjectDetails._base_manager.filter(**{field: ""}).update(**{field: None})
    schema_editor.execute("SET CONSTRAINTS ALL DEFERRED")


class Migration(migrations.Migration):

    dependencies = [
        ('exports', '0022_export_purpose'),
    ]

    operations = [
        migrations.AlterField(
            model_name='export',
            name='purpose',
            field=models.CharField(choices=[('care_support', 'Appui au soin'), ('activity_management', "Pilotage de l'activité"), ('internal_research', 'Recherche interne')], max_length=30, null=True),
        ),
        migrations.AlterField(
            model_name='exportprojectdetails',
            name='title',
            field=models.CharField(help_text='Project title, acronym or identifier', max_length=255, validators=[django.core.validators.MinLengthValidator(3)]),
        ),
        migrations.AlterField(
            model_name='exportprojectdetails',
            name='project_leader',
            field=models.CharField(help_text='Free text name of the person leading the project. Not necessarily the user who runs the export (see Export.owner)', max_length=255, validators=[django.core.validators.MinLengthValidator(3)]),
        ),
        # The date columns become text columns, still optional until the missing dates are filled
        migrations.AlterField(
            model_name='exportprojectdetails',
            name='start_date',
            field=models.CharField(help_text='Partial ISO date: YYYY, YYYY-MM or YYYY-MM-DD', max_length=10, null=True),
        ),
        migrations.AlterField(
            model_name='exportprojectdetails',
            name='end_date',
            field=models.CharField(help_text='Partial ISO date: YYYY, YYYY-MM or YYYY-MM-DD', max_length=10, null=True),
        ),
        migrations.RunPython(fill_missing_dates, reverse_code=clear_empty_dates),
        migrations.AlterField(
            model_name='exportprojectdetails',
            name='start_date',
            field=models.CharField(help_text='Partial ISO date: YYYY, YYYY-MM or YYYY-MM-DD', max_length=10),
        ),
        migrations.AlterField(
            model_name='exportprojectdetails',
            name='end_date',
            field=models.CharField(help_text='Partial ISO date: YYYY, YYYY-MM or YYYY-MM-DD', max_length=10),
        ),
        # After the date columns: on rollback, the partial dates are completed before going back to date columns
        migrations.RunPython(migrations.RunPython.noop, reverse_code=complete_partial_dates),
        migrations.AddField(
            model_name='exportprojectdetails',
            name='description',
            field=models.TextField(default='', help_text='Description of the research, required while the protocol cannot be uploaded'),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='exportprojectdetails',
            name='execution_condition',
            field=models.CharField(choices=[('research_project', 'Projet de recherche'), ('clinical_research_support', 'Appui à un projet de recherche clinique'), ('science_thesis', 'Thèse de sciences'), ('resident_thesis', "Thèse d'interne"), ('des_dissertation', 'Mémoire DES'), ('master_dissertation', 'Mémoire M2'), ('midwife_dissertation', 'Mémoire sage-femme'), ('other', 'Autre')], default='', max_length=50),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name='exportprojectdetails',
            name='execution_condition_details',
            field=models.CharField(help_text="Free text details, given only with the 'clinical_research_support' and 'other' execution conditions", max_length=255, null=True),
        ),
    ]
