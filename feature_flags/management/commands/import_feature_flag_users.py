import logging
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from admin_cohort.models import User
from feature_flags.models import FeatureFlag, FeatureFlagUser

logger = logging.getLogger(__name__)


def read_usernames(path: str) -> list[str]:
    """One username per line, blank lines ignored, each username kept once in the order of the file"""
    try:
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    except OSError as e:
        raise CommandError(f"Cannot read the file `{path}`: {e}") from e
    return list(dict.fromkeys(line.strip() for line in lines if line.strip()))


class Command(BaseCommand):
    help = (
        "Adds the users of a file to the user list of a feature flag, to take over the lists of the configuration of the front. "
        "The file holds one username per line and is never stored in the repository: the lists hold real identifiers. "
        "Users already in the list are kept, unknown or deleted users are reported and skipped. "
        "The state and the audience of the flag are not changed, and no history is written, as for the migrations: the import is traced in the logs."
    )

    def add_arguments(self, parser):
        parser.add_argument("key", help="Key of the feature flag")
        parser.add_argument("file", help="Path of the file, one username per line")
        parser.add_argument("--dry-run", action="store_true", help="Shows what would be done without changing anything")

    def handle(self, *args, **options):
        flag = FeatureFlag.objects.filter(key=options["key"]).first()
        if flag is None:
            raise CommandError(f"No feature flag `{options['key']}`, or it was removed")
        usernames = read_usernames(options["file"])

        # deleted users are not returned: they are reported as unknown
        known = set(User.objects.filter(username__in=usernames).values_list("username", flat=True))
        already_in_list = set(flag.users.filter(user_id__in=known).values_list("user_id", flat=True))
        to_add = [username for username in usernames if username in known and username not in already_in_list]
        unknown = [username for username in usernames if username not in known]

        if not options["dry_run"]:
            with transaction.atomic():
                # ignore_conflicts: a user added from the screen meanwhile is not an error
                FeatureFlagUser.objects.bulk_create([FeatureFlagUser(flag=flag, user_id=username) for username in to_add], ignore_conflicts=True)
            # no history is written for the import: the logs keep a trace of it
            logger.info("Feature flag `%s`: %s user(s) imported from a file", flag.key, len(to_add))

        added = "would be added (dry run, nothing changed)" if options["dry_run"] else "added"
        self.stdout.write(
            f"{len(to_add)} user(s) {added} to `{flag.key}`, {len(already_in_list)} already in the list, {len(unknown)} unknown or deleted."
        )
        if unknown:
            self.stdout.write(f"Unknown or deleted: {', '.join(unknown)}")
        self.stdout.write(f"State of the flag, unchanged: enabled={flag.enabled}, audience={flag.audience}.")
