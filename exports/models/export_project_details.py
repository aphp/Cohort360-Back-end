from django.core.validators import MinLengthValidator
from django.db import models
from django.db.models import CASCADE

from exports.enums import ExecutionCondition
from exports.models import ExportsBaseModel, Export


class ExportProjectDetails(ExportsBaseModel):
    """
    Research project behind an export, filled in by the user when the export purpose is internal research
    (and only then). Lets the data warehouse know in which frame its data is exported and list the research
    projects carried out with it, through the export purposes extraction.
    """

    export = models.OneToOneField(to=Export, related_name="project_details", on_delete=CASCADE)
    # Minimum lengths are checked by the API after trimming the leading and trailing spaces
    title = models.CharField(null=False, max_length=255, validators=[MinLengthValidator(3)], help_text="Project title, acronym or identifier")
    project_leader = models.CharField(
        null=False,
        max_length=255,
        validators=[MinLengthValidator(3)],
        help_text="Free text name of the person leading the project. Not necessarily the user who runs the export (see Export.owner)",
    )
    start_date = models.CharField(max_length=10, help_text="Partial ISO date: YYYY, YYYY-MM or YYYY-MM-DD")
    end_date = models.CharField(max_length=10, help_text="Partial ISO date: YYYY, YYYY-MM or YYYY-MM-DD")
    description = models.TextField(help_text="Description of the research, required while the protocol cannot be uploaded")
    execution_condition = models.CharField(choices=ExecutionCondition.choices, max_length=50)
    execution_condition_details = models.CharField(
        max_length=255, null=True, help_text="Free text details, given only with the 'clinical_research_support' and 'other' execution conditions"
    )

    class Meta:
        db_table = "export_project_details"
