import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError

from admin_cohort.tests.tests_tools import TestCaseWithDBs, new_random_user
from feature_flags.models import Audience, FeatureFlag, FeatureFlagHistory

COMMAND_LOGGER = "feature_flags.management.commands.import_feature_flag_users"


class ImportFeatureFlagUsersTests(TestCaseWithDBs):
    def setUp(self):
        self.flag = FeatureFlag.objects.create(key="SOME_FEATURE", label="Some feature", description="What the user sees")
        self.alice = new_random_user()
        self.bob = new_random_user()
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp_dir.cleanup)

    def file_with(self, *lines: str) -> str:
        path = Path(self.tmp_dir.name) / "users.txt"
        path.write_text("\n".join(lines), encoding="utf-8")
        return str(path)

    def run_command(self, *args) -> str:
        out = StringIO()
        call_command("import_feature_flag_users", *args, stdout=out)
        return out.getvalue()

    def listed(self) -> set[str]:
        return set(self.flag.users.values_list("user_id", flat=True))

    def test_the_users_of_the_file_are_added_to_the_list(self):
        self.run_command("SOME_FEATURE", self.file_with(self.alice.username, "", f"  {self.bob.username}  ", self.alice.username))
        self.assertEqual(self.listed(), {self.alice.username, self.bob.username})

    def test_users_already_in_the_list_are_kept(self):
        self.flag.users.create(user=self.alice)
        output = self.run_command("SOME_FEATURE", self.file_with(self.alice.username, self.bob.username))
        self.assertEqual(self.listed(), {self.alice.username, self.bob.username})
        self.assertIn("1 user(s) added", output)
        self.assertIn("1 already in the list", output)

    def test_unknown_and_deleted_users_are_reported_and_skipped(self):
        self.bob.delete()
        output = self.run_command("SOME_FEATURE", self.file_with(self.alice.username, self.bob.username, "0000000"))
        self.assertEqual(self.listed(), {self.alice.username})
        self.assertIn(f"Unknown or deleted: {self.bob.username}, 0000000", output)

    def test_a_dry_run_changes_nothing(self):
        with self.assertNoLogs(COMMAND_LOGGER):
            output = self.run_command("SOME_FEATURE", self.file_with(self.alice.username), "--dry-run")
        self.assertEqual(self.listed(), set())
        self.assertIn("1 user(s) would be added (dry run, nothing changed)", output)

    def test_the_import_is_traced_in_the_logs(self):
        with self.assertLogs(COMMAND_LOGGER, level="INFO") as logs:
            self.run_command("SOME_FEATURE", self.file_with(self.alice.username, self.bob.username))
        self.assertEqual(logs.output, [f"INFO:{COMMAND_LOGGER}:Feature flag `SOME_FEATURE`: 2 user(s) imported from a file"])

    def test_the_state_of_the_flag_is_unchanged_and_no_history_is_written(self):
        self.run_command("SOME_FEATURE", self.file_with(self.alice.username))
        self.flag.refresh_from_db()
        self.assertFalse(self.flag.enabled)
        self.assertEqual(self.flag.audience, Audience.ALL_USERS)
        self.assertFalse(FeatureFlagHistory.objects.filter(flag=self.flag).exists())

    def test_an_unknown_or_removed_flag_is_refused(self):
        self.flag.delete()
        with self.assertRaises(CommandError):
            self.run_command("SOME_FEATURE", self.file_with(self.alice.username))
        with self.assertRaises(CommandError):
            self.run_command("OTHER_FEATURE", self.file_with(self.alice.username))

    def test_a_missing_file_is_refused(self):
        with self.assertRaises(CommandError):
            self.run_command("SOME_FEATURE", str(Path(self.tmp_dir.name) / "missing.txt"))
