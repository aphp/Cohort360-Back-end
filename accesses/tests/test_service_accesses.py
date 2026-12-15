from datetime import timedelta

from django.utils import timezone

from accesses.models import Role, Access
from accesses.services.accesses import accesses_service
from accesses.tests.base import AccessesAppTestsBase
from admin_cohort.tests.tests_tools import new_user_and_profile


class CanUserManageAccessTests(AccessesAppTestsBase):
    def test_role_with_only_the_right_to_extract_export_purposes_requires_managing_data_accesses_on_the_perimeter(self):
        # The extraction lists the exports of all users: the role must not be assignable by any accesses manager on any perimeter
        role_purposes_extractor = Role.objects.create(name="PURPOSES EXTRACTOR", right_extract_export_purposes=True)
        user_admin_accesses_manager_on_p1, profile = new_user_and_profile()
        Access.objects.create(
            profile=profile,
            role=self.role_admin_accesses_manager,
            perimeter=self.p1,
            start_datetime=timezone.now(),
            end_datetime=timezone.now() + timedelta(days=365),
        )
        for perimeter, can_manage in ((self.p1, True), (self.p0, False)):
            target_access = {"role": role_purposes_extractor, "perimeter": perimeter}
            self.assertEqual(accesses_service.can_user_manage_access(user=user_admin_accesses_manager_on_p1, target_access=target_access), can_manage)


class CanUserManageFeatureFlagsTests(AccessesAppTestsBase):
    def test_user_with_the_right_can_manage_feature_flags(self):
        role = Role.objects.create(name="FEATURE FLAGS MANAGER", right_manage_feature_flags=True)
        self.create_new_access_for_user(profile=self.profile_y, role=role, perimeter=self.aphp)
        self.assertTrue(accesses_service.user_can_manage_feature_flags(self.user_y))

    def test_full_admin_can_manage_feature_flags(self):
        role = Role.objects.create(name="ADMIN ONLY", right_full_admin=True)
        self.create_new_access_for_user(profile=self.profile_y, role=role, perimeter=self.aphp)
        self.assertTrue(accesses_service.user_can_manage_feature_flags(self.user_y))

    def test_porthab_full_admin_can_manage_feature_flags(self):
        self.user_y.porthab_rights = frozenset({"right_full_admin"})
        self.assertTrue(accesses_service.user_can_manage_feature_flags(self.user_y))

    def test_user_without_the_right_cannot_manage_feature_flags(self):
        self.create_new_access_for_user(profile=self.profile_y, role=self.role_admin_accesses_manager, perimeter=self.aphp)
        self.assertFalse(accesses_service.user_can_manage_feature_flags(self.user_y))

    def test_only_a_full_admin_can_grant_the_right(self):
        # Managing feature flags changes Cohort360 for every user: an accesses manager must not be able to grant it
        role = Role.objects.create(name="FEATURE FLAGS MANAGER", right_manage_feature_flags=True)
        self.create_new_access_for_user(profile=self.profile_y, role=self.role_admin_accesses_manager, perimeter=self.aphp)
        target_access = {"role": role, "perimeter": self.aphp}
        self.assertFalse(accesses_service.can_user_manage_access(user=self.user_y, target_access=target_access))
