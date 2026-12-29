import os

from django.apps import AppConfig

env = os.environ


class AccessConfig(AppConfig):
    name = "accesses"

    FHIR_URL = env.get("FHIR_URL")
    POST_AUTH_HOOKS = ["accesses.utils.impersonate_hook"]

    def ready(self):
        from accesses import signals  # noqa: F401  # connects the logout receiver
