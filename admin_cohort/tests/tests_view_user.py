from datetime import timedelta
from urllib.parse import quote
from unittest import mock

from django.utils import timezone
from django.conf import settings
from rest_framework import status
from rest_framework.request import Request
from rest_framework.test import APIClient, force_authenticate

from accesses.models import Access, Role, Perimeter, Profile
from accesses.porthab import PorthabGrants, apply_grants
from admin_cohort.exceptions import ServerError
from admin_cohort.models import User
from admin_cohort.tests.tests_tools import BaseTests
from admin_cohort.tools.cache import construct_cache_key
from admin_cohort.views import UserViewSet

USERS_URL = "/users"

MANUAL_SOURCE = settings.ACCESS_SOURCES[0]


class ObjectView(object):
    def __init__(self, d):
        self.__dict__ = d


class UserTests(BaseTests):
    def setUp(self):
        super(UserTests, self).setUp()
        #         main_admin(aphp)
        #        /    \
        # u1admin(h1)  u2admin(h2)
        #                |
        #             u1pseudo(h3)
        self.aphp = Perimeter.objects.create(
            **dict(local_id=1, name="APHP", parent=None, type_source_value=settings.PERIMETER_TYPES[0], source_value="APHP")
        )
        self.hospital1 = Perimeter.objects.create(
            **dict(local_id=11, name="Hospital 01", parent=self.aphp, type_source_value=settings.PERIMETER_TYPES[2], source_value="Hospital 01")
        )
        self.hospital2 = Perimeter.objects.create(
            **dict(local_id=12, name="Hospital 02", parent=self.aphp, type_source_value=settings.PERIMETER_TYPES[2], source_value="Hospital 02")
        )
        self.hospital3 = Perimeter.objects.create(
            **dict(local_id=13, name="Hospital 03", parent=self.aphp, type_source_value=settings.PERIMETER_TYPES[2], source_value="Hospital 03")
        )

        self.role_full_admin = Role.objects.create(**dict([(f, True) for f in self.all_rights]), name="Admin full role")
        self.pseudo_anonymised_data_role = Role.objects.create(
            **{**dict([(f, False) for f in self.all_rights]), "right_read_patient_pseudonymized": True}, name="Pseudo anonymised data role"
        )

        self.admin_user = User.objects.create(username="000000", firstname="Admin", lastname="ADMIN", email="admin@aphp.fr")
        self.user1 = User.objects.create(username="1111111", firstname="User 01", lastname="USER01", email="user01@aphp.fr")
        self.user2 = User.objects.create(username="2222222", firstname="User 02", lastname="USER02", email="user02@aphp.fr")
        self.user3 = User.objects.create(username="3333333", firstname="User 03", lastname="USER03", email="user03@aphp.fr")

        self.admin_profile = Profile.objects.create(source=MANUAL_SOURCE, user=self.admin_user, is_active=True)
        self.profile1 = Profile.objects.create(source=MANUAL_SOURCE, user=self.user1, is_active=True)
        self.profile2 = Profile.objects.create(source=MANUAL_SOURCE, user=self.user2, is_active=True)
        self.profile3 = Profile.objects.create(source=MANUAL_SOURCE, user=self.user3, is_active=False)

        self.admin_access = Access.objects.create(
            perimeter_id=self.aphp.id,
            role=self.role_full_admin,
            profile=self.admin_profile,
            start_datetime=timezone.now(),
            end_datetime=timezone.now() + timedelta(days=365),
        )
        self.access_user1_admin_h1 = Access.objects.create(
            perimeter_id=self.hospital1.id,
            role=self.role_full_admin,
            profile=self.profile1,
            start_datetime=timezone.now(),
            end_datetime=timezone.now() + timedelta(days=365),
        )
        self.access_user2_admin_h2 = Access.objects.create(
            perimeter_id=self.hospital2.id,
            role=self.role_full_admin,
            profile=self.profile2,
            start_datetime=timezone.now(),
            end_datetime=timezone.now() + timedelta(days=365),
        )
        self.access_user1_pseudo_h3 = Access.objects.create(
            perimeter_id=self.hospital3.id,
            role=self.pseudo_anonymised_data_role,
            profile=self.profile1,
            start_datetime=timezone.now(),
            end_datetime=timezone.now() + timedelta(days=365),
        )


