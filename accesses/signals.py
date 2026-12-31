from django.contrib.auth.signals import user_logged_out
from django.dispatch import receiver

from accesses.services.impersonation import impersonation_service


@receiver(user_logged_out, dispatch_uid="revoke_impersonation_session_on_logout")
def revoke_impersonation_session_on_logout(sender, request, user, **kwargs):
    if user is not None:
        impersonation_service.stop(user)
