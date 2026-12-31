from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.test import override_settings
from django.utils import timezone

from accesses.models import ImpersonationSession
from accesses.services.impersonation import impersonation_service
from accesses.tests.base import AccessesAppTestsBase


@override_settings(IMPERSONATION_INACTIVITY_TIMEOUT=15, IMPERSONATION_SESSION_REQUIRED=True, PORTHAB_RIGHTS_ENABLED=False)
class ImpersonationViewsTests(AccessesAppTestsBase):
    def setUp(self):
        super().setUp()
        self.admin = self.user_y
        self.create_new_access_for_user(profile=self.profile_y, role=self.role_full_admin, perimeter=self.aphp)
        self.target = self.user_z

    def post(self, url, data=None, as_user=None, impersonating=None):
        headers = {"HTTP_AUTHORIZATION": "Bearer some_token", f"HTTP_{settings.AUTHORIZATION_METHOD_HEADER}": settings.JWT_AUTH_MODE}
        if impersonating:
            headers["HTTP_X_IMPERSONATE"] = impersonating
        with mock.patch("admin_cohort.services.auth.JWTAuth.authenticate", return_value=(as_user or self.admin).username):
            return self.client.post(url, data or {}, content_type="application/json", **headers)

    def start(self, username=None, **kwargs):
        return self.post("/accesses/impersonation/start/", {"username": username or self.target.username}, **kwargs)

    def stop(self, **kwargs):
        return self.post("/accesses/impersonation/stop/", **kwargs)

    def expire(self, session):
        ImpersonationSession.objects.filter(pk=session.pk).update(expiry_datetime=timezone.now() - timedelta(minutes=1))

    # start

    def test_start_opens_a_session_and_gives_the_seconds_left(self):
        response = self.start()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["impersonated"], self.target.username)
        self.assertGreater(int(response.headers[settings.IMPERSONATION_EXPIRES_IN_HEADER]), 14 * 60)
        self.assertIsNotNone(impersonation_service.get_valid_session(self.admin, self.target.username))

    def test_start_without_the_right_is_refused(self):
        response = self.start(as_user=self.user_t)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(ImpersonationSession.objects.exists())

    def test_start_on_an_unknown_user_is_a_404(self):
        self.assertEqual(self.start(username="unknown_user").status_code, 404)

    def test_start_revokes_the_previous_session(self):
        previous = impersonation_service.start(self.admin, self.user_t)
        self.start()
        previous.refresh_from_db()
        self.assertIsNotNone(previous.revoked_datetime)

    def test_start_while_impersonating_acts_as_the_admin(self):
        previous = impersonation_service.start(self.admin, self.user_t)
        self.expire(previous)
        response = self.start(impersonating=self.user_t.username)
        self.assertEqual(response.status_code, 201)
        self.assertIsNotNone(impersonation_service.get_valid_session(self.admin, self.target.username))

    # stop

    def test_stop_revokes_the_session(self):
        session = impersonation_service.start(self.admin, self.target)
        response = self.stop()
        self.assertEqual(response.status_code, 204)
        session.refresh_from_db()
        self.assertIsNotNone(session.revoked_datetime)

    def test_stop_without_session_succeeds(self):
        self.assertEqual(self.stop().status_code, 204)

    def test_stop_with_an_expired_session_and_the_header_succeeds(self):
        session = impersonation_service.start(self.admin, self.target)
        self.expire(session)
        self.assertEqual(self.stop(impersonating=self.target.username).status_code, 204)

    # logout

    def test_logout_revokes_the_session(self):
        session = impersonation_service.start(self.admin, self.target)
        self.assertEqual(self.post("/auth/logout/", impersonating=self.target.username).status_code, 200)
        session.refresh_from_db()
        self.assertIsNotNone(session.revoked_datetime)

    def test_logout_with_an_expired_session_and_the_header_succeeds(self):
        session = impersonation_service.start(self.admin, self.target)
        self.expire(session)
        self.assertEqual(self.post("/auth/logout/", impersonating=self.target.username).status_code, 200)
