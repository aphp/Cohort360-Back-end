import logging
import time
import uuid
from contextvars import ContextVar, Token
from typing import Optional, Any, Type

import environ
from django.conf import settings
from django.http import HttpRequest

from admin_cohort.telemetry import tag_trace, tag_user

env = environ.Env()
logger = logging.getLogger(__name__)

ANONYMOUS = "Anonymous"

context_request: ContextVar[Optional[HttpRequest]] = ContextVar("context_request", default=None)


def get_trace_id() -> str:
    request = context_request.get()
    if not request:
        return str(uuid.uuid4())
    trace_id_header = settings.TRACE_ID_HEADER
    meta_val = request.META.get(f"HTTP_{trace_id_header}")
    return request.headers.get(trace_id_header, str(meta_val) if meta_val is not None else "")


def get_impersonator_name(user) -> Optional[str]:
    """The admin impersonating this user, if any: set on the impersonated user by the impersonation hook."""
    impersonator = getattr(user, "impersonator", None)
    return impersonator.username if impersonator is not None else None


def get_request_user_id(request) -> str:
    # /!\ local import to avoid Django's loading apps error: AppRegistryNotReady
    from admin_cohort.services.auth import auth_service

    # X-Impersonate ignored: only the views' authentication checks and extends the impersonation session,
    # so that a view without authentication (e.g. the token refresh) does not keep the session alive
    result = auth_service.authenticate_http_request(request, ignore_impersonation=True)
    if result is None:
        return ANONYMOUS
    user, _ = result
    return user.username


class ContextRequestHolder:
    def __init__(self, request: HttpRequest) -> None:
        self.request_token: Optional[Token[Optional[Any]]] = None
        self.request = request

    def __enter__(self) -> Type["ContextRequestHolder"]:
        if settings.TRACE_ID_HEADER not in self.request.headers:
            self.request.META[f"HTTP_{settings.TRACE_ID_HEADER}"] = str(uuid.uuid4())
        self.request_token = context_request.set(self.request)
        return type(self)

    def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> None:
        if self.request_token is not None:
            context_request.reset(self.request_token)


class ContextRequestMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        trace_id = request.headers.get(settings.TRACE_ID_HEADER, str(uuid.uuid4()))
        tag_trace(trace_id)
        user_id = get_request_user_id(request)
        impersonating = request.headers.get(settings.IMPERSONATING_HEADER, "-")
        request.environ.update(
            {
                "user_id": user_id,
                "trace_id": trace_id,
                "impersonating": impersonating,
            }
        )
        if user_id != ANONYMOUS:
            tag_user(user_id, impersonated=impersonating != "-")
        logger.info(f"Request[{trace_id}] {request.method} {request.get_full_path()} | User: {user_id} | Impersonating: {impersonating}")
        with ContextRequestHolder(request):
            start_time = time.perf_counter()
            response = self.get_response(request)
            process_time = f"{time.perf_counter() - start_time:.2f}s"
            response.headers["X-Process-Time"] = process_time
            logger.info(f"Response[{trace_id}] {request.method} {request.get_full_path()} | {response.status_code} | Process-Time: {process_time}")
        return response
