from django.db import IntegrityError, transaction
from django.db.migrations.loader import MigrationLoader
from django.db.models import ProtectedError

from admin_cohort.tests.tests_tools import TestCaseWithDBs, new_random_user
from feature_flags.migration_helpers import create_feature_flag, rollback_feature_flag_creation, remove_feature_flag, rollback_feature_flag_removal
from feature_flags.models import Audience, FeatureFlag, FeatureFlagHistory, HistoryAction

# the models as a migration sees them: without the manager of the current models that hides the removed flags
apps = MigrationLoader(None).project_state(("feature_flags", "0002_existing_feature_flags")).apps


class MigrationHelpersTests(TestCaseWithDBs):
    def create(self, key: str = "SOME_FEATURE", **kwargs):
        create_feature_flag(apps, key=key, label="Some feature", description="What the user sees", is_temporary=True, **kwargs)

    def test_a_created_flag_is_closed_and_has_no_history(self):
        self.create()
        flag = FeatureFlag.objects.get(key="SOME_FEATURE")
        self.assertFalse(flag.enabled)
        self.assertEqual(flag.audience, Audience.ALL_USERS)
        self.assertFalse(FeatureFlagHistory.objects.filter(flag=flag).exists())

    def test_a_flag_can_be_created_with_its_state_and_audience(self):
        self.create(enabled=True, audience=Audience.USER_LIST)
        flag = FeatureFlag.objects.get(key="SOME_FEATURE")
        self.assertTrue(flag.enabled)
        self.assertEqual(flag.audience, Audience.USER_LIST)

    def test_the_key_of_a_removed_flag_cannot_be_reused(self):
        self.create()
        remove_feature_flag(apps, key="SOME_FEATURE")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.create()

    def test_a_removed_flag_leaves_the_screen_and_keeps_its_history(self):
        self.create()
        flag = FeatureFlag.objects.get(key="SOME_FEATURE")
        FeatureFlagHistory.objects.create(flag=flag, action=HistoryAction.ENABLED, author=new_random_user())
        remove_feature_flag(apps, key="SOME_FEATURE")
        self.assertFalse(FeatureFlag.objects.filter(key="SOME_FEATURE").exists())
        # soft delete: the flag is still in the database, with its removal date
        removed = FeatureFlag.objects.all(even_deleted=True).get(key="SOME_FEATURE")
        self.assertIsNotNone(removed.delete_datetime)
        self.assertTrue(FeatureFlagHistory.objects.filter(flag=flag).exists())

    def test_a_removal_can_be_rolled_back(self):
        self.create()
        remove_feature_flag(apps, key="SOME_FEATURE")
        rollback_feature_flag_removal(apps, key="SOME_FEATURE")
        self.assertTrue(FeatureFlag.objects.filter(key="SOME_FEATURE").exists())

    def test_a_creation_can_be_rolled_back_while_the_flag_was_never_changed(self):
        self.create()
        rollback_feature_flag_creation(apps, key="SOME_FEATURE")
        self.assertFalse(FeatureFlag.objects.all(even_deleted=True).filter(key="SOME_FEATURE").exists())

    def test_a_creation_cannot_be_rolled_back_once_the_flag_was_changed(self):
        self.create()
        flag = FeatureFlag.objects.get(key="SOME_FEATURE")
        FeatureFlagHistory.objects.create(flag=flag, action=HistoryAction.ENABLED, author=new_random_user())
        with self.assertRaises(ProtectedError):
            rollback_feature_flag_creation(apps, key="SOME_FEATURE")


class ExistingFlagsMigrationTests(TestCaseWithDBs):
    def test_the_existing_flags_are_created_closed_with_their_type(self):
        flags = {flag.key: flag for flag in FeatureFlag.objects.filter(key__in=["exportPurpose", "onboarding", "contact", "locationMap"])}
        self.assertEqual(sorted(flags), ["contact", "exportPurpose", "locationMap", "onboarding"])
        self.assertTrue(all(not flag.enabled and flag.audience == Audience.ALL_USERS for flag in flags.values()))
        self.assertEqual({key for key, flag in flags.items() if flag.is_temporary}, {"exportPurpose", "onboarding"})
