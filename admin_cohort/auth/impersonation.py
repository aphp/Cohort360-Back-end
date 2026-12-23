from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import SAFE_METHODS
from rest_framework.request import Request

from admin_cohort.models import User

# Consultations sent as writes: any other write is refused while impersonating
ALLOWED_WRITES = {
    ("POST", "cohort:dated-measures-list"),  # patient count
    ("POST", "logout"),
}
# Reads refused while impersonating
DENIED_READS = {
    "exports:exports-download",
}


class ImpersonationReadOnly(PermissionDenied):
    default_code = "impersonation_read_only"
    default_detail = "Action impossible pendant une impersonation : la consultation est en lecture seule."

    def __init__(self) -> None:
        super().__init__(detail={"code": self.default_code, "detail": self.default_detail})


def check_impersonation_is_read_only(request: Request, user: User) -> None:
    if user.impersonated_by is None:
        return
    view_name = getattr(request.resolver_match, "view_name", None)
    if request.method in SAFE_METHODS:
        allowed = view_name not in DENIED_READS
    else:
        allowed = (request.method, view_name) in ALLOWED_WRITES
    if not allowed:
        raise ImpersonationReadOnly()
