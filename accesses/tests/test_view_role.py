from datetime import timedelta

from django.db import IntegrityError
from django.test import SimpleTestCase
from django.utils import timezone
from rest_framework import status

from accesses.models import Role, Access
from accesses.tests.base import AccessesAppTestsBase, ALL_FALSY_RIGHTS
from accesses.views import RoleViewSet
from admin_cohort.tests.tests_tools import new_user_and_profile, CreateCase, CaseRetrieveFilter, PatchCase, ListCase


class RoleRetrieveFilter(CaseRetrieveFilter):
    def __init__(self, name: str, exclude: dict = None):
        self.name = name
        super().__init__(exclude=exclude)


class RoleManagingLevelsTests(SimpleTestCase):
    def test_every_right_sets_who_can_manage_a_role_having_it(self):
        # A role whose rights are in none of the lists can be assigned by any accesses manager, on any perimeter
        rights = [field.name for field in Role._meta.fields if field.name.startswith("right_")]
        for right in rights:
            role = Role(**{right: True})
            with self.subTest(right=right):
                self.assertTrue(
                    role.requires_full_admin_right_to_be_managed()
                    or role.requires_admin_accesses_managing_right_to_be_managed()
                    or role.requires_data_accesses_managing_right_to_be_managed(),
                    f"{right} is in none of the requires_*_to_be_managed lists: choose who can manage a role having it",
                )


