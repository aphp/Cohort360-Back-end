import logging
import tomllib
from logging.handlers import DEFAULT_TCP_LOGGING_PORT
from pathlib import Path

import environ
import pytz
from celery.schedules import crontab
from django.core.exceptions import ImproperlyConfigured
from django.db.utils import DEFAULT_DB_ALIAS

from admin_cohort.telemetry import init_telemetry


def get_project_info():
    pyproject_file = Path(__file__).parent.parent / "pyproject.toml"
    with open(pyproject_file, "rb") as f:
        pyproject = tomllib.load(f)
    project_info = pyproject.get("project", {})
    return (project_info.get("name"), project_info.get("version"), project_info.get("description"))


TITLE, VERSION, DESCRIPTION = get_project_info()

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env")

NOTSET = environ.Env.NOTSET

BACKEND_HOST = env.str("BACKEND_HOST", default="localhost:8000")
BACKEND_URL = env.str("BACKEND_URL", default=f"https://{BACKEND_HOST}")
FRONTEND_URL = env.str("FRONTEND_URL", default="http://localhost:3000")
FRONTEND_URLS = env.str("FRONTEND_URLS", default="http://localhost:3000").split(",")

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = env("DJANGO_SECRET_KEY")

# SECURITY WARNING: don't run with debug turned on in production!
# Debug will also send sensitive data with the response to an error
DEBUG = env.bool("DEBUG", default=False)

CORS_ALLOW_ALL_ORIGINS = False
CORS_ALLOWED_ORIGINS = [BACKEND_URL] + FRONTEND_URLS
CSRF_TRUSTED_ORIGINS = [BACKEND_URL] + FRONTEND_URLS

CORS_ALLOW_HEADERS = ["access-control-allow-origin", "content-type", "Authorization", "X-CSRFToken"]

ALLOWED_HOSTS = ["localhost", "127.0.0.1", "0.0.0.0", BACKEND_HOST]

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

CSRF_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_SECURE = not DEBUG

ADMINS = [a.split(",") for a in env("ADMINS", default="").split(";")]

NOTIFY_ADMINS = env.bool("NOTIFY_ADMINS", default=False)
# deployment environment (DEV, QUALIF, PREPROD, PROD...): identifies it in the subject of error emails sent to ADMINS
ENVIRONMENT = env.str("ENVIRONMENT", default="local")
EMAIL_SUBJECT_PREFIX = f"[{ENVIRONMENT}] "

# logging
logging.captureWarnings(True)

SOCKET_LOGGER_HOST = env("SOCKET_LOGGER_HOST", default="localhost")
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "root": {
        "level": "INFO",
        "handlers": ["console", "socket_handler"] + (NOTIFY_ADMINS and ["mail_admins"] or []),
    },
    "loggers": {
        # /!\ Logs coming from modules within the project apps are managed by the root logger.
        # this includes logs coming from loggers created per module by: logging.getLogger(__name__)
        "django": {
            "level": "ERROR",
            "handlers": ["console", "socket_handler"] + (NOTIFY_ADMINS and ["mail_admins"] or []),
            "propagate": False,
        },
        "celery": {
            "level": "INFO",
            "handlers": ["console", "socket_handler"],
            "propagate": False,
        },
    },
    "filters": {
        "request_headers_interceptor": {"()": "admin_cohort.tools.logging.RequestHeadersInterceptorFilter"},
    },
    "handlers": {
        "console": {
            "level": "INFO",
            "class": "logging.StreamHandler",
            "stream": "ext://sys.stdout",
            "filters": ["request_headers_interceptor"],
        },
        "socket_handler": {
            "level": "INFO",
            "class": "admin_cohort.tools.logging.CustomSocketHandler",
            "host": SOCKET_LOGGER_HOST,
            "port": DEFAULT_TCP_LOGGING_PORT,
            "filters": ["request_headers_interceptor"],
        },
        "mail_admins": {"level": "ERROR", "class": "django.utils.log.AdminEmailHandler", "include_html": True},
    },
}

INCLUDED_APPS = env("INCLUDED_APPS", default="accesses,content_management,cohort_job_server,cohort,exports,accesses_fhir_perimeters").split(",")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_extensions",
    "corsheaders",
    "django_filters",
    "rest_framework",
    "drf_spectacular",
    "rest_framework_tracking",
    "safedelete",
    "channels",
    "django_celery_beat",
    "admin_cohort",
    "feature_flags",
    "django_prometheus",
] + INCLUDED_APPS

