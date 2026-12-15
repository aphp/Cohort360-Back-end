from accesses.models import Role
from accesses.services.roles import ROLES_HELP_TEXT
from admin_cohort.tests.tests_tools import TestCaseWithDBs

# rights depending on the perimeter level, described by their own help texts (get_help_text_for_right_manage_*_accesses)
HIERARCHY_SUFFIXES = ("same_level", "inferior_levels", "above_levels")


class RolesHelpTextTests(TestCaseWithDBs):
    def test_every_right_of_a_role_has_a_help_text(self):
        # based on the Role columns rather than the Right table: a right added to Role without its Right row is caught too
        rights = [field.name for field in Role._meta.fields if field.name.startswith("right_") and not field.name.endswith(HIERARCHY_SUFFIXES)]
        self.assertTrue(rights)
        self.assertEqual([right for right in rights if right not in ROLES_HELP_TEXT], [])
