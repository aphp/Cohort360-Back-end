import json
import logging
import time
from unittest import mock

import sentry_sdk
from django.conf import settings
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
JWT = "eyJhbGciOi.eyJzdWIi.c2lnbmF0"
SECRETS = (IPP, NAME, TOKEN, SESSION_KEY, JWT)

logger = logging.getLogger(__name__)


@csrf_exempt
def failing_view(request, patient_id):
    body = request.body.decode()
    logger.info(f"Received {body}")
    caches.create_connection("default").get(f"{SESSION_KEY}.{USERNAME}.name={body}")
    raise ValueError(f"no perimeter for patient {patient_id}")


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

    def test_scrub_message(self):
        cases = [
            (f"Error authenticating request: {JWT}", "Error authenticating request: [token]"),
            ("Authorization: Bearer opaque-token rejected", "Authorization: Bearer [token] rejected"),
            (f"Invalid header value b'{TOKEN}\\n'", "Invalid header value [masked]"),
            (f"return character(s) in header value: ' {TOKEN}'", "return character(s) in header value: [masked]"),
            (f'The full contents of the message body was:\nb\'[[], {{"q": "{NAME}"}}]\'', "The full contents of the message body was:\n[masked]"),
            (f"null value\nDETAIL:  Failing row contains (1, {NAME}, null).", "null value\nDETAIL:  Failing row contains [masked]"),
            ("x" * 2000, "x" * telemetry.MAX_MESSAGE_LENGTH),
        ]
        for raw, expected in cases:
            with self.subTest(raw[:40]):
                self.assertEqual(telemetry.scrub_message(raw), expected)

    def test_scrub_stays_linear(self):
        for text in ("eyJ" * 20000, "eyJa." * 10000, "patient/" * 6000, "8" * 50000, "?" * 50000):
            with self.subTest(text[:8]):
                start = time.perf_counter()
                telemetry.scrub_message(text)
                self.assertLess(time.perf_counter() - start, 0.5)

    def test_breadcrumb(self):
        breadcrumb = {"type": "http", "data": {"url": f"https://fhir.test/Patient/{IPP}?a=b", "status_code": 200}}
        self.assertEqual(
            telemetry.before_breadcrumb(breadcrumb, {}),
            {"type": "http", "data": {"url": "https://fhir.test/Patient/[id]", "status_code": 200}},
        )


class TestNotInitialized(SimpleTestCase):
    def test_requests_are_not_tagged(self):
        with mock.patch.object(sentry_sdk, "set_tag") as set_tag, mock.patch.object(sentry_sdk, "set_user") as set_user:
            telemetry.tag_trace("trace-1")
            telemetry.tag_user(USERNAME, impersonated=False)
        set_tag.assert_not_called()
        set_user.assert_not_called()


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

    @mock.patch("admin_cohort.middleware.context_request_middleware.get_request_user_id", return_value=USERNAME)
    def test_an_unhandled_error_tells_who_and_why(self, _):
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
        error = event["exception"]["values"][-1]
        self.assertEqual((error["type"], error["value"]), ("ValueError", "no perimeter for patient [id]"))
        self.assertEqual(event["user"], {"id": USERNAME})
        self.assertEqual(event["tags"]["trace_id"], "trace-1")
        self.assertTrue(event["request"]["url"].endswith("/patients/[id]/"))
        self.assertTrue(any("items" in item for item in items))
        for secret in SECRETS:
            self.assertNotIn(secret, json.dumps(items))

    @mock.patch("admin_cohort.middleware.context_request_middleware.get_request_user_id")
    def test_the_user_is_the_one_of_the_request(self, get_user):
        get_user.side_effect = [USERNAME, USERNAME, "Anonymous"]
        self.call_wsgi(f"/patients/{IPP}/")
        self.call_wsgi(f"/patients/{IPP}/", **{f"HTTP_{settings.IMPERSONATING_HEADER.upper().replace('-', '_')}": USERNAME})
        self.call_wsgi(f"/patients/{IPP}/")
        events = [item for item in self.sent() if "exception" in item]
        self.assertEqual([event.get("user") for event in events], [{"id": USERNAME}, {"id": USERNAME}, None])
        self.assertEqual([str(event["tags"].get("impersonated")) for event in events], ["False", "True", "None"])

    @mock.patch("admin_cohort.middleware.context_request_middleware.get_request_user_id")
    def test_an_authentication_error_carries_the_trace(self, get_user):
        get_user.side_effect = lambda _: logger.error("Error authenticating request") or "Anonymous"
        self.call_wsgi("/plain/", HTTP_X_TRACE_ID="trace-1")
        event = next(item for item in self.sent() if "message" in item)
        self.assertEqual(event["tags"]["trace_id"], "trace-1")

    def test_a_logged_exception_is_grouped_by_its_stack(self):
        try:
            raise ValueError("broken")
        except ValueError:
            logger.exception("Export failed")
        event = next(item for item in self.sent() if "exception" in item)
        self.assertEqual((event["message"], event["exception"]["values"][-1]["value"]), ("Export failed", "broken"))
        self.assertNotIn("fingerprint", event)

    def test_a_logged_error_keeps_its_message(self):
        for username in (USERNAME, "7000000"):
            logger.error("Invalid token %s for %s", JWT, username)
        first, second = (item for item in self.sent() if "message" in item)
        self.assertEqual(first["message"], f"Invalid token [token] for {USERNAME}")
        self.assertEqual(first["fingerprint"], second["fingerprint"])
        self.assertNotIn(JWT, json.dumps([first, second]))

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
