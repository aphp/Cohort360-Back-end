from typing import Callable
from unittest import mock
from unittest.mock import MagicMock

from django.test import override_settings

from exporters.notifications import (
    csv_export_received,
    csv_export_succeeded,
    hive_export_received,
    hive_export_succeeded,
    export_failed_notif_for_owner,
    export_failed_notif_for_admins,
    split_failure_reason,
)

from exporters.tasks import notify_export_received, notify_export_succeeded, notify_export_failed
from exporters.tests.base_test import ExportersTestBase


class TestNotifyingTasks(ExportersTestBase):
    def setUp(self) -> None:
        super().setUp()

    @mock.patch("exporters.tasks.push_email_notification")
    def check_appropriate_notification_was_called(self, task, task_args: dict, base_notification: Callable, mock_push_notif: MagicMock):
        mock_push_notif.return_value = None
        task(**task_args)
        mock_push_notif.assert_called()
        self.assertEqual(mock_push_notif.call_args.kwargs["base_notification"], base_notification)

    def test_notify_csv_export_received(self):
        self.check_appropriate_notification_was_called(notify_export_received, dict(export_id=self.csv_export.pk), csv_export_received)

    def test_notify_csv_export_succeeded(self):
        self.check_appropriate_notification_was_called(notify_export_succeeded, dict(export_id=self.csv_export.pk), csv_export_succeeded)

    def test_notify_hive_export_received(self):
        self.check_appropriate_notification_was_called(notify_export_received, dict(export_id=self.hive_export.pk), hive_export_received)

    def test_notify_hive_export_succeeded(self):
        self.check_appropriate_notification_was_called(notify_export_succeeded, dict(export_id=self.hive_export.pk), hive_export_succeeded)

    @mock.patch("exporters.tasks.push_email_notification")
    def test_notify_export_failed(self, mock_push_notif: MagicMock):
        mock_push_notif.return_value = None
        notify_export_failed(**dict(export_id=self.hive_export.pk, reason=""))
        mock_push_notif.assert_called()
        self.assertEqual(mock_push_notif.call_count, 2)
        self.assertIn(mock_push_notif.call_args.kwargs["base_notification"], [export_failed_notif_for_owner, export_failed_notif_for_admins])

    @mock.patch("exporters.tasks.logger")
    @mock.patch("exporters.tasks.push_email_notification", side_effect=Exception("boom"))
    def test_notify_export_received_logs_on_exception(self, _, mock_logger):
        notify_export_received(export_id=self.csv_export.pk)
        mock_logger.error.assert_called_once()

    @mock.patch("exporters.tasks.logger")
    @mock.patch("exporters.tasks.push_email_notification", side_effect=OSError("smtp down"))
    def test_notify_export_succeeded_logs_on_oserror(self, _, mock_logger):
        notify_export_succeeded(export_id=self.csv_export.pk)
        mock_logger.error.assert_called_once()

    @mock.patch("exporters.tasks.logger")
    @mock.patch("exporters.tasks.push_email_notification", side_effect=OSError("smtp down"))
    def test_notify_export_failed_logs_on_oserror(self, mock_push, mock_logger):
        notify_export_failed(export_id=self.hive_export.pk, reason="some reason")
        # both notify_export_owner and notify_admins should have tried and logged
        self.assertEqual(mock_push.call_count, 2)
        self.assertEqual(mock_logger.error.call_count, 2)

    @override_settings(EMAIL_SUBJECT_PREFIX="[PROD] ", ADMINS=[("Admin", "admin@example.com")])
    def test_admins_failure_email_subject_names_the_environment_and_the_cohort(self):
        # ref #3907: tell at a glance whether it is urgent (prod) and which cohort is concerned
        self.assertEqual(export_failed_notif_for_admins(cohort_id=123)["subject"], "[PROD] Demande d'export échouée - Cohorte 123")

    @override_settings(EMAIL_SUBJECT_PREFIX="[PROD] ", ADMINS=[("Admin", "admin@example.com")])
    def test_admins_failure_email_subject_without_cohort(self):
        self.assertEqual(export_failed_notif_for_admins(cohort_id=None)["subject"], "[PROD] Demande d'export échouée")

    def test_failure_reason_is_split_for_the_admins_email(self):
        step = "[DataExporter - lancement du job (POST /yaml)]"
        html = "<html>\n<h1>504 Gateway Time-out</h1>\n</html>"
        lost_job = "status unknown after 5 attempts: HTTP 502: Bad Gateway"
        subset_step = "[Query Executor - création de la sous-cohorte]"
        failed_subset = "Cohort subset `1` for table `note` has failed: Query Executor answered 504: Gateway Time-out"
        for reason, expected in (
            (f"{step} HTTP 504: {html}\n", (step, "HTTP 504", html)),
            (f"{step} HTTP 504: ", (step, "HTTP 504", "")),
            (f"{step} Read timed out", (step, "", "Read timed out")),
            (f"{step} {lost_job}", (step, "HTTP 502", lost_job)),
            (f"{subset_step} {failed_subset}", (subset_step, "HTTP 504", failed_subset)),
            ("no step [here]", ("", "", "no step [here]")),
            ("", ("", "", "")),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(tuple(split_failure_reason(reason).values()), expected)

    @override_settings(ADMINS=[("Admin", "admin@example.com")])
    def test_admins_failure_email_context_has_the_split_and_the_whole_reason(self):
        reason = "[Hadoop API - droits sur la base] HTTP 500: some body"
        context = export_failed_notif_for_admins(error_message=reason)["context"]
        self.assertEqual(context["error_message"], reason)
        self.assertEqual(context["error_step"], "[Hadoop API - droits sur la base]")
        self.assertEqual(context["error_code"], "HTTP 500")
        self.assertEqual(context["error_details"], "some body")
        self.assertTrue(context["error_description"].startswith("Le service a rencontré une erreur interne."))
