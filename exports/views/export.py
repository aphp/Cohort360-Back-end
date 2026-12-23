import json
import logging

from django.db import transaction
from django.db.models import Q
from django.db.models.expressions import Subquery, OuterRef
from django.http.response import HttpResponse
from django_filters import rest_framework as filters, OrderingFilter
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, OpenApiParameter, OpenApiResponse, PolymorphicProxySerializer, inline_serializer
from requests.exceptions import RequestException
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response

from admin_cohort.auth.auth_class import Authentication
from admin_cohort.tools import join_qs
from admin_cohort.tools.cache import cache_response
from admin_cohort.tools.csv_response import build_csv_response
from admin_cohort.tools.request_log_mixin import RequestLogMixin
from admin_cohort.types import JobStatus
from cohort.models import CohortResult
from exports.authentication import ExportDownloadTokenAuthentication
from exports.exceptions import FilesNoLongerAvailable, BadRequestError, StorageProviderException, HdfsServerUnreachable
from exports.models import Export, ExportTable
from exports.permissions import (
    ExportDownloadTokenPermission,
    ExportLogsPermission,
    ExportPermission,
    ExtractExportPurposesPermission,
    RetryExportPermission,
)
from exports.serializers import (
    ExportSerializer,
    ExportsListSerializer,
    ExportCreateSerializer,
    ExportPurposePrefillSerializer,
    ExportPurposesExtractionQuerySerializer,
)
from exports.services.export import export_service
from exports.services.export_download_token import ExportDownloadToken
from exports.services.export_purposes_extraction import COLUMNS, export_purposes_extraction_service
from exports.views import ExportsBaseViewSet

logger = logging.getLogger(__name__)

IMPERSONATION_READ_ONLY_RESPONSE = OpenApiResponse(
    response=inline_serializer("ImpersonationReadOnlyResponse", {"code": serializers.CharField(required=False), "detail": serializers.CharField()}),
    description="Missing right, or impersonation in progress (`impersonation_read_only` code)",
)


class ExportFilter(filters.FilterSet):
    def multi_value_filter(self, queryset, field, value: str):
        if value:
            sub_values = [val.strip() for val in value.split(",")]
            return queryset.filter(join_qs([Q(**{field: v}) for v in sub_values]))
        return queryset

    def owner_filter(self, queryset, field, value: str):
        if value:
            search_fields = ["username", "firstname", "lastname"]
            return queryset.filter(join_qs([Q(**{f"{field}__{f}__icontains": value}) for f in search_fields]))
        return queryset

    output_format = filters.CharFilter(method="multi_value_filter", field_name="output_format")
    status = filters.CharFilter(method="multi_value_filter", field_name="request_job_status")
    owner = filters.CharFilter(method="owner_filter", field_name="owner")
    motivation = filters.CharFilter(field_name="motivation", lookup_expr="icontains")
    ordering = OrderingFilter(
        fields=("created_at", "modified_at", "output_format", ("request_job_status", "status"), "patients_count", ("owner__firstname", "owner"))
    )

    class Meta:
        model = Export
        fields = ("motivation", "output_format", "status", "owner")


