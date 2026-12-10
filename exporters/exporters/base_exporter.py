import logging
import time
from contextlib import contextmanager
from typing import Any, Iterator, List

from django.utils import timezone
from requests import RequestException

from admin_cohort.models import User
from admin_cohort.services.prometheus_metrics import EXPORTS_TOTAL
from admin_cohort.types import JobStatus
from exporters.apis.base import BaseAPI
from exporters.apis.export_api import ExportAPI
from exporters.apis.hadoop_api import HadoopAPI
from exporters.enums import APIJobType, ExportThirdPartyStep, LOST_JOB_STATUSES, status_mapper
from exporters.exceptions import ExportThirdPartyError
from exporters.job_logs import JobLogs
from exports.emails import check_email_address
from exports.models import Export, ExportTable
from exports.services.rights_checker import rights_checker
from exporters.tasks import notify_export_received, notify_export_succeeded, notify_export_failed

logger = logging.getLogger(__name__)

TABLE_FILTERS = {"Patient": [{"tableName": "patient__identifier", "expression": "system= 'https://aphp.fr/meta/Patient/ipp' and use= 'official'"}]}


class BaseExporter:
    def __init__(self):
        self.export_api = ExportAPI()
        self.hadoop_api = HadoopAPI()
        self.type = None
        self.target_location = None

    def validate(self, export_data: dict, **kwargs) -> None:
        owner = kwargs["owner"]
        check_email_address(owner.email)
        self.check_user_rights(export_data=export_data, **kwargs)
        export_data["request_job_status"] = JobStatus.validated
        self.complete_data(export_data=export_data, owner=owner)

    @staticmethod
    def check_user_rights(export_data: dict, **kwargs) -> None:
        owner = kwargs.get("owner")
        source_ids = kwargs.get("source_cohorts_ids")
        if owner is None or source_ids is None:
            raise ValueError("owner and source_cohorts_ids are required")
        rights_checker.check_owner_rights(
            owner=owner,
            output_format=export_data["output_format"],
            nominative=export_data["nominative"],
            source_cohorts_ids=source_ids,
        )

    def complete_data(self, export_data: dict, owner: User, **kwargs) -> None:
        export_data.update(
            {
                "owner": owner.pk,
                "motivation": (export_data.get("motivation") or "").replace("\n", " - "),
                "target_name": f"{kwargs.get('target_name')}_{timezone.now().strftime('%Y%m%d_%H%M%S%f')}",
                "target_location": self.target_location,
            }
        )

    def handle_export(self, export: Export, params: dict | None = None) -> None:
        """
        Export flow, each third-party step named in failure reasons (ExportThirdPartyStep):
          0. cohort subsets, when a table is filtered (Query Executor): done beforehand by the exports app,
             which launches this task once they are all created (ExportService.check_all_cohort_subsets_created)
          1. Hive only (HiveExporter.handle_export): create the DB, then give it to the technical user
          2. launch the DataExporter job
          3. track the job until it ends
          4. finalize_export: nothing for CSV/XLSX, for Hive gives the DB to the datalab
        Any failure marks the export as failed and emails the owner and the admins.
        """
        self.log_export_task(export.pk, "Sending request to the Export API.")
        start_time = timezone.now()
        try:
            params = {**(params or {}), "overwrite": True}
            with self.name_failures_as(ExportThirdPartyStep.EXPORT_REQUEST):
                job_id = self.send_export(export=export, params=params)
            export.request_job_status = JobStatus.pending
            export.request_job_id = job_id
            export.save()
            self.log_export_task(export.pk, f"Request sent, job `{job_id}` is now {JobStatus.pending}")
            with self.name_failures_as(ExportThirdPartyStep.EXPORT_JOB_TRACKING, job_id=job_id):
                self.wait_for_export_job(export)
        except RequestException as e:
            self.mark_export_as_failed(export=export, reason=str(e))
            return
        export.request_job_duration = str(timezone.now() - start_time)
        export.save()
        self.log_export_task(export.pk, "Export job finished")
        # Post-export finalization (e.g. transferring file ownership to the datalab) MUST succeed
        # before the export is reported as successful. Running it here - and not after the success
        # notification - guarantees the exported files carry the right permissions by the time the
        # user is told the export is ready.
        try:
            self.finalize_export(export=export)
        except RequestException as e:
            self.mark_export_as_failed(export=export, reason=str(e))
            return
        export.files_generated_at = timezone.now()
        export.save()
        self.confirm_export_succeeded(export=export)

    def finalize_export(self, export: Export) -> None:
        """Hook for post-export steps that must complete before the export is considered a success.

        The default export has nothing to finalize. Subclasses (e.g. Hive) override this to transfer
        ownership of the exported files to the target datalab; raising from here marks the export as
        failed instead of silently leaving the files unreadable.
        """
        pass

    def build_tables_input(self, export) -> List[dict[str, str]]:
        required_table_name = self.export_api.required_table
        try:
            required_table = export.export_tables.get(name__iexact=required_table_name)
            linked_cohort = required_table.cohort_result_subset or required_table.cohort_result_source
            required_table_data = {"tableName": required_table_name, "cohortId": linked_cohort.group_id, "relation": True}
            if required_table.columns:
                required_table_data["columnsToExport"] = required_table.columns
        except ExportTable.DoesNotExist:
            raise ValueError(f"Missing {required_table_name} table from export")

        other_tables = []
        for t in export.export_tables.exclude(name__iexact=required_table_name):
            t_data = {"tableName": t.name, "relation": True}
            if t.cohort_result_subset:
                t_data["cohortId"] = t.cohort_result_subset.group_id
            if t.columns:
                t_data["columnsToExport"] = t.columns
            other_tables.append(t_data)
        return [required_table_data] + other_tables

    @staticmethod
    def build_filters_input(tables: List[dict[str, Any]]) -> List[dict[str, str]]:
        return [table_filter for t in tables for table_filter in TABLE_FILTERS.get(t["tableName"], [])]

    def send_export(self, export: Export, params: dict) -> str:
        self.log_export_task(export.pk, f"Asking to export for '{export.target_name}'")
        tables = self.build_tables_input(export)
        params.update(
            {
                "tablesToExport": tables,
                "noDateShift": export.nominative or not export.shift_dates,
                "disableTerminology": self.export_api.disable_data_translation,
            }
        )
        table_filters = self.build_filters_input(tables)
        if table_filters:
            params["filters"] = table_filters
        if not export.nominative:
            if export.datalab is None:
                raise ValueError("export.datalab is required when nominative is False")
            params["pseudo"] = export.datalab.name
        return self.export_api.launch_export(export_id=export.uuid, params=params)

    def wait_for_export_job(self, export: Export) -> None:
        job_status = self.wait_for_job(export=export, job_id=export.request_job_id, job_type=APIJobType.EXPORT)
        export.request_job_status = job_status.value
        export.save()

    def get_api_for_job_type(self, job_type: str) -> BaseAPI:
        apis: dict[APIJobType, BaseAPI] = {APIJobType.EXPORT: self.export_api, APIJobType.HIVE_DB_CREATE: self.hadoop_api}
        try:
            return apis[APIJobType(job_type)]
        except ValueError:
            raise ValueError(f"Unknown job type `{job_type}`") from None

    def get_job_logs(self, export: Export) -> dict:
        job_type = export.request_job_type or APIJobType.EXPORT
        return self.get_api_for_job_type(job_type).get_export_logs(job_id=export.request_job_id)

    def wait_for_job(self, export: Export, job_id: str, job_type: APIJobType) -> JobStatus:
        errors_count = 0
        last_error = None
        logs_response: dict = {}
        job_status = JobStatus.pending
        target_api = self.get_api_for_job_type(job_type)
        # tracked as soon as it is known, otherwise a failure before the export job leaves nothing to fetch logs from
        export.request_job_id = job_id
        export.request_job_type = job_type
        export.save()

        while errors_count < 5 and not job_status.is_end_state:
            time.sleep(10)
            self.log_export_task(export.uuid, f"Asking for status of job `{job_id}`")
            try:
                logs_response = target_api.get_export_logs(job_id=job_id)
                job_status = status_mapper.get(logs_response.get("task_status", ""), JobStatus.unknown)
                self.log_export_task(export.uuid, f"Job `{job_id}` is {job_status}")
                export.request_job_status = job_status.value
                export.save()
            except RequestException as e:
                errors_count += 1
                last_error = e
                self.log_export_task(export.uuid, f"Could not get the status of job `{job_id}`: {e}")

        if not job_status.is_end_state:
            # the job may still be running: we only lost track of it, say why instead of reporting a misleading `pending`
            raise RequestException(
                f"status unknown after {errors_count} attempts: {last_error}",
                response=getattr(last_error, "response", None),
            )
        if job_status != JobStatus.finished:
            # several API statuses map to `failed`: the raw one tells a failed job from a lost one
            api_status = logs_response.get("task_status")
            message = f"status {job_status} (API status: {api_status})"
            if api_status in LOST_JOB_STATUSES:
                raise RequestException(message)
            raise RequestException(f"{message}: {JobLogs(logs_response).failure_cause()}")
        return job_status

    @staticmethod
    @contextmanager
    def name_failures_as(step: ExportThirdPartyStep, **details: str) -> Iterator[None]:
        """Names the step of a third-party service failure; the innermost step wins when steps are nested"""
        try:
            yield
        except ExportThirdPartyError:
            raise
        except RequestException as e:
            raise ExportThirdPartyError(step, e, **details) from e

    @staticmethod
    def confirm_export_received(export: Export) -> None:
        notify_export_received.delay(export.pk)

    @staticmethod
    def confirm_export_succeeded(export: Export) -> None:
        EXPORTS_TOTAL.labels(status=JobStatus.finished.value, output_format=export.output_format).inc()
        try:
            notify_export_succeeded.delay(export.pk)
        except Exception as e:
            # The export and its file permissions are already complete at this point; a failure to
            # enqueue the success notification must not bubble up and abort the task.
            logger.error(f"[Export {export.pk}] Could not enqueue success notification: {e}")

    @staticmethod
    def mark_export_as_failed(export: Export, reason: str) -> None:
        export.request_job_status = JobStatus.failed
        export.request_job_fail_msg = reason
        export.save()
        EXPORTS_TOTAL.labels(status=JobStatus.failed.value, output_format=export.output_format).inc()
        notify_export_failed.delay(export.pk, reason)

    @staticmethod
    def log_export_task(export_id, msg):
        logger.info(f"[Export {export_id}] {msg}")
