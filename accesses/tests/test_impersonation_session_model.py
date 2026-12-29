from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone

from accesses.models import ImpersonationSession
from admin_cohort.models import User


@override_settings(IMPERSONATION_INACTIVITY_TIMEOUT=15)
class ImpersonationSessionModelTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create(username="admin_user", email="admin_user@test.com")
        self.target = User.objects.create(username="target_user", email="target_user@test.com")

    def create_session(self, **kwargs) -> ImpersonationSession:
        return ImpersonationSession.objects.create(impersonator=self.admin, impersonated=self.target, **kwargs)

    def test_new_session_expires_after_the_timeout(self):
        before = timezone.now()
        session = self.create_session()
        self.assertGreaterEqual(session.expiry_datetime, before + timedelta(minutes=15))
        self.assertLessEqual(session.expiry_datetime, timezone.now() + timedelta(minutes=15))

    @override_settings(IMPERSONATION_INACTIVITY_TIMEOUT=2)
    def test_timeout_is_configurable(self):
        session = self.create_session()
        self.assertLessEqual(session.expiry_datetime, timezone.now() + timedelta(minutes=2))

    def test_new_session_is_valid_and_not_revoked(self):
        session = self.create_session()
        self.assertTrue(session.is_valid())
        self.assertIsNone(session.revoked_datetime)

    def test_session_is_not_valid_after_its_expiry(self):
        self.assertFalse(self.create_session(expiry_datetime=timezone.now() - timedelta(minutes=1)).is_valid())

    def test_revoked_session_is_not_valid(self):
        self.assertFalse(self.create_session(revoked_datetime=timezone.now()).is_valid())

    def test_seconds_left_until_the_expiry(self):
        session = self.create_session(expiry_datetime=timezone.now() + timedelta(minutes=10))
        self.assertTrue(595 <= session.seconds_left() <= 600)

    def test_no_seconds_left_after_the_expiry(self):
        self.assertEqual(self.create_session(expiry_datetime=timezone.now() - timedelta(minutes=1)).seconds_left(), 0)
