from asgiref.sync import async_to_sync
from django.conf import settings
from django.test import RequestFactory, SimpleTestCase

from admin_cohort.services.auth import auth_service
from admin_cohort.services.ws_event_manager import WebsocketManager

AUTH_LOGGER = "admin_cohort.services.auth"
TOKEN = "not-a-jwt"


class TestAuthErrorLog(SimpleTestCase):
    """The log of a refused token must tell who sent it, without the token itself"""

    @staticmethod
    def build_request(path: str, **headers):
        headers = {"Authorization": f"Bearer {TOKEN}", settings.AUTHORIZATION_METHOD_HEADER: settings.JWT_AUTH_MODE, **headers}
        return RequestFactory().get(path, headers=headers)

    def get_http_error_log(self, path: str, **headers) -> str:
        with self.assertLogs(AUTH_LOGGER, level="ERROR") as logs:
            self.assertIsNone(auth_service.authenticate_http_request(self.build_request(path, **headers)))
        self.assertEqual(len(logs.records), 1)
        return logs.records[0].getMessage()

    def test_http_request_names_the_path_and_the_user_agent(self):
        message = self.get_http_error_log("/cohort/cohorts/", **{"User-Agent": "some-script/1.0"})
        self.assertEqual(message, "Error authenticating request: Not enough segments (GET '/cohort/cohorts/', User-Agent: 'some-script/1.0')")

    def test_http_request_without_user_agent(self):
        self.assertIn("User-Agent: '-'", self.get_http_error_log("/cohort/cohorts/"))

    def test_neither_the_token_nor_the_query_string_is_logged(self):
        message = self.get_http_error_log("/exports/?token=some-secret")
        self.assertNotIn(TOKEN, message)
        self.assertNotIn("some-secret", message)

    def test_values_sent_by_the_caller_are_kept_short_and_on_one_line(self):
        message = self.get_http_error_log("/a%0Afake-log-line/", **{"User-Agent": "x" * 5000})
        self.assertNotIn("\n", message)
        self.assertLess(len(message), 600)

    def test_ws_request_names_the_path_and_the_user_agent(self):
        consumer = WebsocketManager()
        consumer.scope = {"path": "/ws/", "headers": [(b"user-agent", b"some-browser/1.0")]}
        with self.assertLogs(AUTH_LOGGER, level="ERROR") as logs:
            self.assertIsNone(async_to_sync(consumer.authenticate_ws_request)(TOKEN, settings.JWT_AUTH_MODE, {}))
        self.assertIn("(WS '/ws/', User-Agent: 'some-browser/1.0')", logs.records[0].getMessage())
