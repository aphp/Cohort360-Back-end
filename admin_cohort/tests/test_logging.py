import unittest
from unittest.mock import MagicMock

from django.conf import settings

from admin_cohort.middleware.context_request_middleware import context_request
from admin_cohort.tools.logging import RequestHeadersInterceptorFilter


def make_user(username, impersonator=None, is_anonymous=False):
    return MagicMock(username=username, impersonator=impersonator, is_anonymous=is_anonymous)


class RequestHeadersInterceptorFilterTests(unittest.TestCase):
    def tearDown(self):
        context_request.set(None)

    def metadata(self, user, impersonating=None):
        request = MagicMock(user=user, META={})
        request.headers = {settings.IMPERSONATING_HEADER: impersonating} if impersonating else {}
        context_request.set(request)
        record = MagicMock()
        RequestHeadersInterceptorFilter().filter(record)
        return record.request_metadata

    def test_logs_the_user(self):
        self.assertEqual(self.metadata(make_user("alice"))["user_id"], "alice")

    def test_logs_the_real_admin_and_the_impersonated_user_when_impersonating(self):
        metadata = self.metadata(make_user("bob", impersonator=make_user("alice")), impersonating="bob")
        self.assertEqual((metadata["user_id"], metadata["impersonating"]), ("alice", "bob"))

    def test_logs_no_user_for_an_anonymous_request(self):
        self.assertFalse(self.metadata(make_user("", is_anonymous=True))["user_id"])

    def test_logs_nothing_outside_a_request(self):
        record = MagicMock()
        RequestHeadersInterceptorFilter().filter(record)
        self.assertEqual(record.request_metadata, {})
