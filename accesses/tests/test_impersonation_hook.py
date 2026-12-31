from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.test import override_settings
from django.utils import timezone
from rest_framework.views import exception_handler

from accesses.exceptions import ImpersonationSessionInvalid
from accesses.models import ImpersonationSession, Role
from accesses.services.impersonation import impersonation_service
from accesses.tests.base import AccessesAppTestsBase, full_admin_role_definition
from accesses.utils import impersonate_hook


@override_settings(IMPERSONATION_INACTIVITY_TIMEOUT=15, IMPERSONATION_SESSION_REQUIRED=True, PORTHAB_RIGHTS_ENABLED=False)
class ImpersonationHookWithRequiredSessionTests(AccessesAppTestsBase):
    def setUp(self):
        super().setUp()
        self.admin = self.user_y
        self.create_new_access_for_user(profile=self.profile_y, role=self.role_full_admin, perimeter=self.aphp)
        self.target = self.user_z

    def header(self, username=None):
        return {"X-Impersonate": username or self.target.username}

    def test_without_header_the_user_is_unchanged(self):
        self.assertEqual(impersonate_hook(self.admin, {}), self.admin)

    def test_header_with_a_valid_session_impersonates(self):
        session = impersonation_service.start(self.admin, self.target)
        impersonated = impersonate_hook(self.admin, self.header())
        self.assertEqual(impersonated, self.target)
        self.assertEqual(impersonated.impersonator, self.admin)
        self.assertEqual(impersonated.impersonation_session, session)

    def test_an_accepted_request_pushes_the_expiry_back(self):
        session = impersonation_service.start(self.admin, self.target)
        ImpersonationSession.objects.filter(pk=session.pk).update(expiry_datetime=timezone.now() + timedelta(minutes=5))
        impersonate_hook(self.admin, self.header())
        session.refresh_from_db()
        self.assertGreater(session.expiry_datetime, timezone.now() + timedelta(minutes=14))

    def test_header_without_session_is_refused(self):
        with self.assertRaises(ImpersonationSessionInvalid):
            impersonate_hook(self.admin, self.header())

    def test_the_refusal_without_session_is_logged_with_both_users(self):
        with self.assertLogs("accesses.utils", level="WARNING") as logs, self.assertRaises(ImpersonationSessionInvalid):
            impersonate_hook(self.admin, self.header())
        self.assertIn("no valid session", logs.output[0])
        self.assertIn(f"Admin: {self.admin.username} | Impersonated: {self.target.username}", logs.output[0])

    def test_header_after_the_expiry_is_refused(self):
        session = impersonation_service.start(self.admin, self.target)
        ImpersonationSession.objects.filter(pk=session.pk).update(expiry_datetime=timezone.now() - timedelta(minutes=1))
        with self.assertRaises(ImpersonationSessionInvalid):
            impersonate_hook(self.admin, self.header())

    def test_header_for_another_user_than_the_session_is_refused(self):
        impersonation_service.start(self.admin, self.target)
        with self.assertRaises(ImpersonationSessionInvalid):
            impersonate_hook(self.admin, self.header(self.user_t.username))
        self.assertTrue(impersonation_service.valid_sessions(self.admin).exists())

    def test_header_after_stop_is_refused(self):
        impersonation_service.start(self.admin, self.target)
        impersonation_service.stop(self.admin)
        with self.assertRaises(ImpersonationSessionInvalid):
            impersonate_hook(self.admin, self.header())

    def test_without_the_right_is_refused(self):
        impersonation_service.start(self.user_t, self.target)
        with self.assertRaises(ImpersonationSessionInvalid):
            impersonate_hook(self.user_t, self.header())

    def test_the_refusal_without_the_right_is_logged_with_both_users(self):
        with self.assertLogs("accesses.utils", level="WARNING") as logs, self.assertRaises(ImpersonationSessionInvalid):
            impersonate_hook(self.user_t, self.header())
        self.assertIn("no right to impersonate", logs.output[0])
        self.assertIn(f"Admin: {self.user_t.username} | Impersonated: {self.target.username}", logs.output[0])

    def test_a_full_admin_without_the_right_is_refused(self):
        role = Role.objects.create(**{**full_admin_role_definition, "name": "FULL ADMIN WITHOUT IMPERSONATION", "right_impersonate": False})
        self.create_new_access_for_user(profile=self.profile_t, role=role, perimeter=self.aphp)
        impersonation_service.start(self.user_t, self.target)
        with self.assertRaises(ImpersonationSessionInvalid):
            impersonate_hook(self.user_t, self.header())

    def test_unticking_the_right_ends_the_impersonation_at_the_next_request(self):
        session = impersonation_service.start(self.admin, self.target)
        self.role_full_admin.right_impersonate = False
        self.role_full_admin.save()
        with self.assertRaises(ImpersonationSessionInvalid):
            impersonate_hook(self.admin, self.header())
        # the session row is left as it is: it expires on its own
        expiry_datetime = session.expiry_datetime
        session.refresh_from_db()
        self.assertEqual((session.revoked_datetime, session.expiry_datetime), (None, expiry_datetime))

    def test_the_refusal_is_a_403_carrying_its_code(self):
        response = exception_handler(ImpersonationSessionInvalid(), {})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["code"], "impersonation_session_invalid")

    def full_request(self, method="get", path="/accesses/roles/"):
        # goes through every middleware, as a real request from the front
        with mock.patch("admin_cohort.services.auth.JWTAuth.authenticate", return_value=self.admin.username):
            return getattr(self.client, method)(
                path,
                HTTP_AUTHORIZATION="Bearer some_token",
                **{f"HTTP_{settings.AUTHORIZATION_METHOD_HEADER}": settings.JWT_AUTH_MODE, "HTTP_X_IMPERSONATE": self.target.username},
            )

    def test_a_full_request_without_session_gets_the_403_and_its_code_not_a_500(self):
        response = self.full_request()
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["code"], "impersonation_session_invalid")
        self.assertNotIn(settings.IMPERSONATION_EXPIRES_IN_HEADER, response.headers)

    def test_a_full_request_with_a_session_gets_the_seconds_left(self):
        impersonation_service.start(self.admin, self.target)
        response = self.full_request()
        self.assertEqual(response.status_code, 200)
        self.assertGreater(int(response.headers[settings.IMPERSONATION_EXPIRES_IN_HEADER]), 14 * 60)

    def test_a_full_request_pushes_the_expiry_back(self):
        session = impersonation_service.start(self.admin, self.target)
        ImpersonationSession.objects.filter(pk=session.pk).update(expiry_datetime=timezone.now() + timedelta(minutes=5))
        self.full_request()
        session.refresh_from_db()
        self.assertGreater(session.expiry_datetime, timezone.now() + timedelta(minutes=14))

    def test_a_token_refresh_does_not_push_the_expiry_back(self):
        # the front refreshes its token on its own every few minutes: it is not an activity of the admin
        session = impersonation_service.start(self.admin, self.target)
        ImpersonationSession.objects.filter(pk=session.pk).update(expiry_datetime=timezone.now() + timedelta(minutes=5))
        session.refresh_from_db()
        expiry_datetime = session.expiry_datetime
        with mock.patch("admin_cohort.services.auth.auth_service.refresh_token", return_value=None):
            self.full_request(method="post", path="/auth/refresh/")
        session.refresh_from_db()
        self.assertEqual(session.expiry_datetime, expiry_datetime)


@override_settings(IMPERSONATION_INACTIVITY_TIMEOUT=15, IMPERSONATION_SESSION_REQUIRED=False, PORTHAB_RIGHTS_ENABLED=False)
class ImpersonationHookTransitionTests(AccessesAppTestsBase):
    def setUp(self):
        super().setUp()
        self.admin = self.user_y
        self.create_new_access_for_user(profile=self.profile_y, role=self.role_full_admin, perimeter=self.aphp)
        self.target = self.user_z

    def test_header_without_session_is_still_accepted(self):
        impersonated = impersonate_hook(self.admin, {"X-Impersonate": self.target.username})
        self.assertEqual(impersonated, self.target)
        self.assertIsNone(impersonated.impersonation_session)

    def test_a_valid_session_is_still_used_and_extended(self):
        session = impersonation_service.start(self.admin, self.target)
        ImpersonationSession.objects.filter(pk=session.pk).update(expiry_datetime=timezone.now() + timedelta(minutes=5))
        impersonated = impersonate_hook(self.admin, {"X-Impersonate": self.target.username})
        self.assertEqual(impersonated.impersonation_session, session)
        session.refresh_from_db()
        self.assertGreater(session.expiry_datetime, timezone.now() + timedelta(minutes=14))
