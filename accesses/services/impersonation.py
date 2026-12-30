from datetime import datetime, timedelta
from typing import Optional

from django.conf import settings
from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from accesses.models import ImpersonationSession
from accesses.services.accesses import accesses_service
from admin_cohort.models import User


class ImpersonationService:
    """Open, revoke and extend impersonation sessions. The callers check the right with can_impersonate."""

    @staticmethod
    def can_impersonate(user: User) -> bool:
        """The dedicated right only: unlike the other rights, the full admin right alone does not grant it."""
        return accesses_service.get_user_valid_accesses(user).filter(role__right_impersonate=True).exists()

    @staticmethod
    def valid_sessions(admin: User) -> QuerySet[ImpersonationSession]:
        return ImpersonationSession.objects.filter(impersonator=admin, revoked_datetime__isnull=True, expiry_datetime__gt=timezone.now())

    def start(self, admin: User, impersonated: User) -> ImpersonationSession:
        """Open a session. The admin's previous one, if still valid, is revoked."""
        with transaction.atomic():
            # lock the admin row: two simultaneous starts must not leave two valid sessions
            User.objects.select_for_update().get(pk=admin.pk)
            self.stop(admin)
            return ImpersonationSession.objects.create(impersonator=admin, impersonated=impersonated)

    def stop(self, admin: User) -> None:
        """Revoke the admin's valid session, if any. An expired one is left as it is: it ended when it expired."""
        self.valid_sessions(admin).update(revoked_datetime=timezone.now())

    def get_valid_session(self, admin: User, impersonated_username: str) -> Optional[ImpersonationSession]:
        return self.valid_sessions(admin).filter(impersonated_id=impersonated_username).first()

    def extend(self, session: ImpersonationSession, now: Optional[datetime] = None) -> None:
        """Push the expiry back to now + IMPERSONATION_INACTIVITY_TIMEOUT."""
        session.expiry_datetime = (now or timezone.now()) + timedelta(minutes=settings.IMPERSONATION_INACTIVITY_TIMEOUT)
        # only this field: a revocation made meanwhile (Stop in another tab) is kept
        session.save(update_fields=["expiry_datetime"])


impersonation_service = ImpersonationService()
