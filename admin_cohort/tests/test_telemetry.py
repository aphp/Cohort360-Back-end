import json
import logging
import time
from unittest import mock

import sentry_sdk
from django.core.cache import caches
from django.core.handlers.wsgi import WSGIHandler
from django.core.signals import request_started
from django.db import close_old_connections
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import path
from django.views.decorators.csrf import csrf_exempt
from sentry_sdk.transport import Transport

from admin_cohort import telemetry
from admin_cohort.models import MaintenancePhase

IPP = "8001234567"
UUID = "12345678-1234-4234-8234-123456789012"
NAME, TOKEN, SESSION_KEY, USERNAME = "DUPONT", "top-secret", "session-key", "7069146"
SECRETS = (IPP, NAME, TOKEN, SESSION_KEY, USERNAME)

logger = logging.getLogger(__name__)


@csrf_exempt
def failing_view(request, patient_id):
    body = request.body.decode()
    logger.info(f"Received {body}")
    caches.create_connection("default").get(f"{SESSION_KEY}.{USERNAME}.name={body}")
    raise ValueError(f"unexpected {body}")


def plain_view(request):
    return HttpResponse()


urlpatterns = [
    path("patients/<str:patient_id>/", failing_view),
    path("docs", plain_view),
    path("plain/", plain_view),
]


class MemoryTransport(Transport):
    def __init__(self, options=None):
        super().__init__(options)
        self.items = []

    def capture_envelope(self, envelope):
        self.items.extend(item.payload.json for item in envelope.items if item.payload.json)


class TestScrub(SimpleTestCase):
    def test_scrub(self):
        cases = [
            (f"/exports/{IPP}/", "/exports/[id]/"),
            ("NDA012345678", "NDA[id]"),
            (f"identifier=urn%7C{IPP}%2C8009876543", "identifier=urn%7C[id]%2C[id]"),
            (f"/cohort/cohorts/{UUID}/", f"/cohort/cohorts/{UUID}/"),
            ("GET /users/7069146/check/", "GET /users/[id]/check/"),
            ("https://fhir.test/fhir/Patient/abc-12?_text=dupont", "https://fhir.test/fhir/Patient/[id]"),
            ("POST /fhir/Patient/_search", "POST /fhir/Patient/_search"),
            ("GET /applications/agents/7069146/rights/", "GET /applications/agents/[id]/rights/"),
            ("GET /applications/agents/sap-g-eds-app/rights/", "GET /applications/agents/[id]/rights/"),
        ]
        for raw, expected in cases:
            with self.subTest(raw):
                self.assertEqual(telemetry.scrub(raw), expected)

    def test_scrub_stays_linear(self):
        for text in ("patient/" * 6000, "8" * 50000, "?" * 50000):
            with self.subTest(text[:8]):
                start = time.perf_counter()
                telemetry.scrub(text)
                self.assertLess(time.perf_counter() - start, 0.5)

    def test_breadcrumb(self):
        breadcrumb = {"type": "http", "data": {"url": f"https://fhir.test/Patient/{IPP}?a=b", "status_code": 200}}
        self.assertEqual(
            telemetry.before_breadcrumb(breadcrumb, {}),
            {"type": "http", "data": {"url": "https://fhir.test/Patient/[id]", "status_code": 200}},
        )


class TestNotInitialized(SimpleTestCase):
    def test_requests_are_not_tagged(self):
        with mock.patch.object(sentry_sdk, "set_tag") as set_tag:
            telemetry.tag_trace("trace-1")
        set_tag.assert_not_called()


@override_settings(ROOT_URLCONF="admin_cohort.tests.test_telemetry")
class TestEvents(TestCase):
    def setUp(self):
        with mock.patch.object(sentry_sdk, "init") as init:
            telemetry.init_telemetry(dsn="http://key@relay.test:3000/5", environment="DEV", release="x", traces_sample_rate=1.0)
        self.options = init.call_args.kwargs
        self.transport = MemoryTransport()
        client = sentry_sdk.Client(**self.options, transport=self.transport)
        scope = sentry_sdk.get_global_scope()
        previous = scope.client
        scope.set_client(client)
        self.addCleanup(scope.set_client, previous)
        self.addCleanup(client.close)

    def call_wsgi(self, path, method="GET", **environ):
        request_started.disconnect(close_old_connections)
        self.addCleanup(request_started.connect, close_old_connections)
        environ = RequestFactory().generic(method, path, data=NAME).environ | environ
        WSGIHandler()(environ, lambda *args: None)

    def sent(self):
        sentry_sdk.flush()
        return self.transport.items

    def test_an_unhandled_error_carries_no_personal_data(self):
        self.call_wsgi(
            f"/patients/{IPP}/",
            method="POST",
            QUERY_STRING=f"search={NAME}",
            HTTP_AUTHORIZATION=f"Bearer {TOKEN}",
            HTTP_COOKIE=f"sessionid={SESSION_KEY}",
            HTTP_X_TRACE_ID="trace-1",
        )
        items = self.sent()
        event = next(item for item in items if "exception" in item)
        self.assertEqual(event["exception"]["values"][-1]["type"], "ValueError")
        self.assertEqual(event["tags"]["trace_id"], "trace-1")
        self.assertTrue(event["request"]["url"].endswith("/patients/[id]/"))
        self.assertTrue(any("items" in item for item in items))
        for secret in SECRETS:
            self.assertNotIn(secret, json.dumps(items))

    def test_a_logged_error_is_located_without_its_message(self):
        logger.error(f"User: {USERNAME} | {NAME}")
        event = next(item for item in self.sent() if "message" in item)
        self.assertIn("test_telemetry:test_a_logged_error_is_located_without_its_message:", event["message"])
        for secret in SECRETS:
            self.assertNotIn(secret, json.dumps(event))

    def test_probes_are_not_traced(self):
        self.call_wsgi("/docs")
        self.assertEqual(self.sent(), [])
        self.call_wsgi("/plain/")
        self.assertIn("/plain/", json.dumps(self.sent()))

    def test_a_lone_query_is_not_traced(self):
        MaintenancePhase.objects.count()
        self.assertEqual(self.sent(), [])

    def test_sampling(self):
        with mock.patch.object(sentry_sdk, "init") as init:
            telemetry.init_telemetry(dsn="x", environment="DEV", release="", traces_sample_rate=0.05)
        sampler = init.call_args.kwargs["traces_sampler"]
        cases = [
            ("http.server", None, 0.05),
            ("http.server", True, 0.05),
            ("http.server", False, 0.0),
            ("queue.process", None, 0.05),
            ("queue.process", True, 1.0),
            ("db", None, 0.0),
        ]
        for op, parent_sampled, expected in cases:
            with self.subTest(op=op, parent_sampled=parent_sampled):
                self.assertEqual(sampler({"transaction_context": {"op": op}, "parent_sampled": parent_sampled}), expected)
