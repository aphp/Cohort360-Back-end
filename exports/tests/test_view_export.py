from unittest import mock

from django.http import StreamingHttpResponse
from django.test.utils import override_settings
from django.urls import reverse
from requests.exceptions import RequestException
from rest_framework import status

from admin_cohort.permissions import IsAuthenticated
from admin_cohort.types import JobStatus
from cohort.models import CohortResult, FhirFilter
from exporters.apis.base import BaseAPI
from exporters.apis.hadoop_api import HadoopAPI
from exporters.enums import APIJobStatus, APIJobType
from exports.enums import ExecutionCondition, ExportPurpose
from exports.exceptions import BadRequestError, FilesNoLongerAvailable, HdfsServerUnreachable, StorageProviderException
from exports.models import Export, Datalab, ExportProjectDetails, ExportTable
from exports.serializers import ExportSerializer
from exports.services.export import export_service
from exports.tests.base_test import ExportsTestBase
from exports.views import ExportViewSet


class ExportViewSetTest(ExportsTestBase):
    view_set = ExportViewSet
    view_root = "exports:exports"
    model = Export
    # Valid project: each test only changes the value it checks
    project_details_data = {
        "title": "Project X",
        "project_leader": "Project leader",
        "start_date": "2026-03",
        "end_date": "2099-12-31",
        "description": "Research description",
        "execution_condition": ExecutionCondition.RESIDENT_THESIS.value,
    }

    def setUp(self):
        super().setUp()
        self.datalab = Datalab.objects.create(name="main_datalab", infrastructure_provider=self.infra_provider_aphp)
        self.cohort_result = CohortResult.objects.create(
            name="Cohort For Export Purposes", owner=self.exporter_user, request_query_snapshot=self.rqs, request_job_status=JobStatus.finished
        )
        self.fhir_filter = FhirFilter.objects.create(
            name="Some FHIR Filter", owner=self.exporter_user, fhir_resource="some_resource", filter="some_filter"
        )
        self.export_basic_data = {
            "name": "Special Export",
            "output_format": self.export_type,
            "nominative": True,
            "export_tables": [{"table_name": "Patient", "cohort_result_source": self.cohort_result.uuid, "fhir_filter": self.fhir_filter.uuid}],
        }
        self.export_data_error = {
            **self.export_basic_data,
            "export_tables": [{"table_name": "Patient"}, {"table_name": "table01"}, {"table_name": "table02"}],
        }
        self.exports = [
            Export.objects.create(**dict(output_format=self.export_type, owner=self.exporter_user, target_name="12345_09092023_151500"))
            for _ in range(5)
        ]
        self.target_export_to_retrieve = self.exports[0]
        self.target_export_to_patch = self.exports[1]
        self.target_export_to_delete = self.exports[2]

        self.failed_export = self.exports[3]
        self.failed_export.request_job_id = "some_job_id"
        self.failed_export.request_job_status = JobStatus.failed
        self.failed_export.save()

        self.finished_export = self.exports[4]
        self.finished_export.request_job_status = JobStatus.finished
        self.finished_export.request_job_id = "some_job_id"
        self.finished_export.save()

        self.retry_view = self.view_set.as_view({"post": "retry"})
        self.retry_url = f"/exports/{self.failed_export.uuid}/retry/"
        self.logs_view = self.view_set.as_view({"get": "logs"})
        self.download_view = self.view_set.as_view({"get": "download"})
        self.download_url = f"/exports/{self.finished_export.uuid}/download/"

    def test_list_exports(self):
        list_url = reverse(viewname=self.viewname_list)
        self.check_test_list_view(
            list_url=list_url, request_user=self.datalabs_reader_user, expected_resp_status=status.HTTP_200_OK, result_count=len(self.exports) - 1
        )

    @mock.patch.object(ExportViewSet, "permission_classes", [IsAuthenticated])
    def test_create_export_success(self):
        create_url = reverse(viewname=self.viewname_list)
        self.check_test_create_view(
            request_user=self.exporter_user, create_url=create_url, request_data=self.export_basic_data, expected_resp_status=status.HTTP_201_CREATED
        )

    @mock.patch.object(ExportViewSet, "permission_classes", [IsAuthenticated])
    def test_create_export_with_pivot_merge_success(self):
        create_url = reverse(viewname=self.viewname_list)
        export_data = {
            **self.export_basic_data,
            "export_tables": [{"table_name": "Patient", "cohort_result_source": self.cohort_result.uuid, "pivot_merge": True, "columns": None}],
        }
        self.check_test_create_view(
            request_user=self.exporter_user, create_url=create_url, request_data=export_data, expected_resp_status=status.HTTP_201_CREATED
        )

    @mock.patch.object(ExportViewSet, "permission_classes", [IsAuthenticated])
    def test_create_export_with_pivot_merge_columns_success(self):
        create_url = reverse(viewname=self.viewname_list)
        export_data = {
            **self.export_basic_data,
            "export_tables": [
                {
                    "table_name": "Patient",
                    "cohort_result_source": self.cohort_result.uuid,
                    "pivot_merge_columns": ["col_01", "col_02", "col_03"],
                    "pivot_merge_ids": ["col_01", "col_02"],
                    "columns": None,
                }
            ],
        }
        self.check_test_create_view(
            request_user=self.exporter_user, create_url=create_url, request_data=export_data, expected_resp_status=status.HTTP_201_CREATED
        )

    @mock.patch.object(ExportViewSet, "permission_classes", [IsAuthenticated])
    def test_create_export_error(self):
        create_url = reverse(viewname=self.viewname_list)
        with self.assertLogs("exports.views.export", level="WARNING") as logs:
            self.check_test_create_view(
                request_user=self.exporter_user,
                create_url=create_url,
                request_data=self.export_data_error,
                expected_resp_status=status.HTTP_400_BAD_REQUEST,
            )
        # a bad request is a client error: it must not reach mail_admins (ERROR level)
        self.assertEqual({r.levelname for r in logs.records}, {"WARNING"})

    def check_create_export_with_purpose(self, expected_resp_status, **purpose_data):
        self.check_test_create_view(
            request_user=self.exporter_user,
            create_url=reverse(viewname=self.viewname_list),
            request_data={**self.export_basic_data, **purpose_data},
            expected_resp_status=expected_resp_status,
        )

    @mock.patch.object(ExportViewSet, "permission_classes", [IsAuthenticated])
    def test_create_export_with_purpose_without_details(self):
        self.check_create_export_with_purpose(status.HTTP_201_CREATED, purpose=ExportPurpose.CARE_SUPPORT.value)
        export = Export.objects.latest("created_at")
        self.assertEqual(export.purpose, ExportPurpose.CARE_SUPPORT.value)
        self.assertFalse(ExportProjectDetails.objects.filter(export=export).exists())
        self.assertIsNone(ExportSerializer(export).data["project_details"])

    @mock.patch.object(ExportViewSet, "permission_classes", [IsAuthenticated])
    def test_create_export_with_project_details(self):
        self.check_create_export_with_purpose(
            status.HTTP_201_CREATED,
            purpose=ExportPurpose.INTERNAL_RESEARCH.value,
            project_details=self.project_details_data,
        )
        details = Export.objects.latest("created_at").project_details
        self.assertEqual(details.title, "Project X")
        self.assertEqual(details.project_leader, "Project leader")
        self.assertEqual(details.start_date, "2026-03")
        self.assertEqual(details.end_date, "2099-12-31")

    @mock.patch.object(ExportViewSet, "permission_classes", [IsAuthenticated])
    def test_deleting_export_soft_deletes_its_project_details(self):
        self.check_create_export_with_purpose(
            status.HTTP_201_CREATED,
            purpose=ExportPurpose.INTERNAL_RESEARCH.value,
            project_details=self.project_details_data,
        )
        Export.objects.latest("created_at").delete()
        self.assertEqual(ExportProjectDetails.objects.count(), 0)
        self.assertEqual(ExportProjectDetails.all_objects.count(), 1)

    @mock.patch.object(ExportViewSet, "permission_classes", [IsAuthenticated])
    def test_create_export_with_unknown_purpose_error(self):
        self.check_create_export_with_purpose(status.HTTP_400_BAD_REQUEST, purpose="unknown")

    @mock.patch.object(ExportViewSet, "permission_classes", [IsAuthenticated])
    def test_create_export_with_empty_purpose_error(self):
        self.check_create_export_with_purpose(status.HTTP_400_BAD_REQUEST, purpose="")

    @mock.patch.object(ExportViewSet, "permission_classes", [IsAuthenticated])
    def test_create_internal_research_export_without_details_error(self):
        self.check_create_export_with_purpose(status.HTTP_400_BAD_REQUEST, purpose=ExportPurpose.INTERNAL_RESEARCH.value)

    @mock.patch.object(ExportViewSet, "permission_classes", [IsAuthenticated])
    def test_create_export_with_details_for_another_purpose_error(self):
        self.check_create_export_with_purpose(
            status.HTTP_400_BAD_REQUEST, purpose=ExportPurpose.ACTIVITY_MANAGEMENT.value, project_details=self.project_details_data
        )

    @mock.patch.object(ExportViewSet, "permission_classes", [IsAuthenticated])
    def test_create_export_with_details_without_purpose_error(self):
        self.check_create_export_with_purpose(status.HTTP_400_BAD_REQUEST, project_details=self.project_details_data)

    @mock.patch.object(ExportViewSet, "permission_classes", [IsAuthenticated])
    def test_create_internal_research_export_with_invalid_project_details_error(self):
        self.check_create_export_with_purpose(
            status.HTTP_400_BAD_REQUEST,
            purpose=ExportPurpose.INTERNAL_RESEARCH.value,
            project_details={**self.project_details_data, "end_date": "2025"},
        )
        self.assertEqual(ExportProjectDetails.objects.count(), 0)

    @mock.patch.object(ExportViewSet, "permission_classes", [IsAuthenticated])
    def test_rejected_export_does_not_create_details(self):
        self.check_create_export_with_purpose(
            status.HTTP_400_BAD_REQUEST,
            purpose=ExportPurpose.CARE_SUPPORT.value,
            project_details=self.project_details_data,
        )
        self.assertEqual(ExportProjectDetails.objects.count(), 0)

    @mock.patch("exports.services.export.launch_export_task.delay")
    @mock.patch.object(ExportViewSet, "get_object")
    def test_successfully_retry_export(self, mock_get_object, mock_task):
        mock_task.return_value = None
        mock_get_object.return_value = self.failed_export
        request = self.make_request(url=self.retry_url, http_verb="post", request_user=self.admin_user)
        self.retry_view.kwargs = {"uuid": self.failed_export.pk}
        response = self.retry_view(request)
        mock_task.assert_called_once_with(self.failed_export.pk)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.failed_export.refresh_from_db()
        self.assertEqual(self.failed_export.request_job_status, JobStatus.new)
        self.assertTrue(self.failed_export.retried)

    @mock.patch("exports.services.export.launch_export_task.delay")
    @mock.patch.object(ExportViewSet, "get_object")
    def test_retry_export_refused_when_cohort_subset_failed(self, mock_get_object, mock_task):
        subset = CohortResult.objects.create(
            name="Subset", owner=self.exporter_user, request_query_snapshot=self.rqs, request_job_status=JobStatus.failed
        )
        ExportTable.objects.create(export=self.failed_export, name="condition", cohort_result_source=self.cohort_result, cohort_result_subset=subset)
        mock_get_object.return_value = self.failed_export
        request = self.make_request(url=self.retry_url, http_verb="post", request_user=self.admin_user)
        self.retry_view.kwargs = {"uuid": self.failed_export.pk}
        response = self.retry_view(request)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        mock_task.assert_not_called()
        self.failed_export.refresh_from_db()
        self.assertEqual(self.failed_export.request_job_status, JobStatus.failed)

    @mock.patch.object(BaseAPI, "get_export_logs")
    @mock.patch.object(ExportViewSet, "get_object")
    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_get_logs_for_failed_export(self, mock_get_object, mock_logs_response):
        mock_get_object.return_value = self.failed_export
        mock_logs_response.return_value = {"status": APIJobStatus.FinishedWithError, "stdout": "logs for failed export", "stderr": ""}
        request = self.make_request(url=f"/exports/{self.failed_export.uuid}/logs/", http_verb="get", request_user=self.admin_user)
        self.logs_view.kwargs = {"uuid": self.failed_export.uuid}
        response = self.logs_view(request)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.headers["content-type"], "application/json")

    @mock.patch.object(BaseAPI, "get_export_logs")
    @mock.patch.object(ExportViewSet, "get_object")
    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_get_logs_for_failed_export_api_error(self, mock_get_object, mock_logs_response):
        mock_get_object.return_value = self.failed_export
        mock_logs_response.side_effect = RequestException()
        request = self.make_request(url=f"/exports/{self.failed_export.uuid}/logs/", http_verb="get", request_user=self.admin_user)
        self.logs_view.kwargs = {"uuid": self.failed_export.uuid}
        response = self.logs_view(request)
        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIsNotNone(response.data)

    @mock.patch.object(BaseAPI, "get_export_logs")
    @mock.patch.object(ExportViewSet, "get_object")
    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_get_logs_for_failed_export_api_timeout(self, mock_get_object, mock_logs_response):
        mock_get_object.return_value = self.failed_export
        mock_logs_response.side_effect = TimeoutError()
        request = self.make_request(url=f"/exports/{self.failed_export.uuid}/logs/", http_verb="get", request_user=self.admin_user)
        self.logs_view.kwargs = {"uuid": self.failed_export.uuid}
        response = self.logs_view(request)
        self.assertEqual(response.status_code, status.HTTP_408_REQUEST_TIMEOUT)
        self.assertIsNotNone(response.data)

    @mock.patch.object(HadoopAPI, "get_export_logs")
    @mock.patch.object(ExportViewSet, "get_object")
    @override_settings(CELERY_TASK_ALWAYS_EAGER=True)
    def test_get_logs_for_export_failed_while_creating_its_db(self, mock_get_object, mock_logs_response):
        # such an export never reaches the export API, its logs come from the job that created the Hive DB
        export = Export.objects.create(
            output_format=self.export_type,
            owner=self.exporter_user,
            target_name="12345_09092023_151500",
            request_job_id="db_job_id",
            request_job_type=APIJobType.HIVE_DB_CREATE,
            request_job_status=JobStatus.failed,
        )
        mock_get_object.return_value = export
        mock_logs_response.return_value = {"status": APIJobStatus.FinishedWithError, "stdout": "", "stderr": ""}
        request = self.make_request(url=f"/exports/{export.uuid}/logs/", http_verb="get", request_user=self.admin_user)
        self.logs_view.kwargs = {"uuid": export.uuid}
        response = self.logs_view(request)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.headers["content-type"], "application/json")
        mock_logs_response.assert_called_once_with(job_id="db_job_id")

    @mock.patch.object(ExportViewSet, "get_object")
    def test_get_logs_for_export_missing_job_id(self, mock_get_object):
        export_missing_job_id = self.exports[0]
        mock_get_object.return_value = export_missing_job_id
        request = self.make_request(url=f"/exports/{export_missing_job_id.uuid}/logs/", http_verb="get", request_user=self.admin_user)
        self.logs_view.kwargs = {"uuid": export_missing_job_id.uuid}
        response = self.logs_view(request)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIsNotNone(response.data)

    @mock.patch.object(ExportViewSet, "get_object")
    def test_get_logs_for_finished_export(self, mock_get_object):
        mock_get_object.return_value = self.finished_export
        request = self.make_request(url=f"/exports/{self.finished_export.uuid}/logs/", http_verb="get", request_user=self.admin_user)
        self.logs_view.kwargs = {"uuid": self.finished_export.uuid}
        response = self.logs_view(request)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsNotNone(response.data)

    def call_download_view(self):
        request = self.make_request(url=self.download_url, http_verb="get", request_user=self.exporter_user)
        return self.download_view(request, uuid=self.finished_export.uuid)

    @mock.patch.object(ExportViewSet, "get_object")
    def test_successfully_download_export(self, mock_get_object):
        mock_get_object.return_value = self.finished_export
        with mock.patch.object(export_service, "download", return_value=StreamingHttpResponse(streaming_content=iter([b"chunk"]))):
            response = self.call_download_view()
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    @mock.patch.object(ExportViewSet, "get_object")
    def test_download_export_not_downloadable(self, mock_get_object):
        mock_get_object.return_value = self.finished_export
        with mock.patch.object(export_service, "download", side_effect=BadRequestError("not downloadable")):
            response = self.call_download_view()
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIsNotNone(response.data)

    @mock.patch.object(ExportViewSet, "get_object")
    def test_download_export_no_longer_available(self, mock_get_object):
        mock_get_object.return_value = self.finished_export
        with mock.patch.object(export_service, "download", side_effect=FilesNoLongerAvailable("files were cleaned")):
            response = self.call_download_view()
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIsNotNone(response.data)

    @mock.patch.object(ExportViewSet, "get_object")
    def test_download_export_with_unreachable_storage_provider(self, mock_get_object):
        # ref #3493: an unreachable namenode must not leak its address in the response
        mock_get_object.return_value = self.finished_export
        with mock.patch.object(export_service, "download", side_effect=HdfsServerUnreachable("No HDFS servers available: namenode-01")):
            response = self.call_download_view()
        self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertNotIn("namenode-01", response.data)

    @mock.patch.object(ExportViewSet, "get_object")
    def test_download_export_with_storage_provider_error(self, mock_get_object):
        mock_get_object.return_value = self.finished_export
        with mock.patch.object(export_service, "download", side_effect=StorageProviderException("file not found on namenode-01")):
            response = self.call_download_view()
        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertNotIn("namenode-01", response.data)

    def call_prefill_purpose_view(self, query="", request_user=None):
        url = f"{reverse(viewname=f'{self.view_root}-prefill-purpose')}{query}"
        request = self.make_request(url=url, http_verb="get", request_user=request_user or self.exporter_user)
        return self.view_set.as_view({"get": "prefill_purpose"})(request)

    def create_export_on_cohort(self, **export_data):
        export = Export.objects.create(output_format=self.export_type, owner=self.exporter_user, **export_data)
        ExportTable.objects.create(export=export, name="Patient", cohort_result_source=self.cohort_result)
        return export

    def test_prefill_purpose_with_project_details(self):
        export = self.create_export_on_cohort(purpose=ExportPurpose.INTERNAL_RESEARCH.value)
        ExportProjectDetails.objects.create(
            export=export,
            title="Project X",
            project_leader="Project leader",
            start_date="2026-06",
            end_date="2027",
            description="Research description",
            execution_condition=ExecutionCondition.OTHER.value,
            execution_condition_details="Internship report",
        )
        response = self.call_prefill_purpose_view(f"?cohort={self.cohort_result.uuid}")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.data,
            {
                "purpose": ExportPurpose.INTERNAL_RESEARCH.value,
                "project_details": {
                    "title": "Project X",
                    "project_leader": "Project leader",
                    "start_date": "2026-06",
                    "end_date": "2027",
                    "description": "Research description",
                    "execution_condition": ExecutionCondition.OTHER.value,
                    "execution_condition_details": "Internship report",
                },
            },
        )

    def test_prefill_purpose_with_another_purpose_has_no_details(self):
        self.create_export_on_cohort(purpose=ExportPurpose.CARE_SUPPORT.value)
        response = self.call_prefill_purpose_view(f"?cohort={self.cohort_result.uuid}")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, {"purpose": ExportPurpose.CARE_SUPPORT.value, "project_details": None})

    def test_prefill_purpose_without_reference_export(self):
        response = self.call_prefill_purpose_view(f"?cohort={self.cohort_result.uuid}")
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

    def test_prefill_purpose_on_the_cohort_of_another_user(self):
        response = self.call_prefill_purpose_view(f"?cohort={self.cohort_result.uuid}", request_user=self.datalabs_reader_user)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_prefill_purpose_without_cohort(self):
        self.assertEqual(self.call_prefill_purpose_view().status_code, status.HTTP_404_NOT_FOUND)

    def test_prefill_purpose_with_invalid_cohort_id(self):
        self.assertEqual(self.call_prefill_purpose_view("?cohort=not-a-uuid").status_code, status.HTTP_404_NOT_FOUND)
