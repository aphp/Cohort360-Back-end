import logging
from typing import Dict, Optional

from django.conf import settings

from accesses.exceptions import ImpersonationSessionInvalid
from accesses.models import ImpersonationSession
from accesses.porthab import PorthabGrants, PorthabUnavailable, apply_grants, fetch_porthab_grants
from accesses.services.impersonation import impersonation_service
from admin_cohort.models import User


logger = logging.getLogger(__name__)


def impersonate_hook(user: User, headers: Dict[str, str]) -> Optional[User]:
    if settings.IMPERSONATING_HEADER not in headers:
        return user
    impersonated = headers[settings.IMPERSONATING_HEADER]
    if not impersonation_service.can_impersonate(user):
        # same code as an expired session, so that the front leaves the impersonation (e.g. the right was unticked meanwhile)
        logger.warning(
            f"Impersonation refused [{ImpersonationSessionInvalid.default_code}] no right to impersonate "
            f"| Admin: {user.username} | Impersonated: {impersonated}"
        )
        raise ImpersonationSessionInvalid()
    session = get_impersonation_session(user, impersonated)
    try:
        impersonated_user = User.objects.get(username=impersonated)
    except User.DoesNotExist:
        logger.warning(f"Failed to impersonate inexistent user {impersonated}")
        return user
    if settings.PORTHAB_RIGHTS_ENABLED:
        apply_porthab_grants(impersonated_user)
    # the real admin and the session stay reachable from request.user
    impersonated_user.impersonator = user  # type: ignore[attr-defined]
    impersonated_user.impersonation_session = session  # type: ignore[attr-defined]
    return impersonated_user


def get_impersonation_session(admin: User, impersonated: str) -> Optional[ImpersonationSession]:
    """The admin's valid session on this user, its expiry pushed back. Without one: refused if sessions are required, else None."""
    session = impersonation_service.get_valid_session(admin, impersonated)
    if session is not None:
        impersonation_service.extend(session)
    elif settings.IMPERSONATION_SESSION_REQUIRED:
        logger.warning(
            f"Impersonation refused [{ImpersonationSessionInvalid.default_code}] no valid session "
            f"| Admin: {admin.username} | Impersonated: {impersonated}"
        )
        raise ImpersonationSessionInvalid()
    return session


def apply_porthab_grants(impersonated_user: User) -> None:
    try:
        apply_grants(impersonated_user, fetch_porthab_grants(impersonated_user.username))
    except PorthabUnavailable:
        apply_grants(impersonated_user, PorthabGrants(rights=frozenset(), data_scopes=frozenset()))
        logger.warning(f"Droits Port'Hab de {impersonated_user.username} indisponibles, impersonation avec ses seuls accès natifs")
