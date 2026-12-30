from importlib import import_module

from django.apps import apps
from django.test import TestCase

from accesses.models import Right, Role
from accesses.tests.base import ALL_FALSY_RIGHTS, full_admin_role_definition

migration = import_module("accesses.migrations.0027_role_right_impersonate")


class RightImpersonateMigrationTests(TestCase):
    def test_the_right_is_created_and_ticked_on_the_full_admin_role_only(self):
        Right.objects.filter(name="right_impersonate").delete()
        full_admin = Role.objects.create(**{**full_admin_role_definition, "right_impersonate": False})
        other = Role.objects.create(**{**ALL_FALSY_RIGHTS, "name": "USERS MANAGER", "right_manage_users": True})

        migration.load_right_impersonate(apps, None)

        right = Right.objects.get(name="right_impersonate")
        self.assertEqual((right.label, right.category, right.is_global), ("Consulter le compte d'un utilisateur", "Administration", True))
        full_admin.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual((full_admin.right_impersonate, other.right_impersonate), (True, False))
