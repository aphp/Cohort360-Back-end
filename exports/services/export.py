import logging
from typing import List, Optional
from urllib.parse import quote_plus

from django.db.models import Q
from django.http import StreamingHttpResponse
from requests.exceptions import RequestException
from rest_framework.exceptions import ValidationError

from admin_cohort.models import User
from admin_cohort.types import JobStatus
from cohort.models import CohortResult, FhirFilter
from cohort.services.cohort_result import cohort_service
from exports.exceptions import BadRequestError
from exports.models import ExportTable, Export
from exports.services.export_download_token import create_export_download_token
from exports.services.export_operators import ExportDownloader, ExportManager
from exports.tasks import launch_export_task, get_logs

logger = logging.getLogger(__name__)


def get_encoded_doc_ref_filter() -> str:
    filter_values = {"type:not": "https://terminology.eds.aphp.fr/aphp-orbis-document-textuel-hospitalier|doc-impor", "contenttype": "text/plain"}
    return "&".join([f"{key}={quote_plus(val)}" for key, val in filter_values.items()])


EXCLUDED_TABLES = ("imaging_series", "questionnaire__item", "questionnaireresponse__item", "questionnaireresponse__item__answer")

TABLES_REQUIRING_SUB_COHORTS = ("note",)

RESOURCE_FILTERS = {TABLES_REQUIRING_SUB_COHORTS[0]: ("DocumentReference", get_encoded_doc_ref_filter())}


