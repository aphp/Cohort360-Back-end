from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError
from django.utils import timezone

from accesses.models import Access, Perimeter, Role
from admin_cohort.models import User
from admin_cohort.tests.tests_tools import TestCaseWithDBs, new_random_user, new_user_and_profile
from feature_flags.exceptions import UserAlreadyInList, UserNotInList
from feature_flags.models import Audience, FeatureFlag, FeatureFlagHistory, HistoryAction
from feature_flags.services.feature_flags import feature_flags_service


class UpdateFlagTests(TestCaseWithDBs):
    def setUp(self):
        self.flag = FeatureFlag.objects.create(key="SOME_FEATURE", label="Some feature", description="What the user sees")
        self.author = new_random_user()

    def history_actions(self) -> list[str]:
        return list(FeatureFlagHistory.objects.filter(flag=self.flag).order_by("id").values_list("action", flat=True))

    def test_each_change_writes_its_history_row_with_the_author(self):
        feature_flags_service.update_flag(flag=self.flag, changes={"enabled": True, "audience": Audience.USER_LIST}, author=self.author)
        self.flag.refresh_from_db()
        self.assertTrue(self.flag.enabled)
        self.assertEqual(self.flag.audience, Audience.USER_LIST)
        self.assertEqual(self.history_actions(), [HistoryAction.ENABLED, HistoryAction.RESTRICTED_TO_LIST])
        self.assertTrue(all(row.author == self.author for row in FeatureFlagHistory.objects.filter(flag=self.flag)))

    def test_each_value_has_its_own_action(self):
        changes = [{"enabled": True}, {"enabled": False}, {"audience": Audience.USER_LIST}, {"audience": Audience.ALL_USERS}]
        for change in changes:
            feature_flags_service.update_flag(flag=self.flag, changes=change, author=self.author)
        expected = [HistoryAction.ENABLED, HistoryAction.DISABLED, HistoryAction.RESTRICTED_TO_LIST, HistoryAction.OPENED_TO_ALL]
        self.assertEqual(self.history_actions(), expected)

    def test_setting_the_current_value_writes_no_history(self):
        # the flag is created disabled and open to all users
        feature_flags_service.update_flag(flag=self.flag, changes={"enabled": False, "audience": Audience.ALL_USERS}, author=self.author)
        self.assertEqual(self.history_actions(), [])

    def test_the_change_is_not_kept_when_its_history_cannot_be_written(self):
        # the change and its history row are saved together or not at all
        with self.assertRaises(IntegrityError):
            feature_flags_service.update_flag(flag=self.flag, changes={"enabled": True}, author=None)
        self.flag.refresh_from_db()
        self.assertFalse(self.flag.enabled)


class LastChangeTests(TestCaseWithDBs):
    def setUp(self):
        self.flag = FeatureFlag.objects.create(key="SOME_FEATURE", label="Some feature", description="What the user sees")

    def last_changes(self, flag: FeatureFlag) -> list:
        return feature_flags_service.with_last_change(FeatureFlag.objects.filter(pk=flag.pk)).get().last_changes

    def test_last_change_is_the_most_recent_history_row(self):
        author = new_random_user()
        FeatureFlagHistory.objects.create(flag=self.flag, action=HistoryAction.ENABLED, author=author)
        latest = FeatureFlagHistory.objects.create(flag=self.flag, action=HistoryAction.DISABLED, author=author)
        self.assertEqual(self.last_changes(self.flag), [latest])

    def test_a_flag_never_changed_has_no_last_change(self):
        self.assertEqual(self.last_changes(self.flag), [])


class FlagUsersTests(TestCaseWithDBs):
    def setUp(self):
        self.flag = FeatureFlag.objects.create(key="SOME_FEATURE", label="Some feature", description="What the user sees")
        self.author = new_random_user()
        self.user = new_random_user()

    def history_rows(self) -> list[tuple]:
        return list(FeatureFlagHistory.objects.filter(flag=self.flag).order_by("id").values_list("action", "user", "author"))

    def test_add_a_user_writes_its_history_row(self):
        feature_flags_service.add_user(flag=self.flag, user=self.user, author=self.author)
        self.assertTrue(self.flag.users.filter(user=self.user).exists())
        self.assertEqual(self.history_rows(), [(HistoryAction.USER_ADDED, self.user.pk, self.author.pk)])

    def test_a_user_already_in_the_list_is_refused_without_history(self):
        feature_flags_service.add_user(flag=self.flag, user=self.user, author=self.author)
        with self.assertRaises(UserAlreadyInList):
            feature_flags_service.add_user(flag=self.flag, user=self.user, author=self.author)
        self.assertEqual(self.flag.users.count(), 1)
        self.assertEqual(len(self.history_rows()), 1)

    def test_remove_a_user_writes_its_history_row(self):
        feature_flags_service.add_user(flag=self.flag, user=self.user, author=self.author)
        feature_flags_service.remove_user(flag=self.flag, user=self.user, author=self.author)
        self.assertFalse(self.flag.users.exists())
        self.assertEqual(self.history_rows()[-1], (HistoryAction.USER_REMOVED, self.user.pk, self.author.pk))

    def test_removing_a_user_not_in_the_list_is_refused_without_history(self):
        with self.assertRaises(UserNotInList):
            feature_flags_service.remove_user(flag=self.flag, user=self.user, author=self.author)
        self.assertEqual(self.history_rows(), [])

    def test_namesakes_are_ordered_by_username(self):
        namesakes = [new_random_user() for _ in range(3)]
        for user in namesakes:
            user.firstname, user.lastname = "John", "DOE"
            user.save()
            self.flag.users.create(user=user)
        listed = list(feature_flags_service.list_users(self.flag).values_list("user_id", flat=True))
        self.assertEqual(listed, sorted(user.username for user in namesakes))