class RoleViewTests(AccessesAppTestsBase):
    objects_url = "/roles/"
    retrieve_view = RoleViewSet.as_view({"get": "retrieve"})
    list_view = RoleViewSet.as_view({"get": "list"})
    create_view = RoleViewSet.as_view({"post": "create"})
    delete_view = RoleViewSet.as_view({"delete": "destroy"})
    update_view = RoleViewSet.as_view({"patch": "partial_update"})
    assignable_view = RoleViewSet.as_view(actions={"get": "get_assignable_roles"})
    model = Role
    model_objects = Role.objects
    model_fields = Role._meta.fields

    def setUp(self):
        super().setUp()
        self.user_full_admin_on_aphp, profile_full_admin_on_aphp = new_user_and_profile()
        Access.objects.create(
            profile=profile_full_admin_on_aphp,
            role=self.role_full_admin,
            perimeter=self.aphp,
            start_datetime=timezone.now(),
            end_datetime=timezone.now() + timedelta(days=365),
        )

        self.user_non_full_admin, profile = new_user_and_profile()
        Access.objects.create(
            profile=profile,
            role=self.role_admin_accesses_manager,
            perimeter=self.aphp,
            start_datetime=timezone.now(),
            end_datetime=timezone.now() + timedelta(days=365),
        )

    def test_role_unique_name(self):
        data = {
            **ALL_FALSY_RIGHTS,
            "name": "CSV EXPORTER NOMI",
            "right_export_csv_xlsx_nominative": True,
        }
        r = Role.objects.create(**data)
        self.assertIsNotNone(r)
        with self.assertRaises(IntegrityError):
            Role.objects.create(**data)

    def test_duplicated_name_as_a_deleted_role(self):
        data = {
            **ALL_FALSY_RIGHTS,
            "name": "CSV EXPORTER NOMI",
            "right_export_csv_xlsx_nominative": True,
        }
        r = Role.objects.create(**data)
        self.assertIsNotNone(r)
        r.delete()
        self.assertIsNotNone(r.delete_datetime)
        try:
            Role.objects.create(**data)
        except IntegrityError:
            self.fail("Must be able to create a role having the same name as a previously deleted role")

    def test_duplicated_combination_of_rights_as_a_deleted_role(self):
        data = {
            **ALL_FALSY_RIGHTS,
            "name": "JUPYTER EXPORTER",
            "right_export_jupyter_nominative": True,
            "right_export_jupyter_pseudonymized": True,
        }
        r = Role.objects.create(**data)
        self.assertIsNotNone(r)
        r.delete()
        self.assertIsNotNone(r.delete_datetime)
        try:
            Role.objects.create(**{**data, "name": "DIFFERENT NAME, SAME RIGHTS!"})
        except IntegrityError:
            self.fail("Must be able to create a role with same rights combination as a deleted role")

    def test_successfully_creating_role(self):
        role_name = "DATA READER NOMI + LOGS READER"
        data = {
            **ALL_FALSY_RIGHTS,
            "name": role_name,
            "right_read_patient_nominative": True,
        }
        case = CreateCase(
            data=data,
            retrieve_filter=RoleRetrieveFilter(name=role_name),
            user=self.user_full_admin_on_aphp,
            status=status.HTTP_201_CREATED,
            success=True,
        )
        self.check_create_case(case)

    def test_error_creating_role_as_non_full_admin(self):
        role_name = "DATA READER NOMI + SEARCH BY IPP"
        data = {**ALL_FALSY_RIGHTS, "name": role_name, "right_read_patient_nominative": True, "right_search_patients_by_ipp": True}
        case = CreateCase(
            data=data,
            retrieve_filter=RoleRetrieveFilter(name=role_name),
            user=self.user_non_full_admin,
            status=status.HTTP_403_FORBIDDEN,
            success=False,
        )
        self.check_create_case(case)

    def test_error_creating_role_with_inconsistent_rights(self):
        cases_data = [
            {
                **ALL_FALSY_RIGHTS,
                "name": "DATA READER PSEUDO & EXPORT NOMI",
                "right_read_patient_pseudonymized": True,
                "right_export_csv_xlsx_nominative": True,
            },
            {
                **ALL_FALSY_RIGHTS,
                "name": "FULL ADMIN WITH SOME FALSY RIGHTS",
                "right_full_admin": True,
                "right_manage_users": True,
            },
            {
                **ALL_FALSY_RIGHTS,
                "name": "ADMINISTRATION ACCESSES MANAGER WITHOUT USERS MANAGEMENT",
                "right_manage_admin_accesses_same_level": True,
                "right_manage_admin_accesses_inferior_levels": True,
            },
        ]
        for d in cases_data:
            self.check_create_case(
                CreateCase(
                    data=d,
                    retrieve_filter=RoleRetrieveFilter(name=d["name"]),
                    user=self.user_full_admin_on_aphp,
                    status=status.HTTP_400_BAD_REQUEST,
                    success=False,
                )
            )

    def test_successfully_patch_role(self):
        initial_data = {
            **ALL_FALSY_RIGHTS,
            "name": "USERS & LOGS READER",
        }
        patch_data = {"name": "USERS MANAGER & LOGS READER", "right_manage_users": True}
        case = PatchCase(
            initial_data=initial_data, data_to_update=patch_data, user=self.user_full_admin_on_aphp, status=status.HTTP_200_OK, success=True
        )
        self.check_patch_case(case)

    def test_error_patching_role_as_non_full_admin(self):
        case = PatchCase(initial_data={}, data_to_update={}, user=self.user_non_full_admin, status=status.HTTP_403_FORBIDDEN, success=False)
        self.check_patch_case(case)

    def test_patch_role_with_inconsistent_rights(self):
        initial_data = {
            **ALL_FALSY_RIGHTS,
            "name": "DATA READER PSEUDO",
            "right_read_patient_pseudonymized": True,
        }
        patch_data = {"name": "DATA READER PSEUDO & EXPORT NOMI", "right_export_csv_xlsx_nominative": True}
        case = PatchCase(
            initial_data=initial_data, data_to_update=patch_data, user=self.user_full_admin_on_aphp, status=status.HTTP_400_BAD_REQUEST, success=False
        )
        self.check_patch_case(case)

    def test_error_creating_role_with_the_right_to_impersonate_without_full_admin(self):
        data = {**ALL_FALSY_RIGHTS, "name": "IMPERSONATOR", "right_impersonate": True}
        case = CreateCase(
            data=data,
            retrieve_filter=RoleRetrieveFilter(name=data["name"]),
            user=self.user_full_admin_on_aphp,
            status=status.HTTP_400_BAD_REQUEST,
            success=False,
        )
        self.check_create_case(case)

    def test_error_patching_role_to_give_the_right_to_impersonate_without_full_admin(self):
        initial_data = {**ALL_FALSY_RIGHTS, "name": "USERS MANAGER", "right_manage_users": True}
        case = PatchCase(
            initial_data=initial_data,
            data_to_update={"right_impersonate": True},
            user=self.user_full_admin_on_aphp,
            status=status.HTTP_400_BAD_REQUEST,
            success=False,
        )
        self.check_patch_case(case)

    def test_the_right_to_impersonate_can_be_unticked_on_the_full_admin_role(self):
        initial_data = {**{right: True for right in ALL_FALSY_RIGHTS}, "name": "OTHER FULL ADMIN"}
        case = PatchCase(
            initial_data=initial_data,
            data_to_update={"right_impersonate": False},
            user=self.user_full_admin_on_aphp,
            status=status.HTTP_200_OK,
            success=True,
        )
        self.check_patch_case(case)

    def test_get_assignable_roles_missing_perimeter_id(self):
        case = ListCase(to_find=["Does not matter"], user=self.user_full_admin_on_aphp, status=status.HTTP_400_BAD_REQUEST, success=False)
        self.check_list_case(case, other_view=RoleViewTests.assignable_view)

    def test_get_assignable_roles_on_perimeter_APHP_as_full_admin_on_APHP(self):
        """
        expected behavior: return all roles
                                                            APHP
                                 ____________________________|____________________________
                                |                           |                            |
                               P0                          P1                           P2
                     __________|__________          _______|_______           __________|__________
                    |         |          |         |              |          |          |         |
                   P3        P4       P5          P6             P7         P8         P9        P10
                       ______|_______                                                       ______|_______
                      |             |                                                      |             |
                     P1           P12                                                     P13           P14
        """
        case = ListCase(
            params={"perimeter_id": self.aphp.id},
            to_find=Role.objects.all(),
            user=self.user_full_admin_on_aphp,
            status=status.HTTP_200_OK,
            success=True,
        )
        self.check_list_case(case, other_view=RoleViewTests.assignable_view)

    def test_get_assignable_roles_on_any_child_perimeter_of_APHP_as_full_admin_on_APHP(self):
        # according to the hierarchy above, target perimeters for ex: P5, P7 and P13
        # expected behavior: return all roles
        all_roles = Role.objects.all()
        cases = [
            ListCase(
                title="get assignable roles on perimeter P5",
                params={"perimeter_id": self.p5.id},
                to_find=all_roles,
                user=self.user_full_admin_on_aphp,
                status=status.HTTP_200_OK,
                success=True,
            ),
            ListCase(
                title="get assignable roles on perimeter P7",
                params={"perimeter_id": self.p7.id},
                to_find=all_roles,
                user=self.user_full_admin_on_aphp,
                status=status.HTTP_200_OK,
                success=True,
            ),
            ListCase(
                title="get assignable roles on perimeter P13",
                params={"perimeter_id": self.p13.id},
                to_find=all_roles,
                user=self.user_full_admin_on_aphp,
                status=status.HTTP_200_OK,
                success=True,
            ),
        ]
        for case in cases:
            self.check_list_case(case, other_view=RoleViewTests.assignable_view)

    def test_get_assignable_roles_on_perimeter_P0_as_admin_accesses_manager_on_APHP(self):
        # expected behavior: return `role_data_accesses_manager`, `role_data_accesses_manager_same_level/inf_levels`
        user_admin_accesses_manager_on_aphp, profile = new_user_and_profile()
        Access.objects.create(
            profile=profile,
            role=self.role_admin_accesses_manager,
            perimeter=self.aphp,
            start_datetime=timezone.now(),
            end_datetime=timezone.now() + timedelta(days=365),
        )
        case = ListCase(
            params={"perimeter_id": self.p0.id},
            to_find=[
                self.role_data_accesses_manager,
                self.role_data_accesses_manager_same_level,
                self.role_data_accesses_manager_inf_levels,
                self.role_data_reader_nomi,
                self.role_data_reader_pseudo,
                self.role_data_reader_nomi_pseudo,
                self.role_jupyter_exporter_pseudo,
                self.role_data_reader_nomi_csv_xlsx_exporter_nomi,
            ],
            user=user_admin_accesses_manager_on_aphp,
            status=status.HTTP_200_OK,
            success=True,
        )
        self.check_list_case(case, other_view=RoleViewTests.assignable_view)

    def test_get_assignable_roles_on_perimeter_P0_as_admin_accesses_manager_same_level_on_APHP(self):
        # expected behavior: return `role_data_accesses_manager` and `role_data_accesses_manager_inf_levels`
        user_admin_accesses_manager_same_level_on_aphp, profile = new_user_and_profile()
        Access.objects.create(
            profile=profile,
            role=self.role_admin_accesses_manager_same_level,
            perimeter=self.aphp,
            start_datetime=timezone.now(),
            end_datetime=timezone.now() + timedelta(days=365),
        )
        case = ListCase(
            params={"perimeter_id": self.p0.id},
            to_find=[],
            user=user_admin_accesses_manager_same_level_on_aphp,
            status=status.HTTP_200_OK,
            success=True,
        )
        self.check_list_case(case, other_view=RoleViewTests.assignable_view)

    def test_get_assignable_roles_on_perimeter_P0_as_admin_accesses_manager_inf_levels_on_APHP(self):
        # expected behavior: return `role_data_accesses_manager` and `role_data_accesses_manager_inf_levels`
        user_admin_accesses_manager_inf_levels_on_aphp, profile = new_user_and_profile()
        Access.objects.create(
            profile=profile,
            role=self.role_admin_accesses_manager_inferior_levels,
            perimeter=self.aphp,
            start_datetime=timezone.now(),
            end_datetime=timezone.now() + timedelta(days=365),
        )
        case = ListCase(
            params={"perimeter_id": self.p0.id},
            to_find=[
                self.role_data_accesses_manager,
                self.role_data_accesses_manager_same_level,
                self.role_data_accesses_manager_inf_levels,
                self.role_data_reader_nomi,
                self.role_data_reader_pseudo,
                self.role_data_reader_nomi_pseudo,
                self.role_jupyter_exporter_pseudo,
                self.role_data_reader_nomi_csv_xlsx_exporter_nomi,
            ],
            user=user_admin_accesses_manager_inf_levels_on_aphp,
            status=status.HTTP_200_OK,
            success=True,
        )
        self.check_list_case(case, other_view=RoleViewTests.assignable_view)

    def test_get_assignable_roles_on_perimeter_P0_as_admin_accesses_manager_on_P0(self):
        # expected behavior: return `role_data_accesses_manager` only
        user_admin_accesses_manager_on_p0, profile = new_user_and_profile()
        Access.objects.create(
            profile=profile,
            role=self.role_admin_accesses_manager,
            perimeter=self.p0,
            start_datetime=timezone.now(),
            end_datetime=timezone.now() + timedelta(days=365),
        )
        case = ListCase(
            params={"perimeter_id": self.p0.id},
            to_find=[
                self.role_data_accesses_manager,
                self.role_data_accesses_manager_same_level,
                self.role_data_accesses_manager_inf_levels,
                self.role_data_reader_nomi,
                self.role_data_reader_pseudo,
                self.role_data_reader_nomi_pseudo,
                self.role_jupyter_exporter_pseudo,
                self.role_data_reader_nomi_csv_xlsx_exporter_nomi,
            ],
            user=user_admin_accesses_manager_on_p0,
            status=status.HTTP_200_OK,
            success=True,
        )
        self.check_list_case(case, other_view=RoleViewTests.assignable_view)

    def test_get_assignable_roles_on_perimeter_P0_as_admin_accesses_manager_on_P4(self):
        # expected behavior: return no roles, HTTP 200 OK
        user_admin_accesses_manager_on_p4, profile = new_user_and_profile()
        Access.objects.create(
            profile=profile,
            role=self.role_admin_accesses_manager,
            perimeter=self.p4,
            start_datetime=timezone.now(),
            end_datetime=timezone.now() + timedelta(days=365),
        )
        case = ListCase(
            params={"perimeter_id": self.p0.id}, to_find=[], user=user_admin_accesses_manager_on_p4, status=status.HTTP_200_OK, success=False
        )
        self.check_list_case(case, other_view=RoleViewTests.assignable_view)