MIDDLEWARE = [
    "django_prometheus.middleware.PrometheusBeforeMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "admin_cohort.middleware.maintenance_middleware.MaintenanceModeMiddleware",
    "admin_cohort.middleware.context_request_middleware.ContextRequestMiddleware",
    "admin_cohort.middleware.impersonation_expiry_middleware.ImpersonationExpiryMiddleware",
    "admin_cohort.middleware.jwt_session_middleware.JWTSessionMiddleware",
    "admin_cohort.middleware.swagger_headers_middleware.SwaggerHeadersMiddleware",
    "django_prometheus.middleware.PrometheusAfterMiddleware",
]

INFLUXDB_ENABLED = env.bool("INFLUXDB_ENABLED", default=False)

if INFLUXDB_ENABLED:
    _prom_before = "django_prometheus.middleware.PrometheusBeforeMiddleware"
    _influx = "admin_cohort.middleware.influxdb_middleware.InfluxDBMiddleware"
    _idx = MIDDLEWARE.index(_prom_before) + 1 if _prom_before in MIDDLEWARE else 0
    MIDDLEWARE = MIDDLEWARE[:_idx] + [_influx] + MIDDLEWARE[_idx:]

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

DATABASES = {
    DEFAULT_DB_ALIAS: {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("DB_NAME"),
        "USER": env("DB_USER"),
        "PASSWORD": env("DB_PASSWORD"),
        "HOST": env("DB_HOST"),
        "PORT": env("DB_PORT"),
        "TEST": {"NAME": f"test_{env('DB_NAME')}"},
    }
}

WSGI_APPLICATION = "admin_cohort.wsgi.application"

ROOT_URLCONF = "admin_cohort.urls"

DEFAULT_AUTO_FIELD = "django.db.models.AutoField"

AUTH_USER_MODEL = "admin_cohort.User"

APPEND_SLASH = False

LANGUAGE_CODE = "en-us"
USE_I18N = True
USE_TZ = True
TIME_ZONE = "UTC"
USE_DEPRECATED_PYTZ = True
utc = pytz.UTC

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "static"

ENABLE_OIDC_AUTH = env.bool("ENABLE_OIDC_AUTH", default=False)

AUTHENTICATION_BACKENDS = ["admin_cohort.auth.auth_backends.JWTAuthBackend"]
if ENABLE_OIDC_AUTH:
    AUTHENTICATION_BACKENDS.append("admin_cohort.auth.auth_backends.OIDCAuthBackend")

# Droits applicatifs lus dans les groupes AD du token Keycloak, attribués par Port'Hab
PORTHAB_RIGHTS_ENABLED = env.bool("PORTHAB_RIGHTS_ENABLED", default=False)
PORTHAB_GROUP_PREFIX = env.str("PORTHAB_GROUP_PREFIX", default="EDS")
PORTHAB_API_URL = env.str("PORTHAB_API_URL", default="")
PORTHAB_SERVICE_TOKEN_URL = env.str("PORTHAB_SERVICE_TOKEN_URL", default="")
PORTHAB_SERVICE_CLIENT_ID = env.str("PORTHAB_SERVICE_CLIENT_ID", default="")
PORTHAB_SERVICE_CLIENT_SECRET = env.str("PORTHAB_SERVICE_CLIENT_SECRET", default="")

REST_FRAMEWORK = {
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_AUTHENTICATION_CLASSES": ["admin_cohort.auth.auth_class.Authentication"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_FILTER_BACKENDS": ["django_filters.rest_framework.DjangoFilterBackend", "rest_framework.filters.SearchFilter"],
    "DEFAULT_PARSER_CLASSES": [
        "admin_cohort.tools.parsers.JSONParser",
        "admin_cohort.tools.parsers.FormParser",
        "admin_cohort.tools.parsers.MultiPartParser",
    ],
    "DEFAULT_CONTENT_NEGOTIATION_CLASS": "admin_cohort.tools.negotiation.ContentNegotiation",
    "PAGE_SIZE": 20,
    "EXCEPTION_HANDLER": "admin_cohort.tools.exception_handler.custom_exception_handler",
}

PAGINATION_MAX_LIMIT = 30_000

