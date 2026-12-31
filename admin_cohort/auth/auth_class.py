from rest_framework.authentication import BaseAuthentication

from admin_cohort.services.auth import auth_service


class Authentication(BaseAuthentication):
    def authenticate(self, request):
        return auth_service.authenticate_http_request(request)


class RealUserAuthentication(Authentication):
    """Authenticate the logged-in user, ignoring X-Impersonate.
    For the routes that open or close an impersonation, which must act as the admin even with an expired session."""

    def authenticate(self, request):
        return auth_service.authenticate_http_request(request, ignore_impersonation=True)
