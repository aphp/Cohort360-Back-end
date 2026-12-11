from unittest import mock
from unittest.mock import MagicMock

from requests import RequestException
from rest_framework import status

from admin_cohort.http_timeout import HTTP_REQUEST_TIMEOUT
from admin_cohort.tests.tests_tools import TestCaseWithDBs
from exporters.apis.hadoop_api import HadoopAPI


class TestInfraAPI(TestCaseWithDBs):
    def setUp(self):
        super().setUp()
        self.api_conf = {
            "HADOOP_API": {
                "API_URL": "https://hadoop-api.fr/api",
                "AUTH_TOKEN": "hadoop-token",
                "TASK_STATUS_ENDPOINT": "/hadoop/task_status",
                "CREATE_DB_ENDPOINT": "/hadoop/create_db",
                "ALTER_DB_ENDPOINT": "/hadoop/chown_db",
            },
        }
        with mock.patch("exporters.apis.base.ExportersConfig") as mock_exports_config:
            mock_exports_config.THIRD_PARTY_API_CONF = self.api_conf
            self.hadoop_api = HadoopAPI()

    @mock.patch("exporters.apis.base.requests")
    def test_get_export_job_status(self, mock_requests):
        mock_response = MagicMock()
        mock_response.status_code = status.HTTP_200_OK
        mock_response.json.return_value = {"task_status": "FinishedSuccessfully"}
        mock_requests.get.return_value = mock_response
        res = self.hadoop_api.get_export_logs(job_id="123456")
        self.assertIn("task_status", res)
        mock_requests.get.assert_called_once_with(
            url="https://hadoop-api.fr/api/hadoop/task_status",
            params={"task_uuid": "123456", "return_out_logs": True, "return_err_logs": True},
            headers={"auth-token": "hadoop-token"},
            timeout=HTTP_REQUEST_TIMEOUT,
        )

    @mock.patch("exporters.apis.base.requests")
    def test_get_db_creation_job_status(self, mock_requests):
        mock_response = MagicMock()
        mock_response.status_code = status.HTTP_200_OK
        mock_response.json.return_value = {"task_status": "Running"}
        mock_requests.get.return_value = mock_response
        res = self.hadoop_api.get_export_logs(
            job_id="123456",
        )
        self.assertIn("task_status", res)
        mock_requests.get.assert_called_once_with(
            url="https://hadoop-api.fr/api/hadoop/task_status",
            params={"task_uuid": "123456", "return_out_logs": True, "return_err_logs": True},
            headers={"auth-token": "hadoop-token"},
            timeout=HTTP_REQUEST_TIMEOUT,
        )

    @mock.patch("exporters.apis.hadoop_api.requests")
    def test_create_db(self, mock_requests):
        mock_response = MagicMock()
        mock_response.status_code = status.HTTP_200_OK
        mock_response.json.return_value = {"task_id": "123456"}
        mock_requests.post.return_value = mock_response
        task_id = self.hadoop_api.create_db(name="some_db_name", location="/dir1/dir2")
        self.assertEqual(task_id, "123456")
        mock_requests.post.assert_called_once_with(
            url="https://hadoop-api.fr/api/hadoop/create_db",
            params={"name": "some_db_name", "location": "/dir1/dir2", "if_not_exists": True},
            headers={"auth-token": "hadoop-token"},
            timeout=HTTP_REQUEST_TIMEOUT,
        )

    @mock.patch("exporters.apis.hadoop_api.requests")
    def test_change_db_ownership(self, mock_requests):
        mock_response = MagicMock()
        mock_response.status_code = status.HTTP_200_OK
        mock_response.json.return_value = {"status": "success", "ret_code": 0}
        mock_requests.post.return_value = mock_response
        self.hadoop_api.change_db_ownership(location="/dir1/dir2", db_user="future_owner")
        mock_requests.post.assert_called_once_with(
            url="https://hadoop-api.fr/api/hadoop/chown_db",
            params={"location": "/dir1/dir2", "uid": "future_owner", "gid": "hdfs", "recursive": True},
            headers={"auth-token": "hadoop-token"},
            timeout=HTTP_REQUEST_TIMEOUT,
        )

    @mock.patch("exporters.apis.hadoop_api.requests")
    def test_error_change_db_ownership(self, mock_requests):
        mock_response = MagicMock()
        mock_response.status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
        mock_response.text = "Internal Server Error"
        mock_response.json.return_value = {"status": "error", "ret_code": 1}
        mock_requests.post.return_value = mock_response
        with self.assertRaises(RequestException) as ctx:
            self.hadoop_api.change_db_ownership(location="/dir1/dir2", db_user="future_owner")
        # ref #3907: the status code used to be missing from the message
        self.assertEqual(str(ctx.exception), "HTTP 500: Internal Server Error")
        self.assertIs(ctx.exception.response, mock_response)

    @mock.patch("exporters.apis.hadoop_api.requests")
    def test_change_db_ownership_reports_a_failure_the_api_answered_with(self, mock_requests):
        mock_response = MagicMock()
        mock_response.status_code = status.HTTP_200_OK
        mock_response.json.return_value = {"status": "error", "ret_code": 1, "err": "chown: invalid user"}
        mock_requests.post.return_value = mock_response
        with self.assertRaises(RequestException) as ctx:
            self.hadoop_api.change_db_ownership(location="/dir1/dir2", db_user="future_owner")
        self.assertIn("chown: invalid user", str(ctx.exception))

    @mock.patch("exporters.apis.hadoop_api.requests")
    def test_change_db_ownership_raises_when_redirected_to_an_html_maintenance_page(self, mock_requests):
        mock_response = MagicMock()
        mock_response.status_code = status.HTTP_200_OK
        mock_response.text = "<html>Service en maintenance</html>"
        mock_response.json.side_effect = ValueError("Expecting value: line 1 column 1 (char 0)")
        mock_requests.post.return_value = mock_response
        with self.assertRaises(RequestException) as ctx:
            self.hadoop_api.change_db_ownership(location="/dir1/dir2", db_user="future_owner")
        self.assertEqual(str(ctx.exception), "HTTP 200: <html>Service en maintenance</html>")

    @mock.patch("exporters.apis.hadoop_api.requests")
    def test_create_db_raises_when_the_proxy_answers_with_an_html_error_page(self, mock_requests):
        # ref #3907: the job ID used to be read from any answer, even an error page
        mock_response = MagicMock()
        mock_response.status_code = status.HTTP_502_BAD_GATEWAY
        mock_response.text = "<html>502 Bad Gateway</html>"
        mock_requests.post.return_value = mock_response
        with self.assertRaises(RequestException) as ctx:
            self.hadoop_api.create_db(name="some_db_name", location="/dir1/dir2")
        self.assertEqual(str(ctx.exception), "HTTP 502: <html>502 Bad Gateway</html>")

    @mock.patch("exporters.apis.hadoop_api.requests")
    def test_create_db_raises_instead_of_returning_no_job_id(self, mock_requests):
        mock_response = MagicMock()
        mock_response.status_code = status.HTTP_200_OK
        mock_response.text = '{"status": "error"}'
        mock_response.json.return_value = {"status": "error"}
        mock_requests.post.return_value = mock_response
        with self.assertRaises(RequestException) as ctx:
            self.hadoop_api.create_db(name="some_db_name", location="/dir1/dir2")
        self.assertEqual(str(ctx.exception), 'no job ID in the response: HTTP 200: {"status": "error"}')