class ActiveAccessTests(TestCaseWithDBs):
    def setUp(self):
        self.flag = FeatureFlag.objects.create(key="SOME_FEATURE", label="Some feature", description="What the user sees")
        self.perimeter = Perimeter.objects.create(local_id=1, name="APHP", type_source_value=settings.PERIMETER_TYPES[0], source_value="APHP")
        self.role = Role.objects.create(name="DATA READER", right_read_patient_nominative=True)

    def user_in_list(self, profile_is_active: bool = True, access_dates: tuple | None = None) -> User:
        user, profile = new_user_and_profile()
        profile.is_active = profile_is_active
        profile.save()
        if access_dates:
            start, end = access_dates
            Access.objects.create(profile=profile, role=self.role, perimeter=self.perimeter, start_datetime=start, end_datetime=end)
        self.flag.users.create(user=user)
        return user

    def test_active_access_is_an_active_profile_with_an_access_valid_today(self):
        now = timezone.now()
        cases = {
            "valid access": (self.user_in_list(access_dates=(now - timedelta(days=1), now + timedelta(days=1))), True),
            "expired access": (self.user_in_list(access_dates=(now - timedelta(days=10), now - timedelta(days=1))), False),
            "future access": (self.user_in_list(access_dates=(now + timedelta(days=1), now + timedelta(days=10))), False),
            "inactive profile": (self.user_in_list(profile_is_active=False, access_dates=(now - timedelta(days=1), now + timedelta(days=1))), False),
            "no access": (self.user_in_list(), False),
        }
        has_active_access = dict(feature_flags_service.list_users(self.flag).values_list("user_id", "has_active_access"))
        for case, (user, expected) in cases.items():
            with self.subTest(case=case):
                self.assertEqual(has_active_access[user.pk], expected)


class EnabledKeysTests(TestCaseWithDBs):
    def setUp(self):
        self.user = new_random_user()

    def new_flag(self, key: str, enabled: bool, audience: str, users: tuple = ()) -> FeatureFlag:
        flag = FeatureFlag.objects.create(key=key, label=key, description="What the user sees", enabled=enabled, audience=audience)
        for user in users:
            flag.users.create(user=user)
        return flag

    def test_resolution_rules(self):
        cases = [
            # a disabled flag is closed to all, whatever its audience and its list
            ("DISABLED_FOR_ALL", False, Audience.ALL_USERS, (), False),
            ("DISABLED_WITH_THE_USER_IN_LIST", False, Audience.USER_LIST, (self.user,), False),
            ("ENABLED_FOR_ALL", True, Audience.ALL_USERS, (), True),
            ("ENABLED_WITH_THE_USER_IN_LIST", True, Audience.USER_LIST, (self.user,), True),
            ("ENABLED_WITH_OTHERS_IN_LIST", True, Audience.USER_LIST, (new_random_user(),), False),
            ("ENABLED_WITH_AN_EMPTY_LIST", True, Audience.USER_LIST, (), False),
            # the list is kept but has no effect when the flag is open to all users
            ("ENABLED_FOR_ALL_WITH_OTHERS_IN_LIST", True, Audience.ALL_USERS, (new_random_user(),), True),
        ]
        for key, enabled, audience, users, _ in cases:
            self.new_flag(key, enabled, audience, users)
        enabled_keys = feature_flags_service.enabled_keys(self.user)
        for key, *_, expected in cases:
            with self.subTest(flag=key):
                self.assertEqual(key in enabled_keys, expected)

    def test_removed_flags_are_never_open(self):
        self.new_flag("REMOVED_FEATURE", True, Audience.ALL_USERS).delete()
        self.assertNotIn("REMOVED_FEATURE", feature_flags_service.enabled_keys(self.user))
