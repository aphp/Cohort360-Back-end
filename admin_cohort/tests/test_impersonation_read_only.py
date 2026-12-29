from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.core import mail
from django.http import HttpResponse, StreamingHttpResponse
from django.urls import resolve, reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from accesses.models import Access, Perimeter, Role
from admin_cohort.auth.impersonation import ALLOWED_WRITES, DENIED_READS
from admin_cohort.models import User
from admin_cohort.tests.tests_tools import TestCaseWithDBs, new_user_and_profile
from admin_cohort.types import JobStatus
from cohort.models import CohortResult, DatedMeasure, FeasibilityStudy, FhirFilter, Folder, Request, RequestQuerySnapshot, RequestRefreshSchedule
from exports.models import Export

CANCEL_COUNTS_TASK = "cohort.services.dated_measure.cancel_previous_count_jobs.apply_async"
COUNT_TASK = "cohort.services.dated_measure.count_cohort.apply_async"


class ImpersonationReadOnlyTests(TestCaseWithDBs):
    """The requests go through the real authentication: `force_authenticate` would skip the impersonation."""

    def setUp(self):
        super().setUp()
        perimeter = Perimeter.objects.create(name="APHP", local_id="1", cohort_id="1")
        self.admin, admin_profile = new_user_and_profile()
        self.target, target_profile = new_user_and_profile()
        for profile, role in (
            (admin_profile, Role.objects.create(name="ADMIN", right_full_admin=True)),
            (target_profile, Role.objects.create(name="EXPORTER", right_export_csv_xlsx_nominative=True)),
        ):
            Access.objects.create(
                profile=profile, perimeter=perimeter, role=role, start_datetime=timezone.now(), end_datetime=timezone.now() + timedelta(days=1)
            )
        self.folder = Folder.objects.create(name="Folder", owner=self.target)
        self.request = Request.objects.create(name="Request", owner=self.target, parent_folder=self.folder)
        self.snapshot = RequestQuerySnapshot.objects.create(owner=self.target, request=self.request, serialized_query="{}")
        self.dated_measure = DatedMeasure.objects.create(owner=self.target, request_query_snapshot=self.snapshot, measure=10)
        self.cohort = CohortResult.objects.create(
            name="Cohort", owner=self.target, request_query_snapshot=self.snapshot, dated_measure=self.dated_measure, group_id="123"
        )
        self.sample = CohortResult.objects.create(
            name="Sample",
            owner=self.target,
            request_query_snapshot=self.snapshot,
            dated_measure=self.dated_measure,
            parent_cohort=self.cohort,
            sampling_ratio=0.5,
        )
        self.fhir_filter = FhirFilter.objects.create(name="Filter", owner=self.target, fhir_resource="Patient", fhir_version="4", filter="a=b")
        self.study = FeasibilityStudy.objects.create(owner=self.target, request_query_snapshot=self.snapshot)
        self.schedule = RequestRefreshSchedule.objects.create(owner=self.target, request_snapshot=self.snapshot, refresh_time="10:00")
        self.export = Export.objects.create(
            output_format="csv", owner=self.target, target_name="12345_09092023_151500", nominative=True, request_job_status=JobStatus.finished
        )
        self.count_payload = {"request_query_snapshot_id": str(self.snapshot.pk), "request_id": str(self.request.pk)}

    @staticmethod
    def get_client(user: User, impersonated: User | None = None, token: AccessToken | None = None) -> APIClient:
        token = token or AccessToken.for_user(user)
        headers = {"Authorization": f"Bearer {token}", settings.AUTHORIZATION_METHOD_HEADER: settings.JWT_AUTH_MODE}
        if impersonated is not None:
            headers[settings.IMPERSONATING_HEADER] = impersonated.username
        return APIClient(headers=headers)

    @property
    def impersonating_client(self) -> APIClient:
        return self.get_client(self.admin, impersonated=self.target)

    @staticmethod
    def snapshot_db() -> dict:
        models = (
            User,
            Folder,
            Request,
            RequestQuerySnapshot,
            DatedMeasure,
            CohortResult,
            FhirFilter,
            FeasibilityStudy,
            RequestRefreshSchedule,
            Export,
        )
        return {model: list(model.objects.order_by("pk").values()) for model in models}

    def assert_read_only_error(self, response):
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN, response.content)
        self.assertEqual(response.json()["code"], "impersonation_read_only")
        self.assertTrue(response.json()["detail"])

    def assert_all_refused(self, calls):
        before = self.snapshot_db()
        for method, url, data in calls:
            with self.subTest(method=method, url=url), self.captureOnCommitCallbacks() as callbacks:
                self.assert_read_only_error(getattr(self.impersonating_client, method)(url, data, format="json"))
                self.assertEqual(callbacks, [])
        self.assertEqual(self.snapshot_db(), before)

    def test_writes_are_refused(self):
        self.assert_all_refused(
            [
                ("post", "/cohort/folders/", {"name": "New"}),
                ("patch", f"/cohort/folders/{self.folder.pk}/", {"name": "New"}),
                ("delete", f"/cohort/folders/{self.folder.pk}/", None),
                ("post", f"/cohort/folders/{self.folder.pk}/requests/", {"name": "New"}),
                ("post", "/cohort/requests/", {"name": "New", "parent_folder": str(self.folder.pk)}),
                ("patch", f"/cohort/requests/{self.request.pk}/", {"name": "New"}),
                ("delete", f"/cohort/requests/{self.request.pk}/", None),
                ("post", "/cohort/request-query-snapshots/", {"previous_snapshot": str(self.snapshot.pk), "serialized_query": '{"a": 1}'}),
                ("patch", f"/cohort/request-query-snapshots/{self.snapshot.pk}/", {"name": "New"}),
                ("post", f"/cohort/request-query-snapshots/{self.snapshot.pk}/share/", {"recipients": self.admin.pk}),
                ("patch", f"/cohort/dated-measures/{self.dated_measure.pk}/", {"measure": 1}),
                ("post", "/cohort/cohorts/", {"name": "New", "dated_measure_id": str(self.dated_measure.pk)}),
                ("post", "/cohort/cohorts/", {"name": "New", "parent_cohort": str(self.cohort.pk), "sampling_ratio": 0.1}),
                ("patch", f"/cohort/cohorts/{self.cohort.pk}/", {"name": "New"}),
                ("delete", f"/cohort/cohorts/{self.cohort.pk}/", None),
                ("delete", f"/cohort/cohorts/{self.cohort.pk},{self.sample.pk}/", None),
                ("post", "/cohort/fhir-filters/", {"name": "New", "fhir_resource": "Patient", "fhir_version": "4", "filter": "a=c"}),
                ("patch", f"/cohort/fhir-filters/{self.fhir_filter.pk}/", {"name": "New"}),
                ("delete", f"/cohort/fhir-filters/{self.fhir_filter.pk}/", None),
                ("delete", "/cohort/fhir-filters/delete_multiple/", {"uuids": [str(self.fhir_filter.pk)]}),
                ("post", "/cohort/feasibility-studies/", {"request_query_snapshot_id": str(self.snapshot.pk)}),
                ("post", "/cohort/refresh-schedules/", {"request_snapshot": str(self.snapshot.pk), "refresh_time": "11:00"}),
                ("patch", f"/cohort/refresh-schedules/{self.schedule.pk}/", {"refresh_time": "11:00"}),
                ("delete", f"/cohort/refresh-schedules/{self.schedule.pk}/", None),
                ("patch", "/users/me/onboarding/", {"onboarding_step": 1}),
                ("post", "/users/me/onboarding/charter/", None),
            ]
        )

    def test_exports_are_refused(self):
        # real return values: without the refusal, a MagicMock in a response would be serialized endlessly
        with mock.patch.multiple(
            "exports.views.export.export_service",
            proceed_with_export=mock.Mock(return_value=None),
            retry=mock.Mock(return_value=None),
            create_export_download_token=mock.Mock(return_value="token"),
            download=mock.Mock(return_value=HttpResponse()),
        ):
            self.assert_all_refused(
                [
                    ("post", "/exports/", {"output_format": "csv", "nominative": True, "motivation": "test"}),
                    ("post", f"/exports/{self.export.pk}/retry/", None),
                    ("post", f"/exports/{self.export.pk}/relaunch/", None),
                    ("post", f"/exports/{self.export.pk}/download-token/", None),
                    ("get", f"/exports/{self.export.pk}/download/", None),
                ]
            )
        self.assertEqual(mail.outbox, [])

    def test_consultations_are_allowed(self):
        for url, expected in (
            ("/cohort/folders/", self.folder),
            ("/cohort/requests/", self.request),
            ("/cohort/cohorts/", self.cohort),
            ("/cohort/cohorts/", self.sample),
            ("/cohort/fhir-filters/", self.fhir_filter),
            ("/exports/", self.export),
        ):
            with self.subTest(url=url, expected=expected):
                response = self.impersonating_client.get(url)
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertIn(str(expected.pk), [result["uuid"] for result in response.json()["results"]])
                response = self.impersonating_client.get(f"{url}{expected.pk}/")
                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertEqual(response.json()["uuid"], str(expected.pk))
        response = self.impersonating_client.get(f"/cohort/request-query-snapshots/{self.snapshot.pk}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    @mock.patch(COUNT_TASK)
    @mock.patch(CANCEL_COUNTS_TASK)
    def test_count_is_allowed_and_keeps_the_running_counts(self, mock_cancel, mock_count):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.impersonating_client.post("/cohort/dated-measures/", self.count_payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        mock_count.assert_called_once()
        mock_cancel.assert_not_called()

    def test_count_result_cannot_be_written(self):
        payload = {**self.count_payload, "measure": 999, "extra": {"a": 1}, "request_job_status": JobStatus.finished}
        response = self.impersonating_client.post("/cohort/dated-measures/", payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        dated_measure = DatedMeasure.objects.get(pk=response.json()["uuid"])
        self.assertEqual(dated_measure.owner, self.target)
        self.assertIsNone(dated_measure.measure)
        self.assertIsNone(dated_measure.extra)
        self.assertNotEqual(dated_measure.request_job_status, JobStatus.finished)

    @mock.patch("admin_cohort.views.auth.auth_service.logout")
    def test_logout_is_allowed(self, mock_logout):
        response = self.impersonating_client.post("/auth/logout/", {"refresh_token": "token"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        mock_logout.assert_called_once()

    @mock.patch(COUNT_TASK)
    @mock.patch(CANCEL_COUNTS_TASK)
    def test_unchanged_without_impersonation(self, mock_cancel, mock_count):
        client = self.get_client(self.target)
        with self.captureOnCommitCallbacks(execute=True):
            response = client.post("/cohort/dated-measures/", self.count_payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        mock_count.assert_called_once()
        mock_cancel.assert_called_once()

        response = client.patch(f"/cohort/requests/{self.request.pk}/", {"name": "New"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.request.refresh_from_db()
        self.assertEqual(self.request.name, "New")
        self.assertEqual(client.delete(f"/cohort/fhir-filters/{self.fhir_filter.pk}/").status_code, status.HTTP_204_NO_CONTENT)

        file = StreamingHttpResponse(streaming_content=iter([b"chunk"]))
        with mock.patch("exports.views.export.export_service.download", return_value=file):
            self.assertEqual(client.get(f"/exports/{self.export.pk}/download/").status_code, status.HTTP_200_OK)

    def test_expired_token_is_not_authenticated(self):
        token = AccessToken.for_user(self.admin)
        token.set_exp(from_time=timezone.now() - timedelta(days=2), lifetime=timedelta(minutes=1))
        url, data = f"/cohort/requests/{self.request.pk}/", {"name": "New"}
        response = self.get_client(self.admin, impersonated=self.target, token=token).patch(url, data, format="json")
        expected = self.get_client(self.target, token=token).patch(url, data, format="json")
        self.assertEqual((response.status_code, response.json()), (expected.status_code, expected.json()))
        self.assertNotIn("code", response.json())

    def test_listed_routes_exist(self):
        for view_name in {name for _, name in ALLOWED_WRITES} | DENIED_READS:
            with self.subTest(view_name=view_name):
                kwargs = {"uuid": self.export.pk} if view_name in DENIED_READS else {}
                self.assertEqual(resolve(reverse(view_name, kwargs=kwargs)).view_name, view_name)
