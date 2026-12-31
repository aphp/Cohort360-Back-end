from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone

from accesses.models import ImpersonationSession
from accesses.services.impersonation import impersonation_service
from admin_cohort.models import User


@override_settings(IMPERSONATION_INACTIVITY_TIMEOUT=15)
class ImpersonationServiceTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create(username="admin_user", email="admin_user@test.com")
        self.target = User.objects.create(username="target_user", email="target_user@test.com")
        self.other_target = User.objects.create(username="other_target_user", email="other_target_user@test.com")

    def expire(self, session: ImpersonationSession) -> None:
        ImpersonationSession.objects.filter(pk=session.pk).update(expiry_datetime=timezone.now() - timedelta(minutes=1))
        session.refresh_from_db()

    # start

    def test_start_opens_a_valid_session(self):
        session = impersonation_service.start(self.admin, self.target)
        self.assertEqual(session.impersonator, self.admin)
        self.assertEqual(session.impersonated, self.target)
        self.assertEqual(impersonation_service.get_valid_session(self.admin, self.target.username), session)

    def test_start_revokes_the_previous_valid_session(self):
        previous = impersonation_service.start(self.admin, self.target)
        impersonation_service.start(self.admin, self.other_target)
        previous.refresh_from_db()
        self.assertIsNotNone(previous.revoked_datetime)
        self.assertEqual(list(impersonation_service.valid_sessions(self.admin).values_list("impersonated", flat=True)), [self.other_target.pk])

    def test_start_leaves_an_expired_previous_session_unrevoked(self):
        previous = impersonation_service.start(self.admin, self.target)
        self.expire(previous)
        impersonation_service.start(self.admin, self.other_target)
        previous.refresh_from_db()
        self.assertIsNone(previous.revoked_datetime)

    # stop

    def test_stop_revokes_the_valid_session(self):
        session = impersonation_service.start(self.admin, self.target)
        impersonation_service.stop(self.admin)
        session.refresh_from_db()
        self.assertIsNotNone(session.revoked_datetime)
        self.assertFalse(impersonation_service.valid_sessions(self.admin).exists())

    def test_stop_leaves_an_expired_session_unrevoked(self):
        session = impersonation_service.start(self.admin, self.target)
        self.expire(session)
        impersonation_service.stop(self.admin)
        session.refresh_from_db()
        self.assertIsNone(session.revoked_datetime)

    def test_stop_without_session_does_nothing(self):
        impersonation_service.stop(self.admin)
        self.assertFalse(ImpersonationSession.objects.exists())

    # get_valid_session

    def test_get_valid_session_returns_the_valid_session_on_this_user(self):
        session = impersonation_service.start(self.admin, self.target)
        self.assertEqual(impersonation_service.get_valid_session(self.admin, self.target.username), session)

    def test_get_valid_session_without_session_returns_none(self):
        self.assertIsNone(impersonation_service.get_valid_session(self.admin, self.target.username))

    def test_get_valid_session_on_another_user_returns_none(self):
        impersonation_service.start(self.admin, self.target)
        self.assertIsNone(impersonation_service.get_valid_session(self.admin, self.other_target.username))

    def test_get_valid_session_ignores_an_expired_session(self):
        session = impersonation_service.start(self.admin, self.target)
        self.expire(session)
        self.assertIsNone(impersonation_service.get_valid_session(self.admin, self.target.username))

    def test_get_valid_session_ignores_a_revoked_session(self):
        impersonation_service.start(self.admin, self.target)
        impersonation_service.stop(self.admin)
        self.assertIsNone(impersonation_service.get_valid_session(self.admin, self.target.username))

    # extend

    def test_extend_pushes_the_expiry_back(self):
        session = impersonation_service.start(self.admin, self.target)
        later = timezone.now() + timedelta(minutes=5)
        impersonation_service.extend(session, now=later)
        session.refresh_from_db()
        self.assertEqual(session.expiry_datetime, later + timedelta(minutes=15))

    def test_extend_keeps_a_revocation_made_meanwhile(self):
        session = impersonation_service.start(self.admin, self.target)
        impersonation_service.stop(self.admin)
        impersonation_service.extend(session, now=timezone.now() + timedelta(minutes=5))
        session.refresh_from_db()
        self.assertIsNotNone(session.revoked_datetime)
        self.assertIsNone(impersonation_service.get_valid_session(self.admin, self.target.username))
