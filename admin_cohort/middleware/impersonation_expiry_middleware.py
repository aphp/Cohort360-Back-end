from django.conf import settings
from django.utils import timezone


class ImpersonationExpiryMiddleware:
    """Tell the front, on each response to an impersonated request, how many seconds its session has left,
    so that it can leave the impersonation at that time without waiting for a click."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        # set on the impersonated user by the impersonation hook, when the request was accepted with a session
        session = getattr(getattr(request, "user", None), "impersonation_session", None)
        if session is not None:
            seconds_left = max(0, int((session.expiry_datetime - timezone.now()).total_seconds()))
            response.headers[settings.IMPERSONATION_EXPIRES_IN_HEADER] = str(seconds_left)
        return response
