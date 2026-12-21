from unittest.mock import MagicMock

from django.test import SimpleTestCase
from requests import RequestException
from rest_framework import status

from exporters.enums import ExportThirdPartyStep
from exporters.exceptions import ExportThirdPartyError


class TestExportThirdPartyError(SimpleTestCase):
    @staticmethod
    def error_with_status(status_code: int) -> RequestException:
        response = MagicMock()
        response.status_code = status_code
        return RequestException(f"HTTP {status_code}: some body", response=response)

    def test_message_names_the_service_and_the_step(self):
        # ref #3907: the admins must know, without reading the code, which service and which step failed
        error = ExportThirdPartyError(step=ExportThirdPartyStep.EXPORT_REQUEST, cause=self.error_with_status(status.HTTP_502_BAD_GATEWAY))
        self.assertEqual(str(error), "[DataExporter - lancement du job (POST /yaml)] HTTP 502: some body")

    def test_message_names_the_tracked_job(self):
        # ticket example: "[DataExporter - suivi du job <id> (GET /task_status)] statut failed"
        error = ExportThirdPartyError(ExportThirdPartyStep.EXPORT_JOB_TRACKING, RequestException("status failed"), job_id="job-id")
        self.assertEqual(str(error), "[DataExporter - suivi du job job-id (GET /task_status)] status failed")

    def test_keeps_the_response_of_the_cause(self):
        cause = self.error_with_status(status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertIs(ExportThirdPartyError(step=ExportThirdPartyStep.DATALAB_RIGHTS, cause=cause).response, cause.response)
