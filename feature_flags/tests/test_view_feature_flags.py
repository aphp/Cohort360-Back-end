from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import force_authenticate

from accesses.models import Access, Perimeter, Role
from admin_cohort.tests.tests_tools import BaseTests, new_user_and_profile
from feature_flags.models import Audience, FeatureFlag, FeatureFlagHistory, HistoryAction
from feature_flags.views import FeatureFlagViewSet

FEATURE_FLAGS_URL = "/feature-flags/"


class FeatureFlagViewTestsBase(BaseTests):
    def setUp(self):
        super().setUp()
        self.aphp = Perimeter.objects.create(local_id=1, name="APHP", parent=None, type_source_value=settings.PERIMETER_TYPES[0], source_value="APHP")
        self.flags_manager = self.new_user_with_role(Role.objects.create(name="FEATURE FLAGS MANAGER", right_manage_feature_flags=True))
        self.flag = FeatureFlag.objects.create(key="SOME_FEATURE", label="Some feature", description="What the user sees")

    def new_user_with_role(self, role: Role):
        user, profile = new_user_and_profile()
        Access.objects.create(
            perimeter=self.aphp, role=role, profile=profile, start_datetime=timezone.now(), end_datetime=timezone.now() + timedelta(days=365)
        )
        return user


class FeatureFlagViewTests(FeatureFlagViewTestsBase):
    list_view = staticmethod(FeatureFlagViewSet.as_view({"get": "list"}))
    update_view = staticmethod(FeatureFlagViewSet.as_view({"patch": "partial_update"}))

    def list_flags(self, user):
        request = self.factory.get(FEATURE_FLAGS_URL)
        force_authenticate(request, user)
        response = self.list_view(request)
        response.render()
        return response

    def update_flag(self, user, data: dict, flag_id: int | None = None):
        flag_id = flag_id or self.flag.pk
        request = self.factory.patch(f"{FEATURE_FLAGS_URL}{flag_id}/", data=data, format="json")
        force_authenticate(request, user)
        response = self.update_view(request, id=flag_id)
        response.render()
        return response

    def test_list_flags_with_their_last_change(self):
        FeatureFlagHistory.objects.create(flag=self.flag, action=HistoryAction.ENABLED, author=self.flags_manager)
        never_changed = FeatureFlag.objects.create(key="OTHER_FEATURE", label="Other feature", description="What the user sees")
        response = self.list_flags(self.flags_manager)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        flags = {flag["key"]: flag for flag in response.data["results"]}
        self.assertEqual(flags[self.flag.key]["last_change"]["action"], HistoryAction.ENABLED)
        self.assertEqual(flags[self.flag.key]["last_change"]["author"]["username"], self.flags_manager.username)
        self.assertIsNone(flags[never_changed.key]["last_change"])

    def test_removed_flags_are_not_listed(self):
        self.flag.delete()
        response = self.list_flags(self.flags_manager)
        self.assertNotIn(self.flag.key, [flag["key"] for flag in response.data["results"]])

    def test_change_the_state_and_get_the_updated_flag(self):
        response = self.update_flag(self.flags_manager, {"enabled": True})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertTrue(response.data["enabled"])
        self.assertEqual(response.data["last_change"]["action"], HistoryAction.ENABLED)

    def test_switching_back_to_all_users_keeps_the_user_list(self):
        # the list is used again if the flag goes back to the user list mode
        self.flag.users.create(user=self.flags_manager)
        self.update_flag(self.flags_manager, {"audience": Audience.USER_LIST})
        self.update_flag(self.flags_manager, {"audience": Audience.ALL_USERS})
        self.assertEqual(self.flag.users.count(), 1)

    def test_fields_set_by_the_developers_cannot_be_changed(self):
        response = self.update_flag(self.flags_manager, {"enabled": True, "label": "New label"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        self.assertIn("label", response.data)
        self.flag.refresh_from_db()
        self.assertFalse(self.flag.enabled)

    def test_an_unknown_audience_is_refused(self):
        response = self.update_flag(self.flags_manager, {"audience": "EVERYBODY"})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)

    def test_nothing_to_change_is_refused(self):
        response = self.update_flag(self.flags_manager, {})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)

    def test_a_removed_flag_cannot_be_changed(self):
        self.flag.delete()
        response = self.update_flag(self.flags_manager, {"enabled": True})
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.content)

    def test_full_admin_can_manage_flags(self):
        full_admin = self.new_user_with_role(Role.objects.create(name="FULL ADMIN", right_full_admin=True))
        self.assertEqual(self.list_flags(full_admin).status_code, status.HTTP_200_OK)
        self.assertEqual(self.update_flag(full_admin, {"enabled": True}).status_code, status.HTTP_200_OK)

    def test_users_without_the_right_are_forbidden(self):
        # also on direct API calls
        user = self.new_user_with_role(Role.objects.create(name="USERS MANAGER", right_manage_users=True))
        self.assertEqual(self.list_flags(user).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.update_flag(user, {"enabled": True}).status_code, status.HTTP_403_FORBIDDEN)
        self.flag.refresh_from_db()
        self.assertFalse(self.flag.enabled)


