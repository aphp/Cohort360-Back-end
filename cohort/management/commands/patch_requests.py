import importlib
import re
from types import ModuleType

from django.core.management.base import BaseCommand, CommandError

from cohort.scripts.query_request_updater import QueryRequestUpdater


def import_patch_script(version: str) -> ModuleType:
    unknown_version = CommandError(f"No patch script for version {version}")
    if not re.fullmatch(r"v\d+\.\d+\.\d+", version):
        raise unknown_version
    module_name = f"cohort.scripts.patch_requests_{version.replace('.', '')}"
    try:
        return importlib.import_module(module_name)
    except ModuleNotFoundError as e:
        if e.name != module_name:
            raise
        raise unknown_version from e


def load_updater(version: str) -> QueryRequestUpdater:
    for value in vars(import_patch_script(version)).values():
        if isinstance(value, QueryRequestUpdater) and value.version_name == version:
            if value.previous_version_name is None:
                raise CommandError(f"The {version} patch would rewrite the queries of any version, including newer ones")
            return value
    raise CommandError(f"No patch script for version {version}")


class Command(BaseCommand):
    help = "Upgrade the saved queries and filters to the given version. Dry run unless --apply is given."

    def add_arguments(self, parser):
        parser.add_argument("target_version", help="version of the patch script, e.g. v1.7.0")
        parser.add_argument("--apply", action="store_true", help="write the changes")
        parser.add_argument("--debug", action="store_true", help="save the queries before and after to temporary files (patient data)")
        parser.add_argument("--without-filters", action="store_true", help="only upgrade the query snapshots")

    def handle(self, *args, **options):
        updater = load_updater(options["target_version"])
        updater.update_old_query_snapshots(dry_run=not options["apply"], debug=options["debug"], with_filters=not options["without_filters"])
