from django.db import IntegrityError, transaction
from django.db.models import ProtectedError

from admin_cohort.tests.tests_tools import TestCaseWithDBs, new_random_user
from feature_flags.models import Audience, FeatureFlag, FeatureFlagHistory, FeatureFlagUser, HistoryAction


class FeatureFlagTests(TestCaseWithDBs):
    def setUp(self):
        self.flag = FeatureFlag.objects.create(key="SOME_FEATURE", label="Some feature", description="What the user sees")

    def test_default_values_of_a_new_flag(self):
        self.assertTrue(self.flag.is_temporary)
        self.assertFalse(self.flag.enabled)
        self.assertEqual(self.flag.audience, Audience.ALL_USERS)

    def test_key_of_a_removed_flag_is_never_reused(self):
        self.flag.delete()
        with self.assertRaises(IntegrityError), transaction.atomic():
            FeatureFlag.objects.create(key="SOME_FEATURE", label="Another feature", description="Something else")

    def test_removed_flag_is_kept(self):
        self.flag.delete()
        self.assertFalse(FeatureFlag.objects.filter(key="SOME_FEATURE").exists())
        self.assertTrue(FeatureFlag.objects.all(even_deleted=True).filter(key="SOME_FEATURE").exists())

    def test_flag_with_history_cannot_be_really_deleted(self):
        FeatureFlagHistory.objects.create(flag=self.flag, action=HistoryAction.ENABLED, author=new_random_user())
        with self.assertRaises(ProtectedError):
            FeatureFlag.objects.all(even_deleted=True).filter(pk=self.flag.pk).delete()


class FeatureFlagUserTests(TestCaseWithDBs):
    def setUp(self):
        self.flag = FeatureFlag.objects.create(key="SOME_FEATURE", label="Some feature", description="What the user sees")
        self.user = new_random_user()

    def test_user_is_unique_in_a_flag_list(self):
        FeatureFlagUser.objects.create(flag=self.flag, user=self.user)
        with self.assertRaises(IntegrityError), transaction.atomic():
            FeatureFlagUser.objects.create(flag=self.flag, user=self.user)

    def test_removed_user_can_be_added_again(self):
        FeatureFlagUser.objects.create(flag=self.flag, user=self.user).delete()
        self.assertFalse(FeatureFlagUser.objects.filter(flag=self.flag, user=self.user).exists())
        FeatureFlagUser.objects.create(flag=self.flag, user=self.user)
        self.assertEqual(FeatureFlagUser.objects.filter(flag=self.flag, user=self.user).count(), 1)