class ExportService:
    @staticmethod
    def validate_export_data(data: dict, **kwargs) -> None:
        try:
            ExportManager().validate(export_data=data, **kwargs)
        except Exception as e:
            raise ValidationError(f"Invalid export data: {e}")

    def proceed_with_export(self, export: Export, tables: List[dict], **kwargs) -> None:
        logger.info(
            "Export[%s]: "
            "target_name=%s, "
            "target_location=%s, "
            "owner=%s, "
            "datalab=%s, "
            "group_tables=%s, "
            "output_format=%s, "
            "request_job_id=%s, "
            "pk=%s. "
            "Creating tables...",
            export.uuid,
            export.target_name,
            export.target_location,
            export.owner,
            export.datalab,
            export.group_tables,
            export.output_format,
            export.request_job_id,
            export.pk,
        )
        requires_cohort_subsets = self.create_tables(export, tables, **kwargs)
        logger.info(f"Export[{export.uuid}]: tables created. Required cohort subsets ? {requires_cohort_subsets}")
        if not requires_cohort_subsets:
            logger.info(f"Export[{export.uuid}]: launch_export_task.delay() START")
            launch_export_task.delay(export.pk)

    @staticmethod
    def force_generate_fhir_filter(export: Export, table_name: str) -> str:
        resource, _filter = RESOURCE_FILTERS[table_name]
        return str(
            FhirFilter.objects.create(
                auto_generated=True,
                fhir_resource=resource,
                filter=_filter,
                name=f"{str(export.uuid)[:8]}_{table_name}_(auto generated)",
                owner=export.owner,
            ).uuid
        )

    def create_tables(self, export: Export, tables: List[dict], **kwargs) -> bool:
        requires_cohort_subsets = False
        for table in tables:
            fhir_filter_id = table.get("fhir_filter")
            cohort_source_id = table.get("cohort_result_source")
            cohort_source = cohort_source_id and CohortResult.objects.get(pk=cohort_source_id) or None
            table_name = table.get("table_name")
            if fhir_filter_id and cohort_source is None:
                raise ValidationError("A FHIR filter was provided but not a cohort source to filter")
            if cohort_source and table_name in TABLES_REQUIRING_SUB_COHORTS and not fhir_filter_id:
                fhir_filter_id = self.force_generate_fhir_filter(export=export, table_name=table_name)
                logger.info(
                    "Export[%s]: auto-generated FHIR filter id=%s for table=%s",
                    export.uuid,
                    fhir_filter_id,
                    table_name,
                )

            if cohort_source and fhir_filter_id and table_name not in EXCLUDED_TABLES:
                requires_cohort_subsets = True
                logger.info(
                    "Export[%s]: creating cohort subset for table=%s (source_cohort_id=%s, fhir_filter_id=%s)",
                    export.uuid,
                    table_name,
                    cohort_source_id,
                    fhir_filter_id,
                )
                if not isinstance(table_name, str) or not table_name or not fhir_filter_id:
                    raise ValidationError("table_name and fhir_filter_id are required for cohort subset")
                cohort_subset = cohort_service.create_cohort_subset(
                    request=kwargs.get("http_request"),
                    owner_id=export.owner_id,
                    table_name=table_name,
                    fhir_filter_id=fhir_filter_id,
                    source_cohort=cohort_source,
                )

                subset_id = cohort_subset.pk if cohort_subset else None
                group_id = cohort_subset.group_id if cohort_subset else None
                logger.info(
                    "Export[%s]: cohort subset created for table=%s (subset_id='%s', group_id='%s')",
                    export.uuid,
                    table_name,
                    subset_id,
                    group_id,
                )

            else:
                cohort_subset = None

            t = ExportTable.objects.create(
                export=export,
                name=table_name or "",
                fhir_filter_id=fhir_filter_id,
                cohort_result_source=cohort_source,
                cohort_result_subset=cohort_subset,
                columns=table.get("columns"),
                pivot_merge=bool(table.get("pivot_merge")),
                pivot_merge_columns=table.get("pivot_merge_columns"),
                pivot_merge_ids=table.get("pivot_merge_ids"),
            )
            logger.info(f"Export[{export.uuid}]: table `{t.name}` created")
        return requires_cohort_subsets

    @staticmethod
    def check_all_cohort_subsets_created(export: Export):
        logger.info(f"Export[{export.uuid}]: Checking if all cohort subsets were created...")
        if export.request_job_status == JobStatus.failed:
            logger.info(f"Export[{export.uuid}]: export has already been marked failed")
            return
        for table in export.export_tables.filter(cohort_result_subset__isnull=False):
            subset = table.cohort_result_subset
            if subset is None:
                continue
            cohort_subset_status = subset.request_job_status
            if cohort_subset_status == JobStatus.failed:
                # same "[service - step]" format as the exporters app, which this app must not depend on (opt-in app)
                failure_reason = f"[Query Executor - création de la sous-cohorte] Cohort subset `{subset.pk}` for table `{table.name}` has failed"
                if subset.request_job_fail_msg:
                    failure_reason = f"{failure_reason}: {subset.request_job_fail_msg}"
                logger.info(f"Export[{export.uuid}]: Aborting export - {failure_reason}")
                ExportManager().mark_as_failed(export=export, reason=failure_reason)
                return
            elif cohort_subset_status != JobStatus.finished:
                logger.info(f"Export[{export.uuid}]: waiting for cohort subsets to finish before launching export")
                return
            # An empty subset would make the data-exporter fail with `CohortNotExist`: abort before launching it
            if subset.dated_measure is not None and subset.dated_measure.measure == 0:
                failure_reason = (
                    "[Query Executor - création de la sous-cohorte] "
                    f"Aucune donnée à exporter pour la table `{table.name}` : la cohorte filtrée est vide"
                )
                logger.info(f"Export[{export.uuid}]: Aborting export - {failure_reason}")
                ExportManager().mark_as_failed(export=export, reason=failure_reason)
                return
        logger.info(f"Export[{export.uuid}]: all cohort subsets were successfully created. Launching export.")
        launch_export_task.delay(export.pk)

    @staticmethod
    def download(export: Export) -> StreamingHttpResponse:
        return ExportDownloader().download(export=export)

    @staticmethod
    def create_export_download_token(user: User, export: Export) -> str:
        ExportDownloader().check_downloadable(export=export)
        return create_export_download_token(user=user, export=export)

    @staticmethod
    def retry(export: Export):
        if (
            export.export_tables.filter(cohort_result_subset__isnull=False)
            .exclude(cohort_result_subset__request_job_status=JobStatus.finished)
            .exists()
        ):
            raise BadRequestError("Some cohort subsets are not finished, relaunch the export instead")
        export.request_job_status = JobStatus.new
        export.retried = True
        export.request_job_fail_msg = ""
        export.request_job_duration = ""
        export.clean_datetime = None
        export.is_user_notified = False
        export.save()
        launch_export_task.delay(export.pk)

    @staticmethod
    def get_execution_logs(export: Export, timeout: int = 30):
        try:
            result = get_logs.s(export_id=export.uuid).apply_async()
            return result.get(timeout=timeout)
        except (RequestException, TimeoutError) as e:
            logger.error(f"Export[{export.uuid}] Failed to retrieve logs: {e}")
            raise e

    @staticmethod
    def get_prefill_reference_export(cohort: CohortResult, user: User) -> Optional[Export]:
        """
        Return the export used to prefill the form: the user's latest export of this cohort
        or, failing that, of the same request. Exports without a purpose are ignored.
        """
        exports = Export.objects.filter(owner=user, purpose__isnull=False).order_by("-created_at")
        root_cohort = cohort.parent_cohort or cohort
        same_cohort = CohortResult.objects.filter(Q(pk=root_cohort.pk) | Q(parent_cohort=root_cohort))
        reference_export = exports.filter(export_tables__cohort_result_source__in=same_cohort).first()
        if reference_export is None and cohort.request_query_snapshot:
            same_request = CohortResult.objects.filter(request_query_snapshot__request=cohort.request_query_snapshot.request)
            reference_export = exports.filter(export_tables__cohort_result_source__in=same_request).first()
        return reference_export


export_service = ExportService()
