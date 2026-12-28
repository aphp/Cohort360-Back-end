import logging
import re
from typing import Any

import sentry_sdk
from sentry_sdk.integrations.celery import CeleryIntegration
from sentry_sdk.integrations.django import DjangoIntegration
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.integrations.redis import RedisIntegration

# endpoints polled by Kubernetes and Prometheus
UNTRACED_PATHS = ("/docs", "/health", "/metrics")

_QUERY = re.compile(r"\?[^\s\"'<>)#]*")
_USER_PATH = re.compile(r"(/(?:users|agents)/)[^\s/?#\"'<>]+")
_PATIENT_RESOURCE = re.compile(
    r"\b(patients?|encounter|documentreference|condition|procedure|claim|observation|imagingstudy|medication\w*|questionnaireresponse)"
    r"/(?![_$])[^\s/?#\"'<>]+",
    re.IGNORECASE,
)
# IPP and NDA are long runs of digits, which a UUID may also contain
_UUID_OR_IDENTIFIER = re.compile(
    r"(\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b)|(?<!\d)\d{8,}(?!\d)",
    re.IGNORECASE,
)


def scrub(text: str) -> str:
    text = _QUERY.sub("", text)
    text = _USER_PATH.sub(r"\1[id]", text)
    text = _PATIENT_RESOURCE.sub(r"\1/[id]", text)
    return _UUID_OR_IDENTIFIER.sub(lambda match: match.group(1) or "[id]", text)


def scrub_tree(value: Any) -> Any:
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, dict):
        return {key: scrub_tree(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub_tree(item) for item in value]
    return value


def before_send(event: Any, hint: Any) -> Any:
    # log and exception messages may quote a request, a FHIR response or a person: they stay in the logs
    for key in ("extra", "logentry", "message"):
        event.pop(key, None)
    for exception in event.get("exception", {}).get("values", []):
        exception["value"] = ""
    record = hint.get("log_record")
    if record and "exception" not in event:
        event["message"] = f"{record.name}:{record.funcName}:{record.lineno}"
    request = event.pop("request", {})
    event["request"] = {key: scrub_tree(request[key]) for key in ("method", "url", "headers") if key in request}
    if event.get("transaction"):
        event["transaction"] = scrub(event["transaction"])
    return event


def before_breadcrumb(breadcrumb: Any, hint: Any) -> Any:
    return scrub_tree(breadcrumb)


def before_send_span(span: Any, hint: Any) -> Any:
    span["name"] = scrub(span["name"])
    span["attributes"] = scrub_tree(span.get("attributes") or {})
    return span


def init_telemetry(dsn: str, environment: str, release: str, traces_sample_rate: float) -> None:
    def traces_sampler(sampling_context: Any) -> float:
        op = sampling_context["transaction_context"]["op"]
        parent_sampled = sampling_context.get("parent_sampled")
        if op == "queue.process" and parent_sampled is not None:
            return float(parent_sampled)
        path = sampling_context.get("wsgi_environ", {}).get("PATH_INFO", "")
        # any other op is a lone query from a management command
        if parent_sampled is False or op not in ("http.server", "queue.publish", "queue.process") or path.startswith(UNTRACED_PATHS):
            return 0.0
        return traces_sample_rate

    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        release=release or None,
        traces_sampler=traces_sampler,
        # probes would drown the sessions
        auto_session_tracking=False,
        # no trace header on calls to FHIR, the Query Executor or the exporter
        trace_propagation_targets=[],
        data_collection={
            "user_info": False,
            "cookies": {"mode": "off"},
            "http_headers": {"request": {"mode": "allowlist", "terms": ["user-agent", "content-type"]}},
            "http_bodies": [],
            "url_query_params": {"mode": "off"},
            "database_query_data": False,
            "queues": False,
            "stack_frame_variables": False,
        },
        integrations=[
            # cache keys carry the session key and the query params
            DjangoIntegration(cache_spans=False),
            CeleryIntegration(),
            LoggingIntegration(level=None, breadcrumb_level=None, event_level=logging.ERROR),
        ],
        disabled_integrations=[RedisIntegration],
        before_send=before_send,
        before_breadcrumb=before_breadcrumb,
        before_send_span=before_send_span,
    )


def tag_trace(trace_id: str) -> None:
    if sentry_sdk.is_initialized():
        sentry_sdk.set_tag("trace_id", scrub(trace_id))