class ExportViewSet(RequestLogMixin, ExportsBaseViewSet):
    export_table_subquery = ExportTable.objects.filter(export_id=OuterRef("uuid"), cohort_result_source__isnull=False).values(
        "cohort_result_source__name", "cohort_result_source__group_id", "cohort_result_source__dated_measure__measure"
    )[:1]
    queryset = Export.objects.prefetch_related("export_tables__cohort_result_source__dated_measure").annotate(
        cohort_name=Subquery(export_table_subquery.values("cohort_result_source__name")),
        cohort_id=Subquery(export_table_subquery.values("cohort_result_source__group_id")),
        patients_count=Subquery(export_table_subquery.values("cohort_result_source__dated_measure__measure")),
    )
    serializer_class = ExportSerializer
    permission_classes = [ExportPermission]
    authentication_classes = [ExportDownloadTokenAuthentication, Authentication]
    swagger_tags = ["Exports"]
    filterset_class = ExportFilter
    http_method_names = ["get", "post"]
    logging_methods = ["POST"]
    search_fields = (
        "owner__username",
        "owner__firstname",
        "owner__lastname",
        "motivation",
        "request_job_status",
        "output_format",
        "target_name",
        "datalab__name",
        "cohort_name",
        "cohort_id",
    )

    def get_permissions(self):
        if self.action == self.retry.__name__ or self.action == self.relaunch.__name__:
            return [RetryExportPermission()]
        if self.action == self.logs.__name__:
            return [ExportLogsPermission()]
        if self.action == self.purposes_extraction.__name__:
            return [ExtractExportPurposesPermission()]
        if self.action == self.download_token.__name__:
            return [ExportDownloadTokenPermission()]
        return super().get_permissions()

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        # an export download token only opens the download of the export it was created for
        if isinstance(request.auth, ExportDownloadToken):
            if self.action != self.download.__name__ or request.auth.export_uuid != str(kwargs.get("uuid")):
                raise PermissionDenied("Export download token not valid for this request")

    def should_log(self, request, response):
        return super().should_log(request, response) or self.action in (self.download.__name__, self.purposes_extraction.__name__)

    @extend_schema(
        parameters=[OpenApiParameter("return_full_objects", OpenApiTypes.BOOL)],
        responses={
            status.HTTP_200_OK: PolymorphicProxySerializer(
                component_name="", many=True, resource_type_field_name=None, serializers=[ExportSerializer, ExportsListSerializer]
            )
        },
    )
    @cache_response()
    def list(self, request, *args, **kwargs):
        q = self.filter_queryset(self.queryset)
        page = self.paginate_queryset(q)
        return_full_objects = json.loads(request.query_params.get("return_full_objects", "false"))
        serializer = ExportsListSerializer
        if return_full_objects:
            serializer = ExportSerializer
        if page:
            serializer = serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(
        request=ExportCreateSerializer,
        responses={status.HTTP_201_CREATED: ExportSerializer, status.HTTP_403_FORBIDDEN: IMPERSONATION_READ_ONLY_RESPONSE},
    )
    @transaction.atomic
    def create(self, request, *args, **kwargs):
        """
        Create an export. With the 'internal_research' purpose, the research project (project_details) is required.
        """
        try:
            export_service.validate_export_data(data=request.data, owner=request.user)
        except ValidationError as ve:
            # client input error (400): not worth an ERROR log (and a mail to admins)
            logger.warning(f"Export creation: Bad request - {ve}")
            return Response(data=ve.detail, status=status.HTTP_400_BAD_REQUEST)
        tables = request.data.pop("export_tables", [])
        response = super().create(request, *args, **kwargs)
        try:
            transaction.on_commit(
                lambda: export_service.proceed_with_export(export=response.data.serializer.instance, tables=tables, http_request=request)
            )
        except ValidationError as ve:
            return Response(data=ve.detail, status=status.HTTP_400_BAD_REQUEST)
        return response

    @staticmethod
    def _download_error_response(error: Exception, export_uuid) -> Response:
        if isinstance(error, (BadRequestError, FilesNoLongerAvailable)):
            return Response(data=f"Error downloading files: {error}", status=status.HTTP_400_BAD_REQUEST)
        if isinstance(error, HdfsServerUnreachable):
            logger.exception(f"Export[{export_uuid}] Storage provider unreachable: {error}")
            return Response(data="Storage provider unreachable", status=status.HTTP_503_SERVICE_UNAVAILABLE)
        logger.exception(f"Export[{export_uuid}] Storage provider error: {error}")
        return Response(data="Storage provider error", status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @extend_schema(
        request=None,
        responses={
            status.HTTP_200_OK: inline_serializer("ExportDownloadTokenResponse", {"token": serializers.CharField()}),
            status.HTTP_403_FORBIDDEN: IMPERSONATION_READ_ONLY_RESPONSE,
        },
    )
    @action(detail=True, methods=["post"], url_path="download-token")
    def download_token(self, request, *args, **kwargs):
        try:
            token = export_service.create_export_download_token(user=request.user, export=self.get_object())
        except (BadRequestError, FilesNoLongerAvailable, HdfsServerUnreachable, StorageProviderException) as e:
            return self._download_error_response(error=e, export_uuid=kwargs.get("uuid"))
        return Response(data={"token": token}, status=status.HTTP_200_OK)

    @extend_schema(
        parameters=[OpenApiParameter("token", OpenApiTypes.STR, description="Export download token, replaces the Bearer")],
        responses={
            (status.HTTP_200_OK, "application/zip"): OpenApiTypes.BINARY,
            status.HTTP_403_FORBIDDEN: IMPERSONATION_READ_ONLY_RESPONSE,
        },
    )
    @action(detail=True, methods=["get"], url_path="download")
    def download(self, request, *args, **kwargs):
        try:
            return export_service.download(export=self.get_object())
        except (BadRequestError, FilesNoLongerAvailable, HdfsServerUnreachable, StorageProviderException) as e:
            return self._download_error_response(error=e, export_uuid=kwargs.get("uuid"))

    @extend_schema(
        parameters=[OpenApiParameter("cohort", OpenApiTypes.UUID, required=True, description="Cohort to export, owned by the user")],
        responses={status.HTTP_200_OK: ExportPurposePrefillSerializer, status.HTTP_204_NO_CONTENT: None, status.HTTP_404_NOT_FOUND: None},
    )
    @action(detail=False, methods=["get"], url_path="prefill-purpose")
    def prefill_purpose(self, request, *args, **kwargs):
        """
        Purpose and research project to prefill the export form with, taken from the user's latest export having a purpose:
        of this cohort (or of its parent or sub cohorts), or failing that of a cohort of the same request.
        204 when there is no such export, 404 when the cohort is not found among the user's cohorts.
        """
        cohort = get_object_or_404(CohortResult, pk=request.query_params.get("cohort"), owner=request.user)
        reference_export = export_service.get_prefill_reference_export(cohort=cohort, user=request.user)
        if reference_export is None:
            return Response(status=status.HTTP_204_NO_CONTENT)
        return Response(data=ExportPurposePrefillSerializer(reference_export).data, status=status.HTTP_200_OK)

    @extend_schema(
        parameters=[ExportPurposesExtractionQuerySerializer],
        responses={(status.HTTP_200_OK, "text/csv"): OpenApiTypes.BINARY, status.HTTP_204_NO_CONTENT: None},
    )
    @action(detail=False, methods=["get"], url_path="purposes-extraction")
    def purposes_extraction(self, request, *args, **kwargs):
        """
        Extract the purposes and projects declared on CSV and XLSX exports, for all users, as a CSV file.
        Requires the right to extract export purposes (right_extract_export_purposes) or full admin rights.
        204 when no export matches.
        """
        query = ExportPurposesExtractionQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        exports = export_purposes_extraction_service.get_exports(**query.validated_data)
        if not exports.exists():
            return Response(status=status.HTTP_204_NO_CONTENT)
        return build_csv_response(
            columns=COLUMNS,
            rows=export_purposes_extraction_service.build_rows(exports=exports),
            filename=export_purposes_extraction_service.get_filename(),
        )

    @extend_schema(responses={status.HTTP_200_OK: OpenApiTypes.STR, status.HTTP_403_FORBIDDEN: IMPERSONATION_READ_ONLY_RESPONSE})
    @action(detail=True, methods=["post"], url_path="retry")
    def retry(self, request, *args, **kwargs):
        export = self.get_object()
        try:
            export_service.retry(export=export)
        except BadRequestError as e:
            return Response(data=str(e), status=status.HTTP_400_BAD_REQUEST)
        return Response(data=f"The export `{export.uuid}` has been relaunched", status=status.HTTP_200_OK)

    @extend_schema(responses={status.HTTP_201_CREATED: ExportSerializer, status.HTTP_403_FORBIDDEN: IMPERSONATION_READ_ONLY_RESPONSE})
    @action(detail=True, methods=["post"], url_path="relaunch")
    @transaction.atomic
    def relaunch(self, request, *args, **kwargs):
        """
        Copy an existing export and create a new one with the same configuration
        """
        original_export = self.get_object()
        # Build export data from the original export
        export_data = {
            "motivation": original_export.motivation,
            "purpose": original_export.purpose,
            "nominative": original_export.nominative,
            "shift_dates": original_export.shift_dates,
            "output_format": original_export.output_format,
            "group_tables": original_export.group_tables,
        }
        if original_export.datalab:
            export_data["datalab"] = original_export.datalab.pk
        project_details = getattr(original_export, "project_details", None)
        if project_details:
            # Each export owns its details: the serializer creates a copy for the new export
            export_data["project_details"] = {
                "title": project_details.title,
                "project_leader": project_details.project_leader,
                "start_date": project_details.start_date,
                "end_date": project_details.end_date,
            }

        # Build export_tables data from original export tables
        tables = []
        for table in original_export.export_tables.all():
            table_data = {
                "table_name": table.name,
                "respect_table_relationships": table.respect_table_relationships,
            }
            if table.cohort_result_source:
                table_data["cohort_result_source"] = str(table.cohort_result_source.uuid)
            if table.fhir_filter:
                table_data["fhir_filter"] = str(table.fhir_filter.uuid)
            if table.columns:
                table_data["columns"] = table.columns
            else:
                table_data["columns"] = None
            if table.pivot_merge:
                table_data["pivot_merge"] = table.pivot_merge
            if table.pivot_merge_columns:
                table_data["pivot_merge_columns"] = table.pivot_merge_columns
            if table.pivot_merge_ids:
                table_data["pivot_merge_ids"] = table.pivot_merge_ids

            tables.append(table_data)

        export_data["export_tables"] = tables
        # Remove export_tables from data before creating Export model
        tables_to_create = export_data.pop("export_tables", [])

        # Create serializer and save
        serializer = ExportSerializer(data=export_data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        serializer.save(owner=original_export.owner)
        # Proceed with export processing asynchronously
        try:
            transaction.on_commit(
                lambda: export_service.proceed_with_export(export=serializer.instance, tables=tables_to_create, http_request=request)
            )
        except ValidationError as ve:
            return Response(data=ve.detail, status=status.HTTP_400_BAD_REQUEST)

        return Response(data=serializer.data, status=status.HTTP_201_CREATED)

    @extend_schema(responses={(status.HTTP_200_OK, "application/json"): OpenApiTypes.BINARY})
    @action(detail=True, methods=["get"], url_path="logs")
    def logs(self, request, *args, **kwargs):
        export = self.get_object()
        if export.request_job_status == JobStatus.finished:
            return Response(data="No logs available. The target export has finished successfully", status=status.HTTP_200_OK)
        if not export.request_job_id:
            return Response(data="No logs available. No job was launched for the target export", status=status.HTTP_400_BAD_REQUEST)
        try:
            logs_data = export_service.get_execution_logs(export=export)
            response = HttpResponse(json.dumps(logs_data, indent=4), content_type="application/json", status=status.HTTP_200_OK)
            response["Content-Disposition"] = f'attachment; filename="logs_export_{export.target_name}.json"'
            return response
        except TimeoutError:
            return Response(data="Timeout while fetching logs. Please try again later.", status=status.HTTP_408_REQUEST_TIMEOUT)
        except RequestException as e:
            return Response(data=f"Error fetching logs: {e}", status=status.HTTP_500_INTERNAL_SERVER_ERROR)
