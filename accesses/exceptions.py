from rest_framework.exceptions import PermissionDenied


class ImpersonationSessionInvalid(PermissionDenied):
    """X-Impersonate sent without an open, unexpired session on that user.
    The front recognises it by its code, distinct from the other 403s."""

    default_code = "impersonation_session_invalid"
    default_detail = "Impersonation session expired or missing"

    def __init__(self):
        super().__init__(detail={"detail": self.default_detail, "code": self.default_code})
