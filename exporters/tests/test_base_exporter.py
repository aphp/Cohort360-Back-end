from unittest import mock

from django.utils import timezone
from requests import RequestException

from exporters.exceptions import ExportThirdPartyError
from exporters.exporters.base_exporter import BaseExporter
from exporters.enums import APIJobType, ExportThirdPartyStep, ExportTypes
from exporters.tests.base_test import ExportersTestBase
from exports.models import Export, ExportTable


class TestBaseExporter(ExportersTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.api_conf = {
            "HADOOP_API": {
                "API_URL": "https://hadoop-api.fr/api",
                "AUTH_TOKEN": "hadoop-token",
                "TASK_STATUS_ENDPOINT": "/hadoop/task_status",
                "CREATE_DB_ENDPOINT": "/hadoop/create_db",
                "ALTER_DB_ENDPOINT": "/hadoop/chown_db",
            },
            "EXPORT_API": {
                "API_URL": "https://export-api.fr/api",
                "AUTH_TOKEN": "bigdata-token",
                "TASK_STATUS_ENDPOINT": "/task_status",
            },
        }
        with mock.patch("exporters.apis.base.ExportersConfig") as mock_exports_config:
            mock_exports_config.THIRD_PARTY_API_CONF = self.api_conf
            self.exporter = BaseExporter()

    def test_complete_export_data(self):
        export_data = dict(
            output_format=ExportTypes.HIVE.value,
            datalab=self.datalab.pk,
            nominative=True,
            motivation="motivation\nover\nmultiple\nlines",
            export_tables=[{"table_name": "table1", "cohort_result_source": self.cohort.uuid}],
        )
        self.exporter.complete_data(export_data=export_data, owner=self.csv_exporter_user)
        self.assertIn("owner", export_data)
        self.assertIn("target_name", export_data)
        self.assertIn("target_location", export_data)
        self.assertNotIn("\n", export_data["motivation"])

    def test_complete_export_data_with_null_motivation(self):
        export_data = dict(output_format=ExportTypes.HIVE.value, motivation=None)
        self.exporter.complete_data(export_data=export_data, owner=self.csv_exporter_user)
        self.assertEqual(export_data["motivation"], "")

    def _build_datalab_export(self, patient_table_name: str) -> Export:
        export = Export.objects.create(
            owner=self.csv_exporter_user,
            target_location="target_location",
            target_name="target_name",
            nominative=True,
            output_format=ExportTypes.HIVE.value,
            datalab=self.datalab,
        )
        ExportTable.objects.create(export=export, name=patient_table_name, cohort_result_source=self.cohort)
        ExportTable.objects.create(export=export, name="death_date_insee", cohort_result_source=self.cohort)
        return export

    def test_send_export_succeeds_when_patient_table_capitalized(self):
        export = self._build_datalab_export(patient_table_name="Patient")
        with mock.patch.object(self.exporter.export_api, "launch_export", return_value="job-id") as mock_launch:
            self.exporter.send_export(export=export, params={})
        mock_launch.assert_called_once()
        tables_sent = [t["tableName"] for t in mock_launch.call_args.kwargs["params"]["tablesToExport"]]
        self.assertIn("Patient", tables_sent)
        self.assertIn("death_date_insee", tables_sent)

    @mock.patch.object(BaseExporter, "confirm_export_succeeded")
    @mock.patch.object(BaseExporter, "finalize_export")
    @mock.patch.object(BaseExporter, "wait_for_export_job")
    @mock.patch.object(BaseExporter, "send_export", return_value="job-id")
    def test_handle_export_finalizes_before_success(self, mock_send, mock_wait, mock_finalize, mock_succeeded):
        # finalize_export (where file permissions are set) must run BEFORE the success notification,
        # so the user is never told an export is ready while its files are still unreadable.
        export = self._build_datalab_export(patient_table_name="Patient")
        manager = mock.Mock()
        manager.attach_mock(mock_finalize, "finalize")
        manager.attach_mock(mock_succeeded, "succeeded")

        self.exporter.handle_export(export=export, params={})

        mock_finalize.assert_called_once_with(export=export)
        mock_succeeded.assert_called_once_with(export=export)
        self.assertEqual([call[0] for call in manager.mock_calls], ["finalize", "succeeded"])

    @mock.patch.object(BaseExporter, "mark_export_as_failed")
    @mock.patch.object(BaseExporter, "confirm_export_succeeded")
    @mock.patch.object(BaseExporter, "finalize_export", side_effect=RequestException("chown failed"))
    @mock.patch.object(BaseExporter, "wait_for_export_job")
    @mock.patch.object(BaseExporter, "send_export", return_value="job-id")
    def test_handle_export_marks_failed_when_finalize_fails(self, mock_send, mock_wait, mock_finalize, mock_succeeded, mock_failed):
        # A failure to finalize (e.g. the ownership transfer) must mark the export as failed and never
        # report success.
        export = self._build_datalab_export(patient_table_name="Patient")

        self.exporter.handle_export(export=export, params={})

        mock_finalize.assert_called_once_with(export=export)
        mock_failed.assert_called_once()
        mock_succeeded.assert_not_called()
        export.refresh_from_db()
        self.assertIsNone(export.files_generated_at)

    @mock.patch.object(BaseExporter, "mark_export_as_failed")
    @mock.patch.object(BaseExporter, "wait_for_export_job")
    def test_handle_export_reports_launch_error_in_failure_reason(self, mock_wait, mock_failed):
        # ref #3907: the export API response must reach the admins' email, with the failing step and service
        export = self._build_datalab_export(patient_table_name="Patient")
        launch_error = RequestException("HTTP 502: <html>502 Bad Gateway</html>", response=mock.Mock(status_code=502))
        with mock.patch.object(self.exporter.export_api, "launch_export", side_effect=launch_error):
            self.exporter.handle_export(export=export, params={})

        mock_wait.assert_not_called()
        reason = "[DataExporter - lancement du job (POST /yaml)] HTTP 502: <html>502 Bad Gateway</html>"
        mock_failed.assert_called_once_with(export=export, reason=reason)

    @mock.patch.object(BaseExporter, "mark_export_as_failed")
    @mock.patch.object(BaseExporter, "wait_for_export_job", side_effect=RequestException("status failed (API status: FinishedWithError)"))
    @mock.patch.object(BaseExporter, "send_export", return_value="job-id")
    def test_handle_export_reports_job_failure_as_a_tracking_step_failure(self, mock_send, mock_wait, mock_failed):
        export = self._build_datalab_export(patient_table_name="Patient")
        self.exporter.handle_export(export=export, params={})
        reason = "[DataExporter - suivi du job job-id (GET /task_status)] status failed (API status: FinishedWithError)"
        mock_failed.assert_called_once_with(export=export, reason=reason)

    def test_the_innermost_export_step_names_the_failure(self):
        # nested steps: the step closest to the failing call is the most precise one
        with self.assertRaises(ExportThirdPartyError) as ctx:
            with self.exporter.name_failures_as(ExportThirdPartyStep.EXPORT_JOB_TRACKING, job_id="job-id"):
                with self.exporter.name_failures_as(ExportThirdPartyStep.DATALAB_RIGHTS):
                    raise RequestException("Read timed out")
        self.assertEqual(ctx.exception.step, ExportThirdPartyStep.DATALAB_RIGHTS)

    def test_export_step_lets_other_errors_through(self):
        with self.assertRaises(ValueError):
            with self.exporter.name_failures_as(ExportThirdPartyStep.EXPORT_REQUEST):
                raise ValueError("not a third-party service failure")

    @mock.patch.object(BaseExporter, "confirm_export_succeeded")
    @mock.patch.object(BaseExporter, "finalize_export")
    @mock.patch.object(BaseExporter, "wait_for_export_job")
    @mock.patch.object(BaseExporter, "send_export", return_value="job-id")
    def test_handle_export_records_files_generation_date(self, mock_send, mock_wait, mock_finalize, mock_succeeded):
        # ref #3896: the download window starts when the files are produced, a retry included
        export = self._build_datalab_export(patient_table_name="Patient")
        before = timezone.now()

        self.exporter.handle_export(export=export, params={})

        export.refresh_from_db()
        self.assertIsNotNone(export.files_generated_at)
        self.assertGreaterEqual(export.files_generated_at, before)

    def test_send_export_filters_patient_identifier_without_listing_it(self):
        # Ref #3397: le dataexporter sort la sous-table avec Patient. La lister la ferait entrer dans
        # la recherche du lien hamiltonien, qui n'existe pas, et l'export regroupé échouerait.
        export = self._build_datalab_export(patient_table_name="Patient")
        with mock.patch.object(self.exporter.export_api, "launch_export", return_value="job-id") as mock_launch:
            self.exporter.send_export(export=export, params={})
        params = mock_launch.call_args.kwargs["params"]
        self.assertNotIn("patient__identifier", [t["tableName"] for t in params["tablesToExport"]])
        self.assertEqual(
            params["filters"],
            [
                {
                    "tableName": "patient__identifier",
                    "expression": "system= 'https://aphp.fr/meta/Patient/ipp' and use= 'official'",
                }
            ],
        )

    def test_send_export_tolerates_lowercase_patient_table(self):
        # Ref #3289: the AdministrationPortal used to send `table_name: 'patient'` (lowercase) while the
        # required table is "Patient". The lookup is case-insensitive so the export still reaches the
        # data-exporter, and the canonical "Patient" table name is forwarded regardless of stored casing.
        export = self._build_datalab_export(patient_table_name="patient")
        with mock.patch.object(self.exporter.export_api, "launch_export", return_value="job-id") as mock_launch:
            self.exporter.send_export(export=export, params={})
        mock_launch.assert_called_once()
        tables_sent = [t["tableName"] for t in mock_launch.call_args.kwargs["params"]["tablesToExport"]]
        self.assertIn("Patient", tables_sent)
        self.assertNotIn("patient", tables_sent)
        self.assertIn("death_date_insee", tables_sent)

    def test_job_logs_are_read_from_the_export_api(self):
        export = self._build_datalab_export(patient_table_name="Patient")
        export.request_job_id = "job-id"
        export.request_job_type = APIJobType.EXPORT
        with mock.patch.object(self.exporter.export_api, "get_export_logs") as mock_logs:
            self.exporter.get_job_logs(export=export)
        mock_logs.assert_called_once_with(job_id="job-id")

    def test_job_logs_are_read_from_the_hadoop_api_for_a_db_creation_job(self):
        export = self._build_datalab_export(patient_table_name="Patient")
        export.request_job_id = "db-job-id"
        export.request_job_type = APIJobType.HIVE_DB_CREATE
        with mock.patch.object(self.exporter.hadoop_api, "get_export_logs") as mock_logs:
            self.exporter.get_job_logs(export=export)
        mock_logs.assert_called_once_with(job_id="db-job-id")

    def test_job_logs_default_to_the_export_api_without_a_stored_job_type(self):
        # exports created before the job type was stored only ever tracked an export API job
        export = self._build_datalab_export(patient_table_name="Patient")
        export.request_job_id = "job-id"
        with mock.patch.object(self.exporter.export_api, "get_export_logs") as mock_logs:
            self.exporter.get_job_logs(export=export)
        mock_logs.assert_called_once_with(job_id="job-id")

    @mock.patch("exporters.exporters.base_exporter.time.sleep")
    def test_the_export_job_takes_over_the_tracking_of_the_db_creation_job(self, mock_sleep):
        # once the DB exists, the logs of a failing export come back from the export API
        export = self._build_datalab_export(patient_table_name="Patient")
        export.request_job_id = "db-job-id"
        export.request_job_type = APIJobType.HIVE_DB_CREATE
        export.save()
        with mock.patch.object(self.exporter.export_api, "get_export_logs", return_value={"task_status": "FinishedSuccessfully"}):
            self.exporter.wait_for_job(export=export, job_id="export-job-id", job_type=APIJobType.EXPORT)
        export.refresh_from_db()
        self.assertEqual(export.request_job_id, "export-job-id")
        self.assertEqual(export.request_job_type, APIJobType.EXPORT)

    @mock.patch("exporters.exporters.base_exporter.time.sleep")
    def test_losing_track_of_a_job_reports_the_last_error_instead_of_pending(self, mock_sleep):
        # ref #3907: after 5 failed status requests the message used to say the job "ended with status `pending`"
        export = self._build_datalab_export(patient_table_name="Patient")
        status_errors = [RequestException(f"HTTP 502: attempt {i}") for i in range(1, 6)]
        with mock.patch.object(self.exporter.export_api, "get_export_logs", side_effect=status_errors) as mock_logs:
            with self.assertRaises(RequestException) as ctx:
                self.exporter.wait_for_job(export=export, job_id="export-job-id", job_type=APIJobType.EXPORT)
        self.assertEqual(mock_logs.call_count, 5)
        self.assertEqual(str(ctx.exception), "status unknown after 5 attempts: HTTP 502: attempt 5")

    @mock.patch("exporters.exporters.base_exporter.time.sleep")
    def test_a_failed_job_reports_the_api_status_and_the_cause_found_in_its_logs(self, mock_sleep):
        # ref #3907: "status failed" alone used to say nothing of why the job failed
        export = self._build_datalab_export(patient_table_name="Patient")
        logs = {"task_status": "FinishedWithError", "stdout": 'Exception in thread "main" some.Error: table SOME_TABLE failed', "stderr": ""}
        with mock.patch.object(self.exporter.export_api, "get_export_logs", return_value=logs):
            with self.assertRaises(RequestException) as ctx:
                self.exporter.wait_for_job(export=export, job_id="export-job-id", job_type=APIJobType.EXPORT)
        self.assertEqual(str(ctx.exception), "status failed (API status: FinishedWithError): table SOME_TABLE failed")

    @mock.patch("exporters.exporters.base_exporter.time.sleep")
    def test_a_lost_job_reports_the_api_status_without_looking_for_a_cause(self, mock_sleep):
        # NotFound is mapped to `failed`, yet such jobs were seen running or succeeding afterwards
        export = self._build_datalab_export(patient_table_name="Patient")
        with mock.patch.object(self.exporter.export_api, "get_export_logs", return_value={"task_status": "NotFound"}):
            with self.assertRaises(RequestException) as ctx:
                self.exporter.wait_for_job(export=export, job_id="export-job-id", job_type=APIJobType.EXPORT)
        self.assertEqual(str(ctx.exception), "status failed (API status: NotFound)")

    def test_no_api_matches_an_unknown_job_type(self):
        with self.assertRaises(ValueError):
            self.exporter.get_api_for_job_type(job_type="unknown_job_type")
