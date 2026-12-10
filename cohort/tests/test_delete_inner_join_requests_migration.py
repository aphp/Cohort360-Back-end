import importlib
import json

from django.apps import apps as django_apps
from django.test import TestCase

from admin_cohort.models import User
from cohort.models import CohortResult, DatedMeasure, FeasibilityStudy, Folder, Request, RequestQuerySnapshot, RequestRefreshSchedule

MIGRATION = "cohort.migrations.0030_soft_delete_inner_join_requests"

INNER_JOIN_QUERY = json.dumps({"version": "v1.7.0", "_type": "InnerJoin", "child": [{"_type": "resource", "resourceType": "Patient"}]})
CURRENT_QUERY = json.dumps({"version": "v1.7.0", "_type": "request", "request": {"_type": "andGroup", "criteria": []}})


class DeleteInnerJoinRequestsMigrationTests(TestCase):
    def setUp(self):
        self.migration = importlib.import_module(MIGRATION)
        self.user = User.objects.create(username="1234567", firstname="John", lastname="Doe", email="john.doe@aphp.fr")
        self.folder = Folder.objects.create(owner=self.user, name="folder")

    def create_request(self, *queries: str) -> Request:
        request = Request.objects.create(owner=self.user, name="request", parent_folder=self.folder)
        for query in queries:
            RequestQuerySnapshot.objects.create(owner=self.user, request=request, serialized_query=query)
        return request

    def run_migration(self):
        self.migration.soft_delete_inner_join_requests(django_apps, None)

    def assert_deleted(self, obj):
        self.assertIsNotNone(type(obj)._base_manager.get(pk=obj.pk).deleted, obj)

    def assert_active(self, obj):
        self.assertIsNone(type(obj)._base_manager.get(pk=obj.pk).deleted, obj)

    def test_request_with_only_inner_join_snapshots_is_soft_deleted_with_its_content(self):
        request = self.create_request(INNER_JOIN_QUERY, INNER_JOIN_QUERY)
        snapshot = request.query_snapshots.first()
        dated_measure = DatedMeasure.objects.create(owner=self.user, request_query_snapshot=snapshot)

        self.run_migration()

        for obj in [request, *RequestQuerySnapshot.all_objects.filter(request=request), dated_measure]:
            self.assert_deleted(obj)
        self.assert_active(self.folder)

    def test_request_with_a_current_snapshot_is_kept(self):
        request = self.create_request(INNER_JOIN_QUERY, CURRENT_QUERY)

        self.run_migration()

        self.assert_active(request)
        for snapshot in request.query_snapshots.all():
            self.assert_active(snapshot)

    def test_request_with_a_cohort_is_kept(self):
        request = self.create_request(INNER_JOIN_QUERY)
        snapshot = request.query_snapshots.get()
        cohort = CohortResult.objects.create(owner=self.user, request_query_snapshot=snapshot)

        self.run_migration()

        self.assert_active(request)
        self.assert_active(snapshot)
        self.assert_active(cohort)

    def test_request_with_a_feasibility_study_or_a_refresh_schedule_is_kept(self):
        with_study = self.create_request(INNER_JOIN_QUERY)
        FeasibilityStudy.objects.create(owner=self.user, request_query_snapshot=with_study.query_snapshots.get())
        with_schedule = self.create_request(INNER_JOIN_QUERY)
        RequestRefreshSchedule.objects.create(owner=self.user, request_snapshot=with_schedule.query_snapshots.get(), refresh_time="10:00")

        self.run_migration()

        self.assert_active(with_study)
        self.assert_active(with_schedule)

    def test_current_snapshot_of_a_deleted_subset_cohort_still_counts(self):
        request = self.create_request(INNER_JOIN_QUERY, CURRENT_QUERY)
        subset_snapshot = request.query_snapshots.get(serialized_query=CURRENT_QUERY)
        CohortResult.objects.create(owner=self.user, request_query_snapshot=subset_snapshot, is_subset=True).delete()

        self.run_migration()

        self.assert_active(request)

    def test_other_requests_are_kept(self):
        current = self.create_request(CURRENT_QUERY)
        without_snapshot = self.create_request()
        unreadable = self.create_request("InnerJoin")
        nested = self.create_request(json.dumps({"_type": "request", "request": {"_type": "InnerJoin"}}))

        self.run_migration()

        for request in [current, without_snapshot, unreadable, nested]:
            self.assert_active(request)

    def test_deleted_snapshots_are_ignored_and_left_as_they_were(self):
        request = self.create_request(INNER_JOIN_QUERY, CURRENT_QUERY)
        old_snapshot = request.query_snapshots.get(serialized_query=CURRENT_QUERY)
        old_snapshot.delete()
        deleted_at = RequestQuerySnapshot.all_objects.get(pk=old_snapshot.pk).deleted

        self.run_migration()
        self.assert_deleted(request)
        self.migration.restore_inner_join_requests(django_apps, None)

        self.assert_active(request)
        self.assertEqual(deleted_at, RequestQuerySnapshot.all_objects.get(pk=old_snapshot.pk).deleted)

    def test_reverse_restores_everything_the_migration_deleted(self):
        request = self.create_request(INNER_JOIN_QUERY)
        snapshot = request.query_snapshots.get()
        dated_measure = DatedMeasure.objects.create(owner=self.user, request_query_snapshot=snapshot)

        self.run_migration()
        self.migration.restore_inner_join_requests(django_apps, None)

        for obj in [request, snapshot, dated_measure]:
            self.assert_active(obj)

    def test_deleted_requests_are_logged(self):
        request = self.create_request(INNER_JOIN_QUERY)

        with self.assertLogs(MIGRATION, level="INFO") as logs:
            self.run_migration()

        self.assertIn(str(request.uuid), "\n".join(logs.output))