SPECTACULAR_SETTINGS = {
    "TITLE": TITLE,
    "DESCRIPTION": DESCRIPTION,
    "VERSION": VERSION,
    "SERVE_AUTHENTICATION": [],
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "SORT_OPERATION_PARAMETERS": False,
    "SWAGGER_UI_SETTINGS": {
        "filter": True,
        "docExpansion": "none",
        "tagsSorter": "alpha",
        "operationsSorter": "method",
        "tryItOutEnabled": True,
        "withCredentials": True,
        "persistAuthorization": True,
    },
}

# EMAILS
EMAIL_USE_TLS = env.bool("EMAIL_USE_TLS", default=True)
EMAIL_HOST = env.str("EMAIL_HOST", default="")
EMAIL_PORT = env.str("EMAIL_PORT", default="")
DEFAULT_FROM_EMAIL = env.str("DEFAULT_FROM_EMAIL", default="")
EMAIL_SUPPORT_CONTACT = env.str("EMAIL_SUPPORT_CONTACT", default="")

# REGEX
USERNAME_REGEX = env.str("USERNAME_REGEX", default=r"[0-9]")
EMAIL_REGEX = env.str("EMAIL_REGEX", default=r"^[\w.+-]+@[\w-]+\.[\w]+$")

MAINTENANCE_PERIODIC_SCHEDULING_MINUTES = 1
MAINTENANCE_EXEMPTED_USERS = [u for u in env("MAINTENANCE_EXEMPTED_USERS", default="").split(",") if u]

# Celery
CELERY_BROKER_URL = env.str("CELERY_BROKER_URL", default="redis://localhost:6379")
CELERY_RESULT_BACKEND = CELERY_BROKER_URL
CELERY_ACCEPT_CONTENT = ["application/json"]
CELERY_RESULT_SERIALIZER = "json"
CELERY_TASK_SERIALIZER = "json"
CELERY_TASK_ALWAYS_EAGER = False
CELERY_BEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"
DM_WATCHDOG_PERIOD_MINUTES = env.int("DM_WATCHDOG_PERIOD_MINUTES", default=5)
DM_WATCHDOG_THRESHOLD_MINUTES = env.int("DM_WATCHDOG_THRESHOLD_MINUTES", default=15)

if DM_WATCHDOG_PERIOD_MINUTES < 1:
    raise ImproperlyConfigured("DM_WATCHDOG_PERIOD_MINUTES must be >= 1")
if DM_WATCHDOG_THRESHOLD_MINUTES < 1:
    raise ImproperlyConfigured("DM_WATCHDOG_THRESHOLD_MINUTES must be >= 1")

CELERY_BEAT_SCHEDULE = {
    "maintenance_notifier": {
        "task": "admin_cohort.tasks.maintenance_notifier_checker",
        "schedule": crontab(minute=f"*/{MAINTENANCE_PERIODIC_SCHEDULING_MINUTES}"),
    },
    "mark_stuck_dated_measures_as_failed": {
        "task": "cohort.tasks.mark_stuck_dated_measures_as_failed",
        "schedule": crontab(minute=f"*/{DM_WATCHDOG_PERIOD_MINUTES}"),
    },
}

SCHEDULED_TASKS = env("SCHEDULED_TASKS", default="")
ORBIS_ACCESSES_SYNC_ENABLED = env.bool("ORBIS_ACCESSES_SYNC_ENABLED", default=True)

if SCHEDULED_TASKS:
    CELERY_BEAT_SCHEDULE.update(
        **{
            task_name: {"task": task, "schedule": crontab(hour=hour, minute=minute)}
            for (task_name, task, hour, minute) in [task.strip().split(",") for task in SCHEDULED_TASKS.split(";")]
        }
    )

# CONSTANTS
utc = pytz.UTC

ACCESS_SOURCES = ["Manual", "ORBIS"]
PERIMETER_TYPES = env("PERIMETER_TYPES").split(",")
ROOT_PERIMETER_TYPE = PERIMETER_TYPES[0]
ROOT_PERIMETER_ID = env.int("ROOT_PERIMETER_ID", default=0)
SHARED_FOLDER_NAME = "Mes requêtes reçues"

SESSION_COOKIE_NAME = "sessionid"
SESSION_COOKIE_AGE = 24 * 60 * 60

SIMPLE_JWT = {
    "USER_ID_FIELD": "username",
    "USER_ID_CLAIM": "username",
    "SIGNING_KEY": env.str("JWT_SIGNING_KEY").replace("\\n", "\n"),
    "ROTATE_REFRESH_TOKENS": True,
}

JWT_AUTH_MODE = "JWT"
OIDC_AUTH_MODE = "OIDC"

