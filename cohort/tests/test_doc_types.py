import json

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from admin_cohort.tests.tests_tools import new_random_user, TestCaseWithDBs
from cohort.models import FhirFilter
from cohort.services.cohort_result import CohortResultService
from cohort.services.doc_types import DOC_TYPE_GROUPS, add_parent_doc_types, get_doc_type_to_chapter, get_doc_types
from cohort.views import DocTypesView


class TestDocTypesReferential(SimpleTestCase):
    def test_served_format_is_unchanged_for_the_front(self):
        # format historique de docTypes.json, lu tel quel par le front
        doc_types = get_doc_types()
        self.assertEqual(set(doc_types), {"chapters", "docTypes"})
        self.assertTrue(all(set(chapter) == {"code", "display"} for chapter in doc_types["chapters"]))
        self.assertTrue(all(set(doc_type) == {"type", "code", "label"} for doc_type in doc_types["docTypes"]))
        self.assertIn({"type": "Comptes Rendus Consultation", "code": "CR-TELECONS", "label": "CR Téléconsultation"}, doc_types["docTypes"])

    def test_chapters_and_doc_types_keep_display_order(self):
        doc_types = get_doc_types()
        self.assertEqual([chapter["code"] for chapter in doc_types["chapters"]], ["CR-AUTRE", "CR-CONS", "CR-EXAM", "CRH", "LT", "ORDO"])
        groups = list(dict.fromkeys(doc_type["type"] for doc_type in doc_types["docTypes"]))
        self.assertEqual(groups, [group.display for group in DOC_TYPE_GROUPS])

    def test_doc_types_without_chapter_are_only_divers(self):
        self.assertEqual([group.display for group in DOC_TYPE_GROUPS if not group.code], ["Divers"])

    def test_codes_are_unique(self):
        doc_types = get_doc_types()
        codes = [item["code"] for item in doc_types["chapters"] + doc_types["docTypes"]]
        self.assertEqual(len(codes), len(set(codes)))

    def test_doc_type_to_chapter(self):
        mapping = get_doc_type_to_chapter()
        self.assertEqual(mapping["CR-TELECONS"], "CR-CONS")
        self.assertEqual(mapping["ORDO-MED"], "ORDO")
        self.assertNotIn("MULTI", mapping)


class TestAddParentDocTypes(SimpleTestCase):
    def test_adds_parent_chapter_to_children_codes(self):
        # cas du bug 3943 : filtre sauvegardé avec seulement les enfants de "Comptes Rendus Consultation"
        f_filter = "type=CR-CONS-ANESTH%2CCR-CONS-OPH%2CCR-TELECONS"
        self.assertEqual(add_parent_doc_types(f_filter), "type=CR-CONS-ANESTH%2CCR-CONS-OPH%2CCR-TELECONS%2CCR-CONS")

    def test_adds_each_parent_once_for_several_chapters(self):
        f_filter = "type=CR-CONS-OPH%2CORDO-MED%2CCR-TELECONS"
        self.assertEqual(add_parent_doc_types(f_filter), "type=CR-CONS-OPH%2CORDO-MED%2CCR-TELECONS%2CCR-CONS%2CORDO")

    def test_handles_unencoded_commas(self):
        self.assertEqual(add_parent_doc_types("type=CR-CONS-OPH,CR-TELECONS"), "type=CR-CONS-OPH%2CCR-TELECONS%2CCR-CONS")

    def test_does_not_duplicate_parent_already_present(self):
        f_filter = "type=CR-CONS-OPH%2CCR-CONS"
        self.assertEqual(add_parent_doc_types(f_filter), f_filter)

    def test_keeps_codes_without_parent_unchanged(self):
        for f_filter in ("type=CR-CONS", "type=MULTI%2CPending%20classification", "type=UNKNOWN-CODE"):
            with self.subTest(f_filter=f_filter):
                self.assertEqual(add_parent_doc_types(f_filter), f_filter)

    def test_keeps_other_params_and_type_not_unchanged(self):
        type_not = "type:not=https%3A%2F%2Fterminology.eds.aphp.fr%2Ffhir%2FCodeSystem%2Faphp-document-class%7Cdoc-impor"
        f_filter = f"{type_not}&docstatus=final&type=CR-TELECONS&encounter.status=finished"
        self.assertEqual(
            add_parent_doc_types(f_filter),
            f"{type_not}&docstatus=final&type=CR-TELECONS%2CCR-CONS&encounter.status=finished",
        )

    def test_filter_without_type_is_unchanged(self):
        for f_filter in ("", "docstatus=final", "type=", "type"):
            with self.subTest(f_filter=f_filter):
                self.assertEqual(add_parent_doc_types(f_filter), f_filter)


class TestBuildQueryDocTypes(TestCaseWithDBs):
    def setUp(self):
        super().setUp()
        self.user = new_random_user()

    def get_filter_fhir(self, fhir_resource: str, f_filter: str) -> str:
        fhir_filter = FhirFilter.objects.create(owner=self.user, fhir_resource=fhir_resource, name="filter", filter=f_filter)
        query = json.loads(CohortResultService.build_query(cohort_source_id="1", fhir_filter_id=fhir_filter.pk))
        return query["request"]["filterFhir"]

    def test_document_reference_filter_gets_parent_chapter(self):
        self.assertEqual(self.get_filter_fhir("DocumentReference", "type=CR-TELECONS"), "type=CR-TELECONS%2CCR-CONS")

    def test_saved_filter_is_not_modified(self):
        fhir_filter = FhirFilter.objects.create(owner=self.user, fhir_resource="DocumentReference", name="filter", filter="type=CR-TELECONS")
        CohortResultService.build_query(cohort_source_id="1", fhir_filter_id=fhir_filter.pk)
        fhir_filter.refresh_from_db()
        self.assertEqual(fhir_filter.filter, "type=CR-TELECONS")

    def test_other_resources_are_unchanged(self):
        self.assertEqual(self.get_filter_fhir("Condition", "type=CR-TELECONS"), "type=CR-TELECONS")


class TestDocTypesView(TestCaseWithDBs):
    view = DocTypesView.as_view()

    def setUp(self):
        super().setUp()
        self.factory = APIRequestFactory()
        self.user = new_random_user()

    def test_url_reverse(self):
        self.assertEqual(reverse("cohort:doc-types"), "/cohort/doc-types/")

    def test_returns_referential_to_authenticated_user(self):
        request = self.factory.get(reverse("cohort:doc-types"))
        force_authenticate(request, self.user)
        response = self.__class__.view(request)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data, get_doc_types())
        self.assertIn({"code": "CR-CONS", "display": "Comptes Rendus Consultation"}, response.data["chapters"])

    def test_rejects_anonymous_user(self):
        response = self.__class__.view(self.factory.get(reverse("cohort:doc-types")))
        self.assertIn(response.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))