class UserTestsAsAdmin(UserTests):
    def test_get_user_as_main_admin(self):
        # As a main admin, I can get a user's full data
        request = self.factory.get(USERS_URL)
        force_authenticate(request, self.admin_user)
        response = UserViewSet.as_view({"get": "retrieve"})(request, username=self.user1.username)
        response.render()
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        user_found = ObjectView(self.get_response_payload(response))
        self.assertEqual(user_found.username, self.user1.username)
        self.assertEqual(user_found.email, self.user1.email)

    def _get_users(self, filter_active: bool):
        request = self.factory.get(USERS_URL + ("?with_access=true" if filter_active else ""))
        force_authenticate(request, self.admin_user)
        response = UserViewSet.as_view({"get": "list"})(request)
        response.render()
        return response

    def _check_users(self, response, users_to_find):
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        users_found = [ObjectView(u) for u in self.get_response_payload(response)["results"]]

        user_found_ids = [p.username for p in users_found]
        users_to_find_ids = [p.username for p in users_to_find]
        msg = "\n".join(["", "got", str(user_found_ids), "should be", str(users_to_find_ids)])
        for i in users_to_find_ids:
            self.assertIn(i, user_found_ids, msg=msg)
        self.assertEqual(len(user_found_ids), len(users_to_find), msg=msg)

    def test_get_active_users_as_main_admin(self):
        # As a main admin, I can retrieve all users' full data
        response = self._get_users(True)
        users_to_find = [self.user1, self.user2, self.admin_user]
        self._check_users(response, users_to_find)

    def test_get_users_as_main_admin(self):
        # As a main admin, I can retrieve all users' full data
        response = self._get_users(False)
        users_to_find = [self.user1, self.user2, self.admin_user, self.user3]
        self._check_users(response, users_to_find)

    def test_create_user_with_password(self):
        data = dict(username="999999", firstname="New", lastname="USER", email="new.user@aphp.fr", password="password")
        request = self.factory.post(USERS_URL, data, format="json")
        force_authenticate(request, self.admin_user)
        response = UserViewSet.as_view({"post": "create"})(request)
        response.render()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertNotIn("password", response.data)
        user = User.objects.get(pk=data["username"])
        self.assertTrue(user.password is not None)
        self.assertNotEqual(user.password, data["password"])  # password is hashed

    def test_create_user_without_password(self):
        data = dict(username="999999", firstname="New", lastname="USER", email="new.user@aphp.fr")
        request = self.factory.post(USERS_URL, data, format="json")
        force_authenticate(request, self.admin_user)
        response = UserViewSet.as_view({"post": "create"})(request)
        response.render()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        user = User.objects.get(pk=data["username"])
        self.assertTrue(user.password is None)

    def test_update_user_success(self):
        patch_data = dict(email="updated.email.address@aphp.fr")
        request = self.factory.patch(USERS_URL, patch_data, format="json")
        force_authenticate(request, self.admin_user)
        response = UserViewSet.as_view({"patch": "partial_update"})(request, username=self.user2.username)
        response.render()
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        user = User.objects.get(pk=self.user2.username)
        self.check_unupdatable_not_updated(user, self.user2)

    def test_delete_user_permission_denied(self):
        request = self.factory.delete(USERS_URL)
        force_authenticate(request, self.admin_user)
        response = UserViewSet.as_view({"delete": "destroy"})(request, username=self.user2.username)
        response.render()
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN, response.content)
        user2 = User.objects.get(pk=self.user2.username)
        self.assertIsNotNone(user2)

    def test_check_user_exists_in_db(self):
        request = self.factory.get(f"{USERS_URL}/{self.user1.username}/check")
        force_authenticate(request, self.admin_user)
        response = UserViewSet.as_view({"get": "check_user_exists"})(request, username=self.user1.username)
        response.render()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        result = response.data
        self.assertTrue(result["already_exists"])
        self.assertFalse(result["found"])

    def test_check_user_exists_with_invalid_username(self):
        invalid_username = "!@#$%^&*()"
        request = self.factory.get(f"{USERS_URL}/{invalid_username}/check")
        force_authenticate(request, self.admin_user)
        response = UserViewSet.as_view({"get": "check_user_exists"})(request, username=invalid_username)
        response.render()
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @mock.patch("admin_cohort.views.users.users_service.try_hooks")
    def test_check_user_exists_found_using_hooks_success(self, mock_try_hooks):
        mock_try_hooks.return_value = {
            "username": "username",
            "firstname": "Firstname",
            "lastname": "LASTNAME",
            "email": "username.email@backend.com",
        }
        random_username = "1234567"
        request = self.factory.get(f"{USERS_URL}/{random_username}/check")
        force_authenticate(request, self.admin_user)
        response = UserViewSet.as_view({"get": "check_user_exists"})(request, username=random_username)
        response.render()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        result = response.data
        self.assertFalse(result["already_exists"])
        self.assertTrue(result["found"])

    @mock.patch("admin_cohort.views.users.users_service.try_hooks")
    def test_check_user_exists_not_found_using_hooks_success(self, mock_try_hooks):
        mock_try_hooks.return_value = None
        random_username = "1234567"
        request = self.factory.get(f"{USERS_URL}/{random_username}/check")
        force_authenticate(request, self.admin_user)
        response = UserViewSet.as_view({"get": "check_user_exists"})(request, username=random_username)
        response.render()
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    @mock.patch("admin_cohort.views.users.users_service.try_hooks")
    def test_check_user_exists_hooks_error(self, mock_try_hooks):
        mock_try_hooks.side_effect = ServerError()
        random_username = "1234567"
        request = self.factory.get(f"{USERS_URL}/{random_username}/check")
        force_authenticate(request, self.admin_user)
        response = UserViewSet.as_view({"get": "check_user_exists"})(request, username=random_username)
        response.render()
        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    def test_user_serializer_exposes_onboarding_fields(self):
        request = self.factory.get(USERS_URL)
        force_authenticate(request, self.admin_user)
        response = UserViewSet.as_view({"get": "retrieve"})(request, username=self.user1.username)
        response.render()
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        payload = self.get_response_payload(response)
        self.assertIn("onboarding_step", payload)
        self.assertIn("onboarding_completed_at", payload)
        self.assertIn("charter_signed_at", payload)


