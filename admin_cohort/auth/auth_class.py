from rest_framework.authentication import BaseAuthentication

from admin_cohort.auth.impersonation import check_impersonation_is_read_only
from admin_cohort.services.auth import auth_service


class Authentication(BaseAuthentication):
    def authenticate(self, request):
        result = auth_service.authenticate_http_request(request)
        if result is not None:
            user, _ = result
            check_impersonation_is_read_only(request=request, user=user)
        return result