AUTHORIZATION_METHOD_HEADER = "AUTHORIZATIONMETHOD"
TRACE_ID_HEADER = "X-Trace-Id"
IMPERSONATING_HEADER = "X-Impersonate"
IMPERSONATION_EXPIRES_IN_HEADER = "X-Impersonation-Expires-In"
IMPERSONATION_INACTIVITY_TIMEOUT = env.int("IMPERSONATION_INACTIVITY_TIMEOUT", default=15)  # in minutes
# False: X-Impersonate without a session is still accepted, as before sessions existed (transition until the front opens sessions)
IMPERSONATION_SESSION_REQUIRED = env.bool("IMPERSONATION_SESSION_REQUIRED", default=False)

# CUSTOM EXCEPTION REPORTER
DEFAULT_EXCEPTION_REPORTER_FILTER = "admin_cohort.tools.exception_report_filter.CustomExceptionReporterFilter"

# COHORTS +20k
LAST_COUNT_VALIDITY = env.int("LAST_COUNT_VALIDITY", default=24)  # in hours
COHORT_SIZE_LIMIT = env.int("COHORT_SIZE_LIMIT", default=20_000)

# InfluxDB
INFLUXDB_TOKEN = env("INFLUXDB_DJANGO_TOKEN", default=NOTSET if INFLUXDB_ENABLED else "")
INFLUXDB_URL = env("INFLUXDB_URL", default=NOTSET if INFLUXDB_ENABLED else "")
INFLUXDB_ORG = env("INFLUXDB_ORG", default=NOTSET if INFLUXDB_ENABLED else "")
INFLUXDB_BUCKET = env("INFLUXDB_BUCKET", default=NOTSET if INFLUXDB_ENABLED else "")

# CACHE
CACHES = {"default": {"BACKEND": "django_redis.cache.RedisCache", "LOCATION": CELERY_BROKER_URL}}
if not env.bool("ENABLE_CACHE", default=False):
    CACHES = {"default": {"BACKEND": "admin_cohort.tools.cache.CustomDummyCache"}}

REST_FRAMEWORK_EXTENSIONS = {
    "DEFAULT_PARENT_LOOKUP_KWARG_NAME_PREFIX": "",
    "DEFAULT_USE_CACHE": "default",
    "DEFAULT_CACHE_RESPONSE_TIMEOUT": 24 * 60 * 60,
    "DEFAULT_CACHE_KEY_FUNC": "admin_cohort.tools.cache.construct_cache_key",
    "DEFAULT_CACHE_ERRORS": False,
}

# ACCESSES
ACCESS_MANAGERS_LIST_LINK = env.str("ACCESS_MANAGERS_LIST_LINK", default="")
ACCESS_EXPIRY_FIRST_ALERT_IN_DAYS = env.int("ACCESS_EXPIRY_FIRST_ALERT_IN_DAYS", default=30)
ACCESS_EXPIRY_SECOND_ALERT_IN_DAYS = env.int("ACCESS_EXPIRY_SECOND_ALERT_IN_DAYS", default=2)
# Enable access expiry alert emails. Should be True in PROD only, False in preprod/qualif/dev
# to prevent non-prod environments from sending alert emails after prod<->preprod swaps.
ENABLE_ACCESS_EXPIRY_ALERTS = env.bool("ENABLE_ACCESS_EXPIRY_ALERTS", default=False)
DEFAULT_ACCESS_VALIDITY_IN_DAYS = env.int("DEFAULT_ACCESS_VALIDITY_IN_DAYS", default=365)

# EXPORTS
DAYS_TO_KEEP_EXPORTED_FILES = env.int("DAYS_TO_KEEP_EXPORTED_FILES", default=7)
EXPORT_DOWNLOAD_TOKEN_MAX_AGE = env.int("EXPORT_DOWNLOAD_TOKEN_MAX_AGE", default=60)  # seconds

# WebSockets
WEBSOCKET_MANAGER = {"module": "admin_cohort.services.ws_event_manager", "manager_class": "WebsocketManager"}

CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {
            "hosts": [CELERY_BROKER_URL],
        },
    },
}

if SENTRY_DSN := env.str("SENTRY_DSN", default=""):
    init_telemetry(
        dsn=SENTRY_DSN,
        environment=ENVIRONMENT.lower(),
        release=env.str("SENTRY_RELEASE", default=""),
        traces_sample_rate=env.float("SENTRY_TRACES_SAMPLE_RATE", default=0.0),
    )
