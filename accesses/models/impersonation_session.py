from datetime import datetime, timedelta

from django.conf import settings
from django.db import models
from django.db.models import PROTECT
from django.utils import timezone

from admin_cohort.models import User


def default_expiry_datetime() -> datetime:
    return timezone.now() + timedelta(minutes=settings.IMPERSONATION_INACTIVITY_TIMEOUT)


class ImpersonationSession(models.Model):
    # Valid while it is neither revoked nor expired. An admin has at most one valid session:
    # opening a new one revokes the previous one (see ImpersonationService.start).
    id = models.BigAutoField(primary_key=True)
    impersonator = models.ForeignKey(User, on_delete=PROTECT, related_name="impersonation_sessions", help_text="The admin who impersonates.")
    impersonated = models.ForeignKey(User, on_delete=PROTECT, related_name="impersonated_sessions", help_text="The impersonated user.")
    start_datetime = models.DateTimeField(default=timezone.now, help_text="When the session was opened.")
    expiry_datetime = models.DateTimeField(
        default=default_expiry_datetime,
        help_text="When the session expires. Pushed back by each accepted request.",
    )
    revoked_datetime = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the admin ended the session (Stop, logout or a new impersonation). Empty if it expired.",
    )

    def is_valid(self, now: datetime | None = None) -> bool:
        return self.revoked_datetime is None and (now or timezone.now()) < self.expiry_datetime

    def seconds_left(self) -> int:
        return max(0, int((self.expiry_datetime - timezone.now()).total_seconds()))