ONBOARDING_URL = "/users/me/onboarding/"


class UserOnboardingTests(UserTests):
    def _patch_onboarding(self, user, data):
        # go through the router so the action's permission_classes (IsAuthenticated) apply
        client = APIClient()
        client.force_authenticate(user)
        return client.patch(ONBOARDING_URL, data, format="json")

    def _advance_to_step(self, user, target):
        # steps are linear (current + 1 only), so reach `target` one step at a time
        user.refresh_from_db()
        response = None
        for step in range(user.onboarding_step + 1, target + 1):
            response = self._patch_onboarding(user, dict(onboarding_step=step))
        return response

    def test_pre_onboarding_user_can_advance_to_first_step(self):
        User.objects.filter(pk=self.user1.pk).update(onboarding_step=-1)
        self.user1.refresh_from_db()
        response = self._patch_onboarding(self.user1, dict(onboarding_step=1))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.user1.refresh_from_db()
        self.assertEqual(self.user1.onboarding_step, 1)

    def test_advance_onboarding_step(self):
        # user3 has no admin rights: this proves the endpoint is self-scoped, not gated by UsersPermission
        response = self._patch_onboarding(self.user3, dict(onboarding_step=1))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.user3.refresh_from_db()
        self.assertEqual(self.user3.onboarding_step, 1)
        self.assertIsNone(self.user3.onboarding_completed_at)
        self.assertEqual(self.user3.updated_by_id, self.user3.username)

    def test_completing_last_step_sets_completed_at(self):
        response = self._advance_to_step(self.user1, User.ONBOARDING_TOTAL_STEPS)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.user1.refresh_from_db()
        self.assertEqual(self.user1.onboarding_step, User.ONBOARDING_TOTAL_STEPS)
        self.assertIsNotNone(self.user1.onboarding_completed_at)

    def test_completed_at_is_not_overwritten(self):
        self._advance_to_step(self.user1, User.ONBOARDING_TOTAL_STEPS)
        self.user1.refresh_from_db()
        first_completion = self.user1.onboarding_completed_at
        self._patch_onboarding(self.user1, dict(onboarding_step=User.ONBOARDING_TOTAL_STEPS))
        self.user1.refresh_from_db()
        self.assertEqual(self.user1.onboarding_completed_at, first_completion)

    def test_onboarding_is_self_scoped(self):
        # patching as user1 must never touch another user's onboarding
        self._advance_to_step(self.user1, 2)
        self.user2.refresh_from_db()
        self.assertEqual(self.user2.onboarding_step, 0)
        self.assertIsNone(self.user2.onboarding_completed_at)

    def test_step_cannot_decrease(self):
        self._advance_to_step(self.user1, 2)
        response = self._patch_onboarding(self.user1, dict(onboarding_step=1))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        self.user1.refresh_from_db()
        self.assertEqual(self.user1.onboarding_step, 2)

    def test_step_out_of_range_rejected(self):
        response = self._patch_onboarding(self.user1, dict(onboarding_step=User.ONBOARDING_TOTAL_STEPS + 1))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        self.user1.refresh_from_db()
        self.assertEqual(self.user1.onboarding_step, 0)

    def test_step_cannot_skip_ahead(self):
        # navigation is linear (RG3305.02): a step can only progress one at a time
        response = self._patch_onboarding(self.user1, dict(onboarding_step=2))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        self.user1.refresh_from_db()
        self.assertEqual(self.user1.onboarding_step, 0)

    def test_requires_authentication(self):
        client = APIClient()
        response = client.patch(ONBOARDING_URL, dict(onboarding_step=1), format="json")
        self.assertIn(response.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))


