import json
from unittest import mock
from unittest.mock import MagicMock
import uuid

from django.test import TestCase
from requests import ReadTimeout, RequestException
from rest_framework import status

from admin_cohort.http_timeout import HTTP_REQUEST_TIMEOUT
from exporters.apis.export_api import ExportAPI
from exporters.enums import ExportTypes


class TestExportAPI(TestCase):
    def setUp(self):
        super().setUp()
        self.api_conf = {
            "EXPORT_API": {
                "API_URL": "https://export-api.fr/api",
                "AUTH_TOKEN": "export-token",
                "TASK_STATUS_ENDPOINT": "/task_status",
            },
        }
        with mock.patch("exporters.apis.base.ExportersConfig") as mock_exports_config:
            mock_exports_config.THIRD_PARTY_API_CONF = self.api_conf
            self.export_api = ExportAPI()

    @mock.patch("exporters.apis.export_api.requests")
    def test_launch_export_csv(self, mock_requests):
        mock_response = MagicMock()
        mock_response.status_code = status.HTTP_200_OK
        mock_response.json.return_value = {"task_id": "123456"}
        mock_requests.post.return_value = mock_response
        params = {"export_type": ExportTypes.CSV.value, "api_param": "value"}
        task_id = self.export_api.launch_export(export_id=uuid.uuid4(), params=params)
        self.assertEqual(task_id, "123456")
        mock_requests.post.assert_called_once()

    @mock.patch("exporters.apis.export_api.requests")
    def test_launch_export_hive(self, mock_requests):
        mock_response = MagicMock()
        mock_response.status_code = status.HTTP_200_OK
        mock_response.json.return_value = {"task_id": "123456"}
        mock_requests.post.return_value = mock_response
        params = {"export_type": ExportTypes.HIVE.value, "api_param": "value"}
        task_id = self.export_api.launch_export(export_id=uuid.uuid4(), params=params)
        self.assertEqual(task_id, "123456")
        mock_requests.post.assert_called_once()

    @staticmethod
    def mock_launch_response(mock_requests, status_code: int, text: str, json_value=None):
        mock_response = MagicMock()
        mock_response.status_code = status_code
        mock_response.text = text
        if json_value is None:
            mock_response.json.side_effect = ValueError("Expecting value: line 1 column 1 (char 0)")
        else:
            mock_response.json.return_value = json_value
        mock_requests.post.return_value = mock_response

    def assert_launch_export_raises(self, *expected_parts: str):
        with self.assertRaises(RequestException) as ctx:
            self.export_api.launch_export(export_id=uuid.uuid4(), params={})
        for part in expected_parts:
            self.assertIn(part, str(ctx.exception))
        return str(ctx.exception)

    @mock.patch("exporters.apis.export_api.requests")
    def test_launch_export_raises_when_the_proxy_answers_with_an_html_error_page(self, mock_requests):
        # ref #3907: the export API is down, the proxy in front of it answers with an HTML page.
        # It used to end in a cryptic "Expecting value" message, without the status code
        self.mock_launch_response(mock_requests, status.HTTP_502_BAD_GATEWAY, "<html>502 Bad Gateway</html>")
        self.assert_launch_export_raises("HTTP 502", "<html>502 Bad Gateway</html>")

    @mock.patch("exporters.apis.export_api.requests")
    def test_launch_export_error_keeps_only_an_excerpt_of_a_long_response(self, mock_requests):
        # ref #3907: the ticket asks for an excerpt of the response, not a whole proxy error page
        page = "<html>" + "x" * 2000 + "</html>"
        self.mock_launch_response(mock_requests, status.HTTP_502_BAD_GATEWAY, page)
        message = self.assert_launch_export_raises("HTTP 502", page[:500] + "…")
        self.assertNotIn("</html>", message)

    @mock.patch("exporters.apis.export_api.requests")
    def test_launch_export_raises_when_the_api_rejects_the_request(self, mock_requests):
        # the JSON error body used to be returned as if it were a job ID
        body = {"detail": "invalid yaml"}
        self.mock_launch_response(mock_requests, status.HTTP_400_BAD_REQUEST, json.dumps(body), body)
        self.assert_launch_export_raises("HTTP 400", "invalid yaml")

    @mock.patch("exporters.apis.export_api.requests")
    def test_launch_export_raises_when_redirected_to_an_html_maintenance_page(self, mock_requests):
        # the proxy redirects to a maintenance page: requests follows it and gets a 200 with HTML, not a job
        self.mock_launch_response(mock_requests, status.HTTP_200_OK, "<html>Service en maintenance</html>")
        self.assert_launch_export_raises("no job ID in the response", "HTTP 200", "Service en maintenance")

    @mock.patch("exporters.apis.export_api.requests")
    def test_launch_export_raises_when_the_api_reports_its_error_inside_a_200(self, mock_requests):
        # some APIs answer 200 and put the error in the body (the Hadoop API does)
        body = {"status": "error", "message": "queue is full"}
        self.mock_launch_response(mock_requests, status.HTTP_200_OK, json.dumps(body), body)
        self.assert_launch_export_raises("no job ID in the response", "HTTP 200", "queue is full")

    @mock.patch("exporters.apis.export_api.requests")
    def test_launch_export_lets_timeout_error_through_unchanged(self, mock_requests):
        # no response at all: the requests error is already readable and must reach the email as is
        mock_requests.post.side_effect = ReadTimeout("Read timed out. (read timeout=60)")
        self.assert_launch_export_raises("Read timed out")

    @mock.patch("exporters.apis.base.requests")
    def test_get_export_logs(self, mock_requests):
        mock_response = MagicMock()
        mock_response.status_code = status.HTTP_200_OK
        mock_response.json.return_value = {"task_status": "FinishedSuccessfully"}
        mock_requests.get.return_value = mock_response
        res = self.export_api.get_export_logs(job_id="123456")
        self.assertIn("task_status", res)
        mock_requests.get.assert_called_once_with(
            url="https://export-api.fr/api/task_status",
            params={"task_uuid": "123456", "return_out_logs": True, "return_err_logs": True},
            headers={"auth-token": "export-token"},
            timeout=HTTP_REQUEST_TIMEOUT,
        )

    @mock.patch("exporters.apis.base.requests")
    def test_get_export_logs_raises_when_the_proxy_answers_with_an_html_error_page(self, mock_requests):
        # ref #3907: the error body used to be read as the job status, without the status code
        mock_response = MagicMock()
        mock_response.status_code = status.HTTP_502_BAD_GATEWAY
        mock_response.text = "<html>502 Bad Gateway</html>"
        mock_requests.get.return_value = mock_response
        with self.assertRaises(RequestException) as ctx:
            self.export_api.get_export_logs(job_id="123456")
        self.assertIn("HTTP 502: <html>502 Bad Gateway</html>", str(ctx.exception))

    @mock.patch("exporters.apis.base.requests")
    def test_get_export_logs_raises_when_redirected_to_an_html_maintenance_page(self, mock_requests):
        mock_response = MagicMock()
        mock_response.status_code = status.HTTP_200_OK
        mock_response.text = "<html>Service en maintenance</html>"
        mock_response.json.side_effect = ValueError("Expecting value: line 1 column 1 (char 0)")
        mock_requests.get.return_value = mock_response
        with self.assertRaises(RequestException) as ctx:
            self.export_api.get_export_logs(job_id="123456")
        self.assertIn("HTTP 200: <html>Service en maintenance</html>", str(ctx.exception))
