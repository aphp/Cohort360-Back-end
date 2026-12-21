from unittest import mock

from requests import ReadTimeout, RequestException

from exporters.enums import APIJobType, ExportThirdPartyStep
from exporters.exceptions import ExportThirdPartyError
from exporters.exporters.hive_exporter import HiveExporter
from exporters.tests.base_test import ExportersTestBase


class TestHiveExporter(ExportersTestBase):
    def setUp(self):
        super().setUp()
        self.person_table_name = "Patient"
        self.cohorts = [self.cohort, self.cohort2]
        with mock.patch("exporters.exporters.base_exporter.HadoopAPI"):
            self.exporter = HiveExporter()
            self.mock_hadoop_api = self.exporter.hadoop_api
            self.mock_hadoop_api.required_table = "Patient"

    def test_validate_tables_data_all_tables_have_source_cohort(self):
        # all tables have a linked source cohort
        tables_data = [
            {"table_name": self.person_table_name, "cohort_result_source": self.cohorts[0].uuid},
            {"table_name": "other_table_01", "cohort_result_source": self.cohorts[1].uuid},
        ]
        check = self.exporter.validate_tables_data(tables_data=tables_data)
        self.assertTrue(check)

    def test_validate_tables_data_only_person_table_has_source_cohort(self):
        # only `Patient` table has a linked source cohort, the other tables don't
        tables_data = [
            {"table_name": "table_01"},
            {"table_name": self.person_table_name, "cohort_result_source": self.cohorts[0].uuid},
            {"table_name": "table_02"},
        ]
        check = self.exporter.validate_tables_data(tables_data=tables_data)
        self.assertTrue(check)

    def test_validate_tables_data_one_table_with_source_cohort(self):
        # tables data is valid if the source cohort is provided within the table data
        tables_data = [{"table_name": "table_01", "cohort_result_source": self.cohorts[0].uuid}]
        check = self.exporter.validate_tables_data(tables_data=tables_data)
        self.assertTrue(check)

    def test_validate_tables_data_missing_source_cohort_for_person_table(self):
        # tables tada is not valid if the `Patient` table dict is in the list but missing the source cohort
        tables_data = [{"table_name": self.person_table_name}, {"table_name": "table_01", "cohort_result_source": self.cohorts[0].uuid}]
        with self.assertRaises(ValueError):
            self.exporter.validate_tables_data(tables_data=tables_data)

    def test_validate_tables_data_with_only_person_table_without_source_cohort(self):
        # tables data is not valid if the `Patient` table has no source cohort
        tables_data = [{"table_name": self.person_table_name}]
        with self.assertRaises(ValueError):
            self.exporter.validate_tables_data(tables_data=tables_data)

    def test_validate_tables_data_detects_required_table_case_insensitively(self):
        # Ref #3289: a lowercase `patient` table is recognized as the required table, so the
        # "missing source cohort" rule still applies instead of being silently skipped.
        tables_data = [{"table_name": "patient"}]
        with self.assertRaises(ValueError):
            self.exporter.validate_tables_data(tables_data=tables_data)

    def test_validate_tables_data_all_tables_without_source_cohort_nor_person_table(self):
        # tables data is not valid if the `Patient` table has no source cohort
        tables_data = [{"table_name": "table_01"}, {"table_name": "table_02"}]
        with self.assertRaises(ValueError):
            self.exporter.validate_tables_data(tables_data=tables_data)

    @mock.patch("exporters.exporters.base_exporter.time.sleep")
    def test_successfully_create_db(self, mock_sleep):
        self.mock_hadoop_api.create_db.return_value = "some-job-id"
        self.mock_hadoop_api.get_export_logs.return_value = {"task_status": "FinishedSuccessfully"}
        self.exporter.create_db(export=self.hive_export)
        self.mock_hadoop_api.create_db.assert_called_once()
        self.mock_hadoop_api.get_export_logs.assert_called_once()

    @mock.patch("exporters.exporters.base_exporter.time.sleep")
    def test_error_create_db(self, mock_sleep):
        self.mock_hadoop_api.create_db.return_value = "some-job-id"
        self.mock_hadoop_api.get_export_logs.return_value = {"task_status": "FinishedWithError"}
        with self.assertRaises(RequestException):
            self.exporter.create_db(export=self.hive_export)

    @mock.patch("exporters.exporters.base_exporter.time.sleep")
    def test_failed_create_db_keeps_track_of_the_hadoop_job(self, mock_sleep):
        # the DB creation job id used to be dropped, leaving the failed export without any job to read logs from
        self.mock_hadoop_api.create_db.return_value = "db-job-id"
        self.mock_hadoop_api.get_export_logs.return_value = {"task_status": "FinishedWithError"}
        with self.assertRaises(RequestException):
            self.exporter.create_db(export=self.hive_export)
        self.hive_export.refresh_from_db()
        self.assertEqual(self.hive_export.request_job_id, "db-job-id")
        self.assertEqual(self.hive_export.request_job_type, APIJobType.HIVE_DB_CREATE)

    def test_successfully_change_db_ownership(self):
        self.mock_hadoop_api.change_db_ownership.return_value = None
        self.exporter.change_db_ownership(export=self.hive_export, db_user=self.hive_user)
        self.mock_hadoop_api.change_db_ownership.assert_called_once()

    def test_error_change_db_ownership(self):
        self.mock_hadoop_api.change_db_ownership.side_effect = RequestException()
        with self.assertRaises(RequestException):
            self.exporter.change_db_ownership(export=self.hive_export, db_user=self.hive_user)
            self.mock_hadoop_api.change_db_ownership.assert_called_once()

    def test_successfully_conclude_export(self):
        self.mock_hadoop_api.change_db_ownership.return_value = None
        self.exporter.conclude_export(export=self.hive_export)
        self.mock_hadoop_api.change_db_ownership.assert_called_once()

    def test_error_conclude_export(self):
        # conclude_export must propagate the failure so the caller marks the export as failed
        # instead of silently leaving the files unreadable by the datalab.
        self.mock_hadoop_api.change_db_ownership.side_effect = RequestException()
        with self.assertRaises(RequestException):
            self.exporter.conclude_export(export=self.hive_export)

    @mock.patch("exporters.exporters.base_exporter.time.sleep")
    def test_prepare_db(self, mock_sleep):
        self.mock_hadoop_api.create_db.return_value = "some-job-id"
        self.mock_hadoop_api.get_export_logs.return_value = {"task_status": "FinishedSuccessfully"}
        self.exporter.prepare_db(export=self.hive_export)
        self.mock_hadoop_api.create_db.assert_called_once()
        self.mock_hadoop_api.change_db_ownership.assert_called_once()

    @mock.patch("exporters.exporters.base_exporter.time.sleep")
    def test_failed_db_creation_is_named_as_such(self, mock_sleep):
        # ref #3907: the DB creation job is tracked on the Hadoop API, not on the DataExporter
        self.mock_hadoop_api.create_db.return_value = "db-job-id"
        self.mock_hadoop_api.get_export_logs.return_value = {"task_status": "FinishedWithError"}
        with self.assertRaises(ExportThirdPartyError) as ctx:
            self.exporter.prepare_db(export=self.hive_export)
        reason = "[Hadoop API - création de la base Hive] status failed (API status: FinishedWithError): no cause found in the job logs"
        self.assertEqual(str(ctx.exception), reason)

    @mock.patch("exporters.exporters.base_exporter.time.sleep")
    def test_failed_technical_user_rights_are_named_as_such(self, mock_sleep):
        self.mock_hadoop_api.create_db.return_value = "db-job-id"
        self.mock_hadoop_api.get_export_logs.return_value = {"task_status": "FinishedSuccessfully"}
        self.mock_hadoop_api.change_db_ownership.side_effect = ReadTimeout("Read timed out")
        with self.assertRaises(ExportThirdPartyError) as ctx:
            self.exporter.prepare_db(export=self.hive_export)
        self.assertEqual(str(ctx.exception), "[Hadoop API - droits sur la base] Read timed out")

    def test_failed_datalab_rights_are_named_as_such(self):
        # the same Hadoop call as for the technical user, at another step: the step tells them apart
        self.mock_hadoop_api.change_db_ownership.side_effect = ReadTimeout("Read timed out")
        with self.assertRaises(ExportThirdPartyError) as ctx:
            self.exporter.conclude_export(export=self.hive_export)
        self.assertEqual(ctx.exception.step, ExportThirdPartyStep.DATALAB_RIGHTS)
        self.assertTrue(str(ctx.exception).startswith("[Finalisation - droits datalab] "))

    @mock.patch.object(HiveExporter, "mark_export_as_failed")
    @mock.patch.object(HiveExporter, "confirm_export_received")
    def test_handle_export_reports_the_failing_preparation_step(self, mock_confirm, mock_mark_failed):
        self.mock_hadoop_api.create_db.side_effect = ReadTimeout("Read timed out")
        self.exporter.handle_export(export=self.hive_export)
        mock_mark_failed.assert_called_once_with(export=self.hive_export, reason="[Hadoop API - création de la base Hive] Read timed out")

    @mock.patch("exporters.exporters.base_exporter.BaseExporter.handle_export")
    @mock.patch.object(HiveExporter, "prepare_db")
    @mock.patch.object(HiveExporter, "confirm_export_received")
    def test_handle_export_success(self, mock_confirm, mock_prepare, mock_super_handle):
        self.exporter.handle_export(export=self.hive_export)
        mock_confirm.assert_called_once_with(export=self.hive_export)
        mock_prepare.assert_called_once_with(self.hive_export)
        mock_super_handle.assert_called_once()

    @mock.patch.object(HiveExporter, "conclude_export")
    def test_finalize_export_concludes(self, mock_conclude):
        # The ownership transfer is wired through finalize_export, the hook the base exporter calls
        # before reporting success.
        self.exporter.finalize_export(export=self.hive_export)
        mock_conclude.assert_called_once_with(export=self.hive_export)

    @mock.patch.object(HiveExporter, "mark_export_as_failed")
    @mock.patch.object(HiveExporter, "prepare_db", side_effect=RequestException("boom"))
    @mock.patch.object(HiveExporter, "confirm_export_received")
    def test_handle_export_prepare_db_failure(self, mock_confirm, mock_prepare, mock_mark_failed):
        self.exporter.handle_export(export=self.hive_export)
        mock_confirm.assert_called_once()
        mock_prepare.assert_called_once()
        mock_mark_failed.assert_called_once()