CHARTER_URL = "/users/me/onboarding/charter/"


class CharterSignatureTests(UserTests):
    def _sign_charter(self, user):
        # go through the router so the action's permission_classes (IsAuthenticated) apply
        client = APIClient()
        client.force_authenticate(user)
        return client.post(CHARTER_URL, format="json")

    def test_signing_records_the_timestamp(self):
        # user3 has no admin rights: this proves the endpoint is self-scoped, not gated by UsersPermission
        response = self._sign_charter(self.user3)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.user3.refresh_from_db()
        self.assertIsNotNone(self.user3.charter_signed_at)
        self.assertEqual(self.user3.updated_by_id, self.user3.username)
        self.assertIsNotNone(response.json()["charter_signed_at"])

    def test_signing_twice_keeps_the_first_date(self):
        self._sign_charter(self.user1)
        self.user1.refresh_from_db()
        first_signature = self.user1.charter_signed_at

        response = self._sign_charter(self.user1)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.user1.refresh_from_db()
        self.assertEqual(self.user1.charter_signed_at, first_signature)

    def test_signature_is_self_scoped(self):
        self._sign_charter(self.user1)
        self.user2.refresh_from_db()
        self.assertIsNone(self.user2.charter_signed_at)

    def test_charter_is_unsigned_by_default(self):
        self.assertIsNone(self.user1.charter_signed_at)

    def test_requires_authentication(self):
        client = APIClient()
        response = client.post(CHARTER_URL, format="json")
        self.assertIn(response.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))


class OnboardingStatusTests(UserTests):
    def _get_onboarding(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client.get(ONBOARDING_URL)

    def test_returns_the_current_progress(self):
        self.user1.onboarding_step = User.ONBOARDING_TOTAL_STEPS
        self.user1.onboarding_completed_at = timezone.now()
        self.user1.save()
        response = self._get_onboarding(self.user1)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        payload = response.json()
        self.assertEqual(payload["onboarding_step"], User.ONBOARDING_TOTAL_STEPS)
        self.assertIsNotNone(payload["onboarding_completed_at"])
        self.assertIn("charter_signed_at", payload)

    def test_reflects_a_fresh_user(self):
        response = self._get_onboarding(self.user3)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        payload = response.json()
        self.assertEqual(payload["onboarding_step"], 0)
        self.assertIsNone(payload["onboarding_completed_at"])
        self.assertIsNone(payload["charter_signed_at"])

    def test_is_self_scoped(self):
        User.objects.filter(pk=self.user2.pk).update(onboarding_step=2)
        payload = self._get_onboarding(self.user1).json()
        self.assertEqual(payload["onboarding_step"], 0)

    def test_pre_onboarding_user_when_step_is_minus_one(self):
        User.objects.filter(pk=self.user1.pk).update(onboarding_step=-1)
        self.user1.refresh_from_db()
        payload = self._get_onboarding(self.user1).json()
        self.assertTrue(payload["is_pre_onboarding_user"])

    def test_not_pre_onboarding_user_when_step_is_zero(self):
        payload = self._get_onboarding(self.user1).json()
        self.assertFalse(payload["is_pre_onboarding_user"])

    def test_requires_authentication(self):
        client = APIClient()
        response = client.get(ONBOARDING_URL)
        self.assertIn(response.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))


