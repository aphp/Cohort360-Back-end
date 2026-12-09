import re
from datetime import datetime

from rest_framework import serializers

from cohort.models import CohortResult
from exports.apps import ExportsConfig
from exports.enums import EXECUTION_CONDITIONS_WITH_DETAILS, ExportPurpose
from exports.models import Datalab, InfrastructureProvider, ExportTable, ExportResultStat, Export, ExportProjectDetails


class ExportsCohortResultSerializer(serializers.ModelSerializer):
    class Meta:
        model = CohortResult
        fields = ["uuid", "owner", "name"]


class InfrastructureProviderSerializer(serializers.ModelSerializer):
    class Meta:
        model = InfrastructureProvider
        exclude = ["created_at", "modified_at", "deleted", "deleted_by_cascade"]


class DatalabSerializer(serializers.ModelSerializer):
    infrastructure_provider = serializers.PrimaryKeyRelatedField(queryset=InfrastructureProvider.objects.all())

    class Meta:
        model = Datalab
        exclude = ["modified_at", "deleted", "deleted_by_cascade"]

    def to_representation(self, instance):
        res = super().to_representation(instance)
        res["infrastructure_provider"] = {"uuid": instance.infrastructure_provider_id, "name": instance.infrastructure_provider.name}
        return res


class ExportResultStatSerializer(serializers.ModelSerializer):
    export_target = serializers.CharField(read_only=True, source="export.target_name")

    class Meta:
        model = ExportResultStat
        fields = "__all__"


class ExportTableSerializer(serializers.ModelSerializer):
    class Meta:
        model = ExportTable
        fields = [
            "name",
            "respect_table_relationships",
            "fhir_filter",
            "cohort_result_source",
            "pivot_merge",
            "pivot_merge_columns",
            "pivot_merge_ids",
        ]


# Partial ISO date formats, by length of the value
PARTIAL_DATE_FORMATS = {4: "%Y", 7: "%Y-%m", 10: "%Y-%m-%d"}
# ASCII digits only: strptime alone would accept a space before a day or month ("2026-12- 8") and non ASCII digits
PARTIAL_DATE_PATTERN = re.compile(r"\d{4}(-\d{2}){0,2}", re.ASCII)


class PartialDateField(serializers.CharField):
    """
    Date known to the year, month or day (YYYY, YYYY-MM or YYYY-MM-DD), stored as entered
    """

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        try:
            if not PARTIAL_DATE_PATTERN.fullmatch(value):
                raise ValueError
            datetime.strptime(value, PARTIAL_DATE_FORMATS[len(value)])
        except ValueError:
            raise serializers.ValidationError("Expected an existing date as YYYY, YYYY-MM or YYYY-MM-DD")
        return value


class ExportProjectDetailsSerializer(serializers.ModelSerializer):
    start_date = PartialDateField()
    end_date = PartialDateField()
    execution_condition_details = serializers.CharField(max_length=255, required=False, allow_null=True, allow_blank=True)

    class Meta:
        model = ExportProjectDetails
        fields = ["title", "project_leader", "start_date", "end_date", "description", "execution_condition", "execution_condition_details"]

    def validate(self, attrs):
        # Compare at the precision of the less precise date: 2026-03 to 2026 is valid, 2026-03 to 2025 is not
        start_date, end_date = attrs["start_date"], attrs["end_date"]
        precision = min(len(start_date), len(end_date))
        if end_date[:precision] < start_date[:precision]:
            raise serializers.ValidationError("The end date must not be earlier than the start date")
        # Details are required with some execution conditions, and only allowed with them
        condition = attrs["execution_condition"]
        # Empty details, as a form sends for an empty field, count as no details
        details = attrs.get("execution_condition_details") or None
        needs_details = condition in EXECUTION_CONDITIONS_WITH_DETAILS
        if needs_details and details is None:
            raise serializers.ValidationError(f"Execution condition details are required with the '{condition}' condition")
        if details is not None and not needs_details:
            raise serializers.ValidationError(f"Execution condition details are not allowed with the '{condition}' condition")
        attrs["execution_condition_details"] = details
        return attrs


