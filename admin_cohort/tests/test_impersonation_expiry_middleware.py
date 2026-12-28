from datetime import timedelta
from unittest.mock import MagicMock

from django.conf import settings
from django.http import HttpResponse
from django.test import SimpleTestCase
from django.utils import timezone

from admin_cohort.middleware.impersonation_expiry_middleware import ImpersonationExpiryMiddleware


class ImpersonationExpiryMiddlewareTests(SimpleTestCase):
    def call(self, user):
        request = MagicMock(spec=["user"])
        request.user = user
        return ImpersonationExpiryMiddleware(lambda _: HttpResponse())(request)

    def test_impersonated_request_gets_the_seconds_left(self):
        user = MagicMock(impersonation_session=MagicMock(expiry_datetime=timezone.now() + timedelta(minutes=10)))
        seconds_left = int(self.call(user).headers[settings.IMPERSONATION_EXPIRES_IN_HEADER])
        self.assertTrue(595 <= seconds_left <= 600)

    def test_past_expiry_gives_zero(self):
        user = MagicMock(impersonation_session=MagicMock(expiry_datetime=timezone.now() - timedelta(minutes=1)))
        self.assertEqual(self.call(user).headers[settings.IMPERSONATION_EXPIRES_IN_HEADER], "0")

    def test_request_without_impersonation_gets_no_header(self):
        self.assertNotIn(settings.IMPERSONATION_EXPIRES_IN_HEADER, self.call(MagicMock(spec=["username"])).headers)

    def test_impersonation_without_session_gets_no_header(self):
        user = MagicMock(impersonation_session=None)
        self.assertNotIn(settings.IMPERSONATION_EXPIRES_IN_HEADER, self.call(user).headers)