class UserListingRightsTests(UserTests):
    """#3965: without a right to list the users, /users/ only finds users with an access by an exact APH, name or email"""

    def setUp(self):
        super().setUp()
        self.reader = self._user_with_role("4444444", "Reader", "READER", self.pseudo_anonymised_data_role)
        flags_role = Role.objects.create(
            **{**dict([(f, False) for f in self.all_rights]), "right_manage_feature_flags": True}, name="Feature flags role"
        )
        self.flags_manager = self._user_with_role("5555555", "Flags", "MANAGER", flags_role)
        self.composed = self._user_with_role("6666666", "Jean-Pierre", "LEFÈVRE-DUPONT", self.pseudo_anonymised_data_role)
        self.no_access = User.objects.create(username="7777777", firstname="Sans", lastname="ACCES", email="sans.acces@aphp.fr")
        Profile.objects.create(source=MANUAL_SOURCE, user=self.no_access, is_active=True)

    def _user_with_role(self, username: str, firstname: str, lastname: str, role: Role) -> User:
        user = User.objects.create(username=username, firstname=firstname, lastname=lastname, email=f"{username}@aphp.fr")
        profile = Profile.objects.create(source=MANUAL_SOURCE, user=user, is_active=True)
        Access.objects.create(
            perimeter_id=self.aphp.id,
            role=role,
            profile=profile,
            start_datetime=timezone.now(),
            end_datetime=timezone.now() + timedelta(days=365),
        )
        return user

    def _get(self, user: User, url: str):
        client = APIClient()
        client.force_authenticate(user)
        return client.get(url)

    def _found(self, user: User, query: str) -> list:
        response = self._get(user, f"{USERS_URL}/?{query}")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        return response.json()["results"]

    def _found_usernames(self, user: User, query: str) -> list:
        return [u["username"] for u in self._found(user, query)]

    def test_no_right_lists_nobody_without_search(self):
        self.assertEqual(self._found_usernames(self.reader, "manual_only=true"), [])

    def test_no_right_partial_search_finds_nobody(self):
        self.assertEqual(self._found_usernames(self.reader, "search=USER0"), [])
        self.assertEqual(self._found_usernames(self.reader, "search=111"), [])

    def test_no_right_field_filters_are_ignored(self):
        # UserFilter's icontains filters would list the users again
        self.assertEqual(self._found_usernames(self.reader, "lastname=USER"), [])
        self.assertEqual(self._found_usernames(self.reader, "search=nobody&email=aphp"), [])

    def test_no_right_exact_aph_email_lastname(self):
        self.assertEqual(self._found_usernames(self.reader, "search=1111111"), [self.user1.username])
        self.assertEqual(self._found_usernames(self.reader, "search=USER01@APHP.FR"), [self.user1.username])
        self.assertEqual(self._found_usernames(self.reader, "search=user01"), [self.user1.username])

    def test_no_right_first_and_last_names_in_either_order(self):
        self.assertEqual(self._found_usernames(self.reader, "search=User 01 USER01"), [self.user1.username])
        self.assertEqual(self._found_usernames(self.reader, "search=USER01 user 01"), [self.user1.username])
        # the first name alone is not enough
        self.assertEqual(self._found_usernames(self.reader, "search=jean-pierre"), [])

    def test_no_right_names_ignore_accents_case_spaces_and_hyphens(self):
        for term in ("lefevre dupont", "LEFÈVRE-DUPONT", "Lefevre-Dupont", "jean pierre lefevre dupont", "lefèvre dupont  jean-pierre"):
            with self.subTest(term=term):
                self.assertEqual(self._found_usernames(self.reader, f"search={term}"), [self.composed.username])
        self.assertEqual(self._found_usernames(self.reader, "search=lefevre"), [])

    def test_no_right_names_ignore_special_characters(self):
        artagnan = self._user_with_role("1234567", "Charles", "D'ARTAGNAN", self.pseudo_anonymised_data_role)
        leroy = self._user_with_role("2345678", "Anne", "LE ROY", self.pseudo_anonymised_data_role)
        for term, user in (
            ("dartagnan", artagnan),
            ("d artagnan", artagnan),
            ("D'Artagnan", artagnan),
            ("charles d'artagnan", artagnan),
            ("leroy", leroy),
            ("le-roy anne", leroy),
            ("jeanpierre lefevredupont", self.composed),
        ):
            with self.subTest(term=term):
                self.assertEqual(self._found_usernames(self.reader, f"search={quote(term)}"), [user.username])
        # only special characters: no search
        self.assertEqual(self._found_usernames(self.reader, f"search={quote("' - .")}"), [])

    def test_no_right_only_users_with_an_active_access(self):
        self.assertEqual(self._found_usernames(self.reader, "search=acces"), [])
        self.assertEqual(self._found_usernames(self.reader, "search=user03"), [])

    def test_no_right_results_have_no_email(self):
        results = self._found(self.reader, "search=user01")
        self.assertEqual(set(results[0]), {"username", "firstname", "lastname", "display_name"})

    def test_listing_right_keeps_partial_search_and_all_fields(self):
        results = self._found(self.flags_manager, "search=USER0")
        self.assertEqual({u["username"] for u in results}, {self.user1.username, self.user2.username, self.user3.username})
        self.assertIn("email", results[0])

    def test_no_access_at_all_is_exact_match_only(self):
        self.assertEqual(self._found_usernames(self.no_access, "search=USER0"), [])
        self.assertEqual(self._found_usernames(self.no_access, "search=user01"), [self.user1.username])

    def test_retrieve_other_user_requires_listing_right(self):
        # not found rather than forbidden, the same as an APH that does not exist
        self.assertEqual(self._get(self.reader, f"{USERS_URL}/{self.user1.username}/").status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self._get(self.reader, f"{USERS_URL}/0000001/").status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self._get(self.flags_manager, f"{USERS_URL}/{self.user1.username}/").status_code, status.HTTP_200_OK)

    def test_retrieve_self_without_right(self):
        response = self._get(self.reader, f"{USERS_URL}/{self.reader.username}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.json()["username"], self.reader.username)

    def test_check_requires_manage_users(self):
        self.assertEqual(self._get(self.flags_manager, f"{USERS_URL}/{self.user1.username}/check/").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self._get(self.admin_user, f"{USERS_URL}/{self.user1.username}/check/").status_code, status.HTTP_200_OK)

    def test_porthab_manage_users_right_lists_users(self):
        # Port'Hab grants the right to manage the users without any access in the database
        porthab_manager = User.objects.create(username="8888888", firstname="Porthab", lastname="MANAGER", email="porthab@aphp.fr")
        apply_grants(porthab_manager, PorthabGrants(rights=frozenset({"right_manage_users"}), data_scopes=frozenset()))
        found = self._found_usernames(porthab_manager, "search=USER0")
        self.assertEqual(set(found), {self.user1.username, self.user2.username, self.user3.username})
        self.assertEqual(self._get(porthab_manager, f"{USERS_URL}/{self.user1.username}/").status_code, status.HTTP_200_OK)

    def test_porthab_full_admin_can_check(self):
        porthab_admin = User.objects.create(username="9999999", firstname="Porthab", lastname="ADMIN", email="porthab.admin@aphp.fr")
        apply_grants(porthab_admin, PorthabGrants(rights=frozenset({"right_full_admin"}), data_scopes=frozenset()))
        self.assertEqual(self._get(porthab_admin, f"{USERS_URL}/{self.user1.username}/check/").status_code, status.HTTP_200_OK)

    def _list_cache_key(self, user: User) -> str:
        request = Request(self.factory.get(f"{USERS_URL}/", {"search": "USER0"}))
        request.user = user
        view = UserViewSet()
        view.action, view.request = "list", request
        return construct_cache_key(view_instance=view, view_method=UserViewSet.list, request=request)

    def test_list_cache_key_follows_the_listing_right(self):
        # editing a role clears no cache of the users: the key itself must change with the right
        full_key = self._list_cache_key(self.flags_manager)
        self.assertTrue(full_key.endswith(".full.search=USER0"), full_key)
        Role.objects.filter(name="Feature flags role").update(right_manage_feature_flags=False)
        exact_key = self._list_cache_key(self.flags_manager)
        self.assertNotEqual(full_key, exact_key)
        self.assertIn(".UserViewSet.list.", exact_key)  # still cleared by invalidate_cache("User")