class ExportSerializer(serializers.ModelSerializer):
    export_tables = ExportTableSerializer(many=True, required=False)
    project_details = ExportProjectDetailsSerializer(required=False, allow_null=True)

    class Meta:
        model = Export
        read_only_fields = ["uuid", "request_job_id", "request_job_status", "request_job_fail_msg"]
        fields = read_only_fields + [
            "owner",
            "output_format",
            "datalab",
            "nominative",
            "target_name",
            "target_location",
            "shift_dates",
            "group_tables",
            "export_tables",
            "motivation",
            "purpose",
            "project_details",
        ]

    def validate(self, attrs):
        is_internal_research = attrs.get("purpose") == ExportPurpose.INTERNAL_RESEARCH.value
        has_details = attrs.get("project_details") is not None
        if is_internal_research and not has_details:
            raise serializers.ValidationError("Project details are required for an internal research export")
        if has_details and not is_internal_research:
            raise serializers.ValidationError("Project details are only allowed for an internal research export")
        return attrs

    def create(self, validated_data):
        details = validated_data.pop("project_details", None)
        export = super().create(validated_data)
        if details is not None:
            ExportProjectDetails.objects.create(export=export, **details)
        return export


class ExportPurposePrefillSerializer(serializers.ModelSerializer):
    project_details = ExportProjectDetailsSerializer(read_only=True, allow_null=True)

    class Meta:
        model = Export
        fields = ["purpose", "project_details"]


class ExportPurposesExtractionQuerySerializer(serializers.Serializer):
    EXTRACTABLE_OUTPUT_FORMATS = (ExportsConfig.ExportTypes.CSV.value, ExportsConfig.ExportTypes.XLSX.value)

    output_format = serializers.CharField(help_text="Comma separated list of output formats among csv and xlsx, as for the exports list")
    start_date = serializers.DateField(required=False, help_text="Inclusive")
    end_date = serializers.DateField(required=False, help_text="Inclusive")

    def validate_output_format(self, value):
        output_formats = {f.strip() for f in value.split(",") if f.strip()}
        if not output_formats or not output_formats.issubset(self.EXTRACTABLE_OUTPUT_FORMATS):
            raise serializers.ValidationError(f"Output formats must be among {', '.join(self.EXTRACTABLE_OUTPUT_FORMATS)}")
        return sorted(output_formats)

    def validate(self, attrs):
        start_date, end_date = attrs.get("start_date"), attrs.get("end_date")
        if start_date and end_date and end_date < start_date:
            raise serializers.ValidationError("The end date must not be earlier than the start date")
        return attrs


class ExportTableSerializerCreate(serializers.ModelSerializer):
    table_name = serializers.CharField()
    columns = serializers.ListField(child=serializers.CharField())

    class Meta:
        model = ExportTable
        fields = [
            "table_name",
            "columns",
            "cohort_result_source",
            "fhir_filter",
            "respect_table_relationships",
            "pivot_merge",
            "pivot_merge_columns",
            "pivot_merge_ids",
        ]


class ExportCreateSerializer(serializers.ModelSerializer):
    export_tables = ExportTableSerializerCreate(many=True)
    project_details = ExportProjectDetailsSerializer(required=False, allow_null=True)

    class Meta:
        model = Export
        fields = [
            "motivation",
            "purpose",
            "project_details",
            "output_format",
            "datalab",
            "nominative",
            "shift_dates",
            "group_tables",
            "export_tables",
        ]


class ExportsListSerializer(serializers.ModelSerializer):
    owner = serializers.SlugRelatedField(read_only=True, slug_field="display_name")
    cohort_id = serializers.CharField(read_only=True)
    cohort_name = serializers.CharField(read_only=True)
    patients_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = Export
        fields = [
            "uuid",
            "owner",
            "output_format",
            "motivation",
            "cohort_id",
            "cohort_name",
            "patients_count",
            "created_at",
            "modified_at",
            "files_generated_at",
            "request_job_status",
            "target_datalab",
            "target_name",
        ]
