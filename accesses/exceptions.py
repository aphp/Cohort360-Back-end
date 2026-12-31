from rest_framework.exceptions import PermissionDenied


class ImpersonationSessionInvalid(PermissionDenied):
    """X-Impersonate sent without an open, unexpired session on that user, or without the right to impersonate.
    The front recognises it by its code, distinct from the other 403s, and leaves the impersonation."""

    default_code = "impersonation_session_invalid"
    default_detail = "Impersonation session expired or missing, or right to impersonate removed"

    def __init__(self):
        super().__init__(detail={"detail": self.default_detail, "code": self.default_code})