class FeatureFlagUsersViewTests(FeatureFlagViewTestsBase):
    users_view = staticmethod(FeatureFlagViewSet.as_view({"get": "users", "post": "users"}))
    remove_user_view = staticmethod(FeatureFlagViewSet.as_view({"delete": "remove_user"}))

    def setUp(self):
        super().setUp()
        self.user_to_add, _ = new_user_and_profile()

    def call_users(self, user, method: str = "get", data: dict | None = None):
        url = f"{FEATURE_FLAGS_URL}{self.flag.pk}/users/"
        request = self.factory.post(url, data=data, format="json") if method == "post" else self.factory.get(url)
        force_authenticate(request, user)
        response = self.users_view(request, id=self.flag.pk)
        response.render()
        return response

    def remove(self, user, username: str):
        request = self.factory.delete(f"{FEATURE_FLAGS_URL}{self.flag.pk}/users/{username}/")
        force_authenticate(request, user)
        response = self.remove_user_view(request, id=self.flag.pk, username=username)
        response.render()
        return response

    def test_add_a_user_then_list_it(self):
        response = self.call_users(self.flags_manager, "post", {"username": self.user_to_add.username})
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        self.assertEqual(response.data["username"], self.user_to_add.username)
        self.assertFalse(response.data["has_active_access"])
        listed = self.call_users(self.flags_manager)
        self.assertEqual([row["username"] for row in listed.data["results"]], [self.user_to_add.username])

    def test_a_duplicate_is_refused_with_a_conflict(self):
        # the front shows an information message for a 409, not an error
        self.call_users(self.flags_manager, "post", {"username": self.user_to_add.username})
        response = self.call_users(self.flags_manager, "post", {"username": self.user_to_add.username})
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT, response.content)

    def test_an_unknown_user_cannot_be_added(self):
        response = self.call_users(self.flags_manager, "post", {"username": "0000000"})
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.content)

    def test_remove_a_user(self):
        self.call_users(self.flags_manager, "post", {"username": self.user_to_add.username})
        response = self.remove(self.flags_manager, self.user_to_add.username)
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT, response.content)
        self.assertFalse(self.flag.users.exists())

    def test_a_deleted_user_can_still_be_removed(self):
        self.call_users(self.flags_manager, "post", {"username": self.user_to_add.username})
        self.user_to_add.delete()
        response = self.remove(self.flags_manager, self.user_to_add.username)
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT, response.content)
        self.assertFalse(self.flag.users.exists())

    def test_removing_a_user_not_in_the_list_is_not_found(self):
        response = self.remove(self.flags_manager, self.user_to_add.username)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND, response.content)

    def test_users_without_the_right_cannot_read_or_change_the_list(self):
        user = self.new_user_with_role(Role.objects.create(name="USERS MANAGER", right_manage_users=True))
        self.flag.users.create(user=self.user_to_add)
        self.assertEqual(self.call_users(user).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.call_users(user, "post", {"username": user.username}).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.remove(user, self.user_to_add.username).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.flag.users.count(), 1)


class EnabledFeatureFlagsViewTests(FeatureFlagViewTestsBase):
    # built as the router does, so that the permission declared on the action applies
    enabled_view = staticmethod(FeatureFlagViewSet.as_view({"get": "enabled"}, **FeatureFlagViewSet.enabled.kwargs))

    def get_enabled(self, user):
        request = self.factory.get(f"{FEATURE_FLAGS_URL}enabled/")
        force_authenticate(request, user)
        response = self.enabled_view(request)
        response.render()
        return response

    def test_any_user_gets_only_the_keys_of_the_flags_open_to_them(self):
        # only keys, never the user lists
        user, _ = new_user_and_profile()
        self.flag.enabled = True
        self.flag.save()
        listed_flag = FeatureFlag.objects.create(key="LISTED_FEATURE", label="Listed", description="...", enabled=True, audience=Audience.USER_LIST)
        listed_flag.users.create(user=self.flags_manager)
        response = self.get_enabled(user)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertIn(self.flag.key, response.data)
        self.assertNotIn(listed_flag.key, response.data)

    def test_anonymous_users_are_refused(self):
        request = self.factory.get(f"{FEATURE_FLAGS_URL}enabled/")
        response = self.enabled_view(request)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
