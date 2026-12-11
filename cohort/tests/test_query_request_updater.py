import dataclasses
import gc
import json
import logging
import tempfile
import weakref
from pathlib import Path
from unittest.mock import patch

from django.core import mail
from django.core.management import CommandError, call_command
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils.log import AdminEmailHandler

from admin_cohort.tests.tests_tools import BaseTests, new_random_user
from cohort.models import cohort_basemodel
from cohort.models import FhirFilter, Folder, Request as RequestModel, RequestQuerySnapshot
from cohort.scripts import query_request_updater as query_request_updater_module
from cohort.scripts.patch_requests_v145 import return_filter_if_not_exist
from cohort.scripts.patch_requests_v162 import CCAM_OLD_CODESYSTEM, map_ccam_code_token, map_ccam_codes, updater_v162
from cohort.scripts.patch_requests_v163 import replace_ccam_root_with_match_all, updater
from cohort.scripts.patch_requests_v164 import map_ccam_codes as map_ccam_codes_v164, updater_v164
from cohort.scripts.patch_requests_v170 import updater_v170
from cohort.scripts.query_request_updater import QueryRequestUpdater

CCAM = "https://aphp.fr/ig/fhir/core/CodeSystem/CCAMDescriptiveVerAPHP"


class TestQueryRequestUpdater(BaseTests):
    def test_skip_filter_accepts_names_and_predicates(self):
        updater = QueryRequestUpdater(
            version_name="2",
            previous_version_name="1",
            filter_mapping={},
            filter_names_to_skip={"SomeResource": ["SomeFilterA", lambda name, value: value == "SkipMe"]},
            filter_values_mapping={},
            static_required_filters={},
            resource_name_mapping={},
        )

        updated_filter, changed = updater.process_filters(["SomeFilterA=x", "SomeFilterB=SkipMe", "SomeFilterC=Keep"], "SomeResource")

        self.assertEqual("SomeFilterC=Keep", updated_filter)
        self.assertTrue(changed)

    def test_filter_fragment_without_equals_sign_is_preserved(self):
        updater = QueryRequestUpdater(
            version_name="2",
            previous_version_name="1",
            filter_mapping={},
            filter_names_to_skip={},
            filter_values_mapping={},
            static_required_filters={},
            resource_name_mapping={},
        )
        original_filter = "code=https://example.org/CodeSystem/observation|123&urn:oid:1.2.3|456,urn:oid:1.2.4|789"
        resource = {"resourceType": "Observation", "fhirFilter": original_filter}

        changed = updater.process_resource(resource, "fhirFilter")

        self.assertEqual(original_filter, resource["fhirFilter"])
        self.assertFalse(changed)

    def test_filter_value_can_contain_equals_signs(self):
        updater = QueryRequestUpdater(
            version_name="2",
            previous_version_name="1",
            filter_mapping={},
            filter_names_to_skip={},
            filter_values_mapping={},
            static_required_filters={},
            resource_name_mapping={},
        )

        updated_filter, changed = updater.process_filters(["SomeFilter=SomeValue=WithEquals"], "SomeResource")

        self.assertEqual("SomeFilter=SomeValue=WithEquals", updated_filter)
        self.assertFalse(changed)

    def test_skipped_queries_are_counted_instead_of_logged_one_by_one(self):
        updater = QueryRequestUpdater(
            version_name="3",
            previous_version_name=["2"],
            filter_mapping={},
            filter_names_to_skip={},
            filter_values_mapping={},
            static_required_filters={},
            resource_name_mapping={},
        )
        queries = [Request(json.dumps({"version": version, "_type": "request"})) for version in ["1", "1", "3", "0"]]

        with self.assertLogs("cohort.scripts.query_request_updater", level="INFO") as logs:
            updater.do_update_old_query_snapshots(queries, lambda r: None, dry_run=True, debug=False)

        output = "\n".join(logs.output)
        self.assertIn("Skipped, already updated: 1", output)
        self.assertIn("Skipped, not from previous version (expected: ['2']): {'1': 2, '0': 1}", output)
        self.assertEqual(1, output.count("not from previous version"))

    def test_update_old_filters_does_not_build_request_query_snapshot(self):
        updater = QueryRequestUpdater(
            version_name="2",
            previous_version_name="1",
            filter_mapping={"SomeResource": {"SomeFilterA": "SomeFilterB"}},
            filter_names_to_skip={},
            filter_values_mapping={},
            static_required_filters={},
            resource_name_mapping={},
        )
        resource_filter = create_filter(new_random_user(), "SomeResource", "SomeFilterA=SomeValue", query_version="1")

        updater.update_old_filters(dry_run=False, debug=False)

        resource_filter.refresh_from_db()
        self.assertEqual("2", resource_filter.query_version)
        self.assertEqual("SomeFilterB=SomeValue", resource_filter.filter)

    def test_every_inner_join_child_is_processed(self):
        updater = QueryRequestUpdater(
            version_name="2",
            previous_version_name=["1"],
            filter_mapping={"SomeResource": {"SomeFilterA": "SomeFilterB"}},
            filter_names_to_skip={},
            filter_values_mapping={},
            static_required_filters={},
            resource_name_mapping={},
        )
        child = {"resourceType": "SomeResource", "fhirFilter": "SomeFilterA=x"}
        query = {"version": "1", "_type": "InnerJoin", "child": [dict(child), {"_type": "InnerJoin", "child": [dict(child), dict(child)]}]}

        self.assertEqual((True, True), updater.process_query(query))

        children = [query["child"][0], *query["child"][1]["child"]]
        self.assertEqual(["SomeFilterB=x"] * 3, [c["fhirFilter"] for c in children])

    def test_update_old_query_snapshots(self):
        new_version = "turbo2000"
        previous_version_name = "1"
        filter_mapping = {"SomeResourceA": {"SomeFilterA": "SomeFilterB"}}
        filter_names_to_skip = {"SomeResourceB": ["SomeFilterA"]}
        filter_values_mapping = {"SomeResourceC": {"SomeFilterA": {"SomeValueA": "SomeValueB"}}}
        static_required_filters = {
            "SomeResourceB": ["SomeRequiredFilter=SomeValue"],
            "SomeResourceD": [
                lambda filters: return_filter_if_not_exist(filters, "SomeFilterA", "ge0,le0"),
                lambda filters: return_filter_if_not_exist(filters, "SomeFilterB", "ge0,le0"),
            ],
        }
        resource_name_mapping = {"SomeResourceB": "SomeResourceC"}

        queries = [
            Request(
                json.dumps(
                    {
                        "version": "1",
                        "_type": "request",
                        "request": {
                            "criteria": [{"filterFhir": "SomeFilterA=some query && true&SomeFilterC=SomeValueC", "resourceType": "SomeResourceA"}]
                        },
                    }
                )
            ),
            Request(
                json.dumps(
                    {"version": "1", "_type": "InnerJoin", "child": [{"fhirFilter": "SomeFilterA=SomeValueA", "resourceType": "SomeResourceB"}]}
                )
            ),
            Request(json.dumps({"version": new_version})),
            Request(json.dumps({"version": "1", "_type": "resource", "fhirFilter": "SomeFilterA=SomeValueA", "resourceType": "SomeResourceC"})),
            Request(json.dumps({"version": "1", "_type": "resource", "fhirFilter": "SomeFilterA=ExistingValue", "resourceType": "SomeResourceD"})),
        ]

        updater = QueryRequestUpdater(
            version_name=new_version,
            previous_version_name=previous_version_name,
            filter_mapping=filter_mapping,
            filter_names_to_skip=filter_names_to_skip,
            filter_values_mapping=filter_values_mapping,
            static_required_filters=static_required_filters,
            resource_name_mapping=resource_name_mapping,
        )

        saved = []
        updater.do_update_old_query_snapshots(queries, lambda r: saved.append(r.serialized_query), dry_run=False, debug=False)
        self.assertEqual(len(saved), 4)

        expected = [
            json.dumps(
                {
                    "version": "turbo2000",
                    "_type": "request",
                    "request": {
                        "criteria": [{"filterFhir": "SomeFilterB=some query && true&SomeFilterC=SomeValueC", "resourceType": "SomeResourceA"}]
                    },
                }
            ),
            json.dumps(
                {
                    "version": "turbo2000",
                    "_type": "InnerJoin",
                    "child": [{"fhirFilter": "SomeRequiredFilter=SomeValue", "resourceType": "SomeResourceC"}],
                }
            ),
            json.dumps({"version": "turbo2000", "_type": "resource", "fhirFilter": "SomeFilterA=SomeValueB", "resourceType": "SomeResourceC"}),
            json.dumps(
                {
                    "version": "turbo2000",
                    "_type": "resource",
                    "fhirFilter": "SomeFilterA=ExistingValue&SomeFilterB=ge0,le0",
                    "resourceType": "SomeResourceD",
                }
            ),
        ]
        self.assertEqual(expected[0], saved[0])
        self.assertEqual(expected[1], saved[1])
        self.assertEqual(expected[2], saved[2])
        self.assertEqual(expected[3], saved[3])


@dataclasses.dataclass
class Request:
    serialized_query: str


@dataclasses.dataclass
class Filter:
    uuid: str
    query_version: str
    fhir_resource: str
    filter: str


class FakeQuerySet(list):
    def count(self):
        return len(self)

    def iterator(self, chunk_size=None):
        return iter(self)


def create_filter(owner, resource, fhir_filter, query_version="v1.6.4", name="filter"):
    return FhirFilter.objects.create(
        owner=owner, name=name, fhir_resource=resource, fhir_version="4.0", query_version=query_version, filter=fhir_filter
    )


class TestPatchRequestsV162(BaseTests):
    def test_old_code_system_is_replaced_without_changing_code(self):
        self.assertEqual(f"{CCAM}|JQGA004", map_ccam_code_token(f"{CCAM_OLD_CODESYSTEM}|JQGA004"))

    def test_bare_code_gets_new_code_system(self):
        self.assertEqual(f"{CCAM}|JQGA004", map_ccam_code_token("JQGA004"))

    def test_new_code_system_is_left_untouched(self):
        self.assertEqual(f"{CCAM}|JQGA004", map_ccam_code_token(f"{CCAM}|JQGA004"))

    def test_other_code_system_is_left_untouched(self):
        other_code = "https://example.org/CodeSystem/other|JQGA004"
        self.assertEqual(other_code, map_ccam_code_token(other_code))

    def test_multiple_codes_are_converted_independently(self):
        other_code = "https://example.org/CodeSystem/other|OTHER"
        codes = f"{CCAM_OLD_CODESYSTEM}|JQGA004,JQGA005,{CCAM}|JQGA006,{other_code}"
        expected = f"{CCAM}|JQGA004,{CCAM}|JQGA005,{CCAM}|JQGA006,{other_code}"
        self.assertEqual(expected, map_ccam_codes(codes))

    def test_end_to_end_procedure_criteria(self):
        query = {
            "version": "v1.6.1",
            "_type": "resource",
            "resourceType": "Procedure",
            "fhirFilter": f"code={CCAM_OLD_CODESYSTEM}|JQGA004",
        }
        saved = []
        updater_v162.do_update_old_query_snapshots(
            [Request(json.dumps(query))], lambda r: saved.append(r.serialized_query), dry_run=False, debug=False
        )
        self.assertEqual(1, len(saved))
        result = json.loads(saved[0])
        self.assertEqual("v1.6.2", result["version"])
        self.assertEqual(f"code={CCAM}|JQGA004", result["fhirFilter"])


class TestPatchRequestsV163(BaseTests):
    def test_bare_root_becomes_match_all(self):
        self.assertEqual("*", replace_ccam_root_with_match_all("000001"))

    def test_root_with_system_becomes_match_all(self):
        self.assertEqual("*", replace_ccam_root_with_match_all(f"{CCAM}|000001"))

    def test_leaf_code_left_untouched(self):
        self.assertEqual(f"{CCAM}|JQGA004", replace_ccam_root_with_match_all(f"{CCAM}|JQGA004"))

    def test_numeric_branch_node_left_untouched(self):
        self.assertEqual(f"{CCAM}|000124", replace_ccam_root_with_match_all(f"{CCAM}|000124"))

    def test_only_root_token_replaced_in_list(self):
        self.assertEqual(f"*,{CCAM}|JQGA004", replace_ccam_root_with_match_all(f"{CCAM}|000001,{CCAM}|JQGA004"))

    def test_end_to_end_procedure_criteria(self):
        query = {
            "version": "v1.6.2",
            "_type": "resource",
            "resourceType": "Procedure",
            "fhirFilter": f"code={CCAM}|000001",
        }
        saved = []
        updater.do_update_old_query_snapshots([Request(json.dumps(query))], lambda r: saved.append(r.serialized_query), dry_run=False, debug=False)
        self.assertEqual(1, len(saved))
        result = json.loads(saved[0])
        self.assertEqual("v1.6.3", result["version"])
        self.assertEqual("code=*", result["fhirFilter"])


class TestPatchRequestsV164(BaseTests):
    def test_bare_act_is_replaced_by_root_wildcard(self):
        self.assertEqual(f"{CCAM}|JQGA004*", map_ccam_codes_v164(f"{CCAM}|JQGA004"))

    def test_segmented_act_is_kept_and_completed(self):
        self.assertEqual(f"{CCAM}|JQGA004...01,{CCAM}|JQGA004*", map_ccam_codes_v164(f"{CCAM}|JQGA004...01"))
        self.assertEqual(f"{CCAM}|JQGA004-001,{CCAM}|JQGA004*", map_ccam_codes_v164(f"{CCAM}|JQGA004-001"))

    def test_truncated_selection_keeps_both_codes(self):
        codes = f"{CCAM}|JQGA004...04,{CCAM}|JQGA004...01"
        expected = f"{CCAM}|JQGA004...04,{CCAM}|JQGA004*,{CCAM}|JQGA004...01"
        self.assertEqual(expected, map_ccam_codes_v164(codes))

    def test_distinct_acts_get_their_own_wildcard(self):
        codes = f"{CCAM}|JQGA004...01,{CCAM}|HGEA002-1101"
        expected = f"{CCAM}|JQGA004...01,{CCAM}|JQGA004*,{CCAM}|HGEA002-1101,{CCAM}|HGEA002*"
        self.assertEqual(expected, map_ccam_codes_v164(codes))

    def test_numeric_node_untouched(self):
        self.assertEqual(f"{CCAM}|001472", map_ccam_codes_v164(f"{CCAM}|001472"))

    def test_match_all_untouched(self):
        self.assertEqual("*", map_ccam_codes_v164("*"))

    def test_non_ccam_system_untouched(self):
        other = "https://terminology.hl7.org/CodeSystem/other"
        self.assertEqual(f"{other}|JQGA004", map_ccam_codes_v164(f"{other}|JQGA004"))

    def test_is_idempotent(self):
        once = map_ccam_codes_v164(f"{CCAM}|JQGA004...01")
        self.assertEqual(once, map_ccam_codes_v164(once))

    def test_end_to_end_procedure_criteria(self):
        query = {
            "version": "v1.6.3",
            "_type": "resource",
            "resourceType": "Procedure",
            "fhirFilter": f"subject.active=true&code={CCAM}|JQGA004...04,{CCAM}|JQGA004...01",
        }
        saved = []
        updater_v164.do_update_old_query_snapshots(
            [Request(json.dumps(query))], lambda r: saved.append(r.serialized_query), dry_run=False, debug=False
        )
        self.assertEqual(1, len(saved))
        result = json.loads(saved[0])
        self.assertEqual("v1.6.4", result["version"])
        expected = f"subject.active=true&code={CCAM}|JQGA004...04,{CCAM}|JQGA004*,{CCAM}|JQGA004...01"
        self.assertEqual(expected, result["fhirFilter"])


@dataclasses.dataclass
class Snapshot:
    uuid: str
    request_id: str
    serialized_query: str
    deleted: object = None


class TestPatchRequestsV170(BaseTests):
    @staticmethod
    def request(*criteria, version="v1.6.4"):
        return {"version": version, "_type": "request", "request": {"_type": "andGroup", "criteria": list(criteria)}}

    @staticmethod
    def run_updater(*queries):
        saved = []
        upgraded = updater_v170.do_update_old_query_snapshots(
            [Request(json.dumps(q)) for q in queries], lambda r: saved.append(json.loads(r.serialized_query)), dry_run=False, debug=False
        )
        return saved, upgraded

    def test_removes_encounter_params_on_observation(self):
        criterion = {
            "_type": "basicResource",
            "resourceType": "Observation",
            "filterFhir": "subject.active=true&code=http://loinc|123&encounter.status=finished&encounter.period-start=ge2024-01-01"
            "&encounter.period-end=le2024-12-31&encounter.service-provider=8312002244&encounter.identifier=12345"
            "&value-quantity=ge10&date=ge2024-01-01",
        }
        saved, upgraded = self.run_updater(self.request(criterion))

        self.assertEqual(1, len(upgraded))
        self.assertEqual("v1.7.0", saved[0]["version"])
        self.assertEqual(
            "subject.active=true&code=http://loinc|123&value-quantity=ge10&date=ge2024-01-01",
            saved[0]["request"]["criteria"][0]["filterFhir"],
        )

    def test_removes_url_encoded_encounter_param(self):
        criterion = {"_type": "basicResource", "resourceType": "Observation", "filterFhir": "code=123&encounter%2Estatus=finished"}
        saved, _ = self.run_updater(self.request(criterion))

        self.assertEqual("code=123", saved[0]["request"]["criteria"][0]["filterFhir"])

    def test_removes_encounter_in_null_filter_and_keeps_date_null_filter(self):
        encounter_filter = '_filter=(encounter.period-start ge 2024-01-01T00:00:00Z) or not (encounter.period-start eq "*")'
        date_filter = '_filter=(date ge 2024-01-01T00:00:00Z) or not (date eq "*")'
        criterion = {"_type": "basicResource", "resourceType": "Observation", "filterFhir": f"code=123&{encounter_filter}&{date_filter}"}
        saved, _ = self.run_updater(self.request(criterion))

        self.assertEqual(f"code=123&{date_filter}", saved[0]["request"]["criteria"][0]["filterFhir"])

    def test_removes_patient_age_on_observation(self):
        criterion = {
            "_type": "basicResource",
            "resourceType": "Observation",
            "filterFhir": "code=123",
            "patientAge": {"minAge": "18-0-0", "maxAge": "65-0-0"},
        }
        saved, upgraded = self.run_updater(self.request(criterion))

        self.assertEqual(1, len(upgraded))
        self.assertNotIn("patientAge", saved[0]["request"]["criteria"][0])
        self.assertEqual("code=123", saved[0]["request"]["criteria"][0]["filterFhir"])

    def test_keeps_other_resources(self):
        criteria = [
            {
                "_type": "basicResource",
                "resourceType": resource,
                "filterFhir": "code=123&encounter.status=finished",
                "patientAge": {"minAge": "18-0-0", "maxAge": None},
            }
            for resource in ("Condition", "Procedure", "MedicationRequest", "ImagingStudy")
        ]
        saved, upgraded = self.run_updater(self.request(*criteria))

        self.assertEqual([], upgraded)
        self.assertEqual(criteria, saved[0]["request"]["criteria"])

    def test_observation_without_encounter_is_unchanged(self):
        query = self.request({"_type": "basicResource", "resourceType": "Observation", "filterFhir": "code=123&date=ge2024-01-01"})
        saved, upgraded = self.run_updater(query)

        self.assertEqual([], upgraded)
        self.assertEqual({**query, "version": "v1.7.0"}, saved[0])

    def test_null_patient_age_is_removed_without_upgrade(self):
        criterion = {"_type": "basicResource", "resourceType": "Observation", "filterFhir": "code=123", "patientAge": None}
        saved, upgraded = self.run_updater(self.request(criterion))

        self.assertEqual([], upgraded)
        self.assertNotIn("patientAge", saved[0]["request"]["criteria"][0])

    def test_nested_group(self):
        criterion = {"_type": "basicResource", "resourceType": "Observation", "filterFhir": "code=123&encounter.status=finished"}
        saved, upgraded = self.run_updater(self.request({"_type": "orGroup", "criteria": [criterion]}))

        self.assertEqual(1, len(upgraded))
        self.assertEqual("code=123", saved[0]["request"]["criteria"][0]["criteria"][0]["filterFhir"])

    def test_only_previous_version_is_migrated(self):
        criterion = {"_type": "basicResource", "resourceType": "Observation", "filterFhir": "code=123&encounter.status=finished"}
        saved, upgraded = self.run_updater(self.request(criterion, version="v1.6.3"), self.request(criterion, version="v1.7.0"))

        self.assertEqual([], saved)
        self.assertEqual([], upgraded)

    def test_update_old_filters(self):
        user = new_random_user()
        biology_filter = create_filter(user, "Observation", "code=123&encounter.status=finished", name="biology")
        other_filter = create_filter(user, "Condition", "code=I10&encounter.status=finished", name="other")

        upgraded = updater_v170.update_old_filters(dry_run=False, debug=False)

        self.assertEqual([biology_filter.uuid], [f.uuid for f in upgraded])
        biology_filter.refresh_from_db()
        other_filter.refresh_from_db()
        self.assertEqual("code=123", biology_filter.filter)
        self.assertEqual("v1.7.0", biology_filter.query_version)
        self.assertEqual("code=I10&encounter.status=finished", other_filter.filter)
        self.assertEqual("v1.7.0", other_filter.query_version)

    def test_upgraded_queries_are_not_kept_in_memory(self):
        query = json.dumps(self.request({"_type": "basicResource", "resourceType": "Observation", "filterFhir": "code=1&encounter.status=finished"}))
        loaded = []

        def snapshots():
            for uuid in ("s1", "s2"):
                snapshot = Snapshot(uuid=uuid, request_id="r1", serialized_query=query)
                loaded.append(weakref.ref(snapshot))
                yield snapshot

        upgraded = updater_v170.do_update_old_query_snapshots(snapshots(), lambda r: None, dry_run=True, debug=False)
        gc.collect()

        self.assertEqual(["s1", "s2"], [u.uuid for u in upgraded])
        self.assertEqual([None, None], [ref() for ref in loaded])

    def test_dry_run_returns_recap_without_saving(self):
        impacted = self.request({"_type": "basicResource", "resourceType": "Observation", "filterFhir": "code=123&encounter.status=finished"})
        not_impacted = self.request({"_type": "basicResource", "resourceType": "Observation", "filterFhir": "code=123"})
        snapshots = [
            Snapshot(uuid="s1", request_id="r1", serialized_query=json.dumps(impacted)),
            Snapshot(uuid="s2", request_id="r1", serialized_query=json.dumps(impacted)),
            Snapshot(uuid="s3", request_id="r2", serialized_query=json.dumps(impacted), deleted="2026-01-01"),
            Snapshot(uuid="s4", request_id="r3", serialized_query=json.dumps(not_impacted)),
        ]
        bio_filter = Filter(uuid="bio", query_version="v1.6.4", fhir_resource="Observation", filter="encounter.status=finished")

        with (
            patch.object(query_request_updater_module.RequestQuerySnapshot.objects, "all", return_value=FakeQuerySet(snapshots)),
            patch.object(query_request_updater_module.FhirFilter.objects, "all", return_value=FakeQuerySet([bio_filter])),
            patch.object(query_request_updater_module.CohortResult.objects, "filter") as cohorts,
            patch.object(query_request_updater_module, "bulk_save") as bulk_save,
            patch.object(updater_v170, "log_recap_table") as log_recap,
        ):
            cohorts.return_value.count.return_value = 5
            updater_v170.update_old_query_snapshots(dry_run=True, debug=False, with_filters=True)

        log_recap.assert_called_once_with({"snapshots": 3, "active_snapshots": 2, "requests": 1, "cohorts": 5, "filters": 1}, True)
        cohorts.assert_called_once_with(request_query_snapshot_id__in=["s1", "s2"])
        bulk_save.assert_not_called()

    def test_log_recap_table(self):
        recap = {"snapshots": 3, "active_snapshots": 2, "requests": 1, "cohorts": 5, "filters": 1}

        with self.assertLogs("cohort.scripts.query_request_updater", level="INFO") as logs:
            updater_v170.log_recap_table(recap, dry_run=True)

        table = logs.output[0]
        self.assertIn("| PATCH v1.7.0 — DRY RUN                   |   Nombre |", table)
        self.assertIn("| Snapshots modifiés (hors supprimés)      |        2 |", table)
        self.assertIn("| Filtres modifiés                         |        1 |", table)

    def test_log_recap_table_without_dry_run(self):
        with self.assertLogs("cohort.scripts.query_request_updater", level="INFO") as logs:
            updater_v170.log_recap_table({"snapshots": 0}, dry_run=False)

        self.assertIn("| PATCH v1.7.0                             |   Nombre |", logs.output[0])
        self.assertNotIn("DRY RUN", logs.output[0])

    def test_deleted_snapshot_stays_deleted(self):
        user = new_random_user()
        request = RequestModel.objects.create(owner=user, name="request", parent_folder=Folder.objects.create(owner=user, name="folder"))
        query = self.request({"_type": "basicResource", "resourceType": "Observation", "filterFhir": "code=123&encounter.status=finished"})
        snapshot = RequestQuerySnapshot.objects.create(owner=user, request=request, serialized_query=json.dumps(query))
        request.delete()

        updater_v170.update_old_query_snapshots(dry_run=False, debug=False, with_filters=False)

        snapshot = RequestQuerySnapshot.all_objects.get(pk=snapshot.pk)
        self.assertEqual("v1.7.0", json.loads(snapshot.serialized_query)["version"])
        self.assertIsNotNone(snapshot.deleted)


class TestQueryPatchSave(BaseTests):
    def setUp(self):
        super().setUp()
        self.user = new_random_user()

    def test_snapshot_changes_made_during_the_patch_are_kept(self):
        request = RequestModel.objects.create(owner=self.user, name="request", parent_folder=Folder.objects.create(owner=self.user, name="folder"))
        query = json.dumps(
            {
                "version": "v1.6.4",
                "_type": "request",
                "request": {"_type": "basicResource", "resourceType": "Observation", "filterFhir": "code=123&encounter.status=finished"},
            }
        )
        snapshot = RequestQuerySnapshot.objects.create(owner=self.user, request=request, serialized_query=query)
        loaded = RequestQuerySnapshot.objects.get(pk=snapshot.pk)
        RequestQuerySnapshot.all_objects.filter(pk=snapshot.pk).update(name="renamed", perimeters_ids=["42"])

        with patch.object(query_request_updater_module.RequestQuerySnapshot.objects, "all", return_value=FakeQuerySet([loaded])):
            updater_v170.update_old_query_snapshots(dry_run=False, with_filters=False)

        saved = RequestQuerySnapshot.all_objects.get(pk=snapshot.pk)
        self.assertEqual("renamed", saved.name)
        self.assertEqual(["42"], saved.perimeters_ids)
        self.assertEqual("v1.7.0", json.loads(saved.serialized_query)["version"])
        self.assertGreater(saved.modified_at, snapshot.modified_at)
        self.assertEqual([query], [p.serialized_query for p in saved.patches.all()])

    def test_filter_changes_made_during_the_patch_are_kept(self):
        fhir_filter = FhirFilter.objects.create(
            owner=self.user,
            name="biology",
            fhir_resource="Observation",
            fhir_version="4.0",
            query_version="v1.6.4",
            filter="code=123&encounter.status=finished",
        )
        loaded = FhirFilter.objects.get(pk=fhir_filter.pk)
        FhirFilter.all_objects.filter(pk=fhir_filter.pk).update(name="renamed")

        with patch.object(query_request_updater_module.FhirFilter.objects, "all", return_value=FakeQuerySet([loaded])):
            updater_v170.update_old_filters(dry_run=False)

        saved = FhirFilter.all_objects.get(pk=fhir_filter.pk)
        self.assertEqual("renamed", saved.name)
        self.assertEqual("code=123", saved.filter)
        self.assertEqual("v1.7.0", saved.query_version)
        self.assertGreater(saved.modified_at, fhir_filter.modified_at)
        self.assertEqual(["code=123&encounter.status=finished"], [p.filter for p in saved.patches.all()])


class TestQueryPatchLogs(BaseTests):
    IPP = "8000000001"

    def test_query_content_is_not_logged(self):
        upgraded = {
            "version": "v1.6.4",
            "_type": "resource",
            "resourceType": "Observation",
            "fhirFilter": f"subject.identifier={self.IPP}&encounter.status=finished",
        }
        failing = {"version": "v1.6.4", "_type": "unknown", "fhirFilter": f"subject.identifier={self.IPP}"}
        queries = [
            Snapshot(uuid="upgraded", request_id="r", serialized_query=json.dumps(upgraded)),
            Snapshot(uuid="failing", request_id="r", serialized_query=json.dumps(failing)),
            Snapshot(uuid="unreadable", request_id="r", serialized_query=f"not json {self.IPP}"),
        ]

        with self.assertLogs("cohort.scripts.query_request_updater", level="INFO") as logs:
            updater_v170.do_update_old_query_snapshots(queries, lambda r: None, dry_run=True, debug=True)

        output = "\n".join(logs.output)
        self.assertNotIn(self.IPP, output)
        self.assertIn("Updating query upgraded", output)
        self.assertIn("Failed to process query failing", output)
        self.assertIn("Could not load query unreadable", output)

    @override_settings(ADMINS=[("admin", "admin@example.org")])
    def test_query_content_is_not_sent_to_admins(self):
        queries = [
            Snapshot(uuid="failing", request_id="r", serialized_query=json.dumps({"version": "v1.6.4", "_type": "unknown", "ipp": self.IPP})),
            Snapshot(uuid="unreadable", request_id="r", serialized_query=f"not json {self.IPP}"),
        ]
        logger = logging.getLogger("cohort.scripts.query_request_updater")
        handler = AdminEmailHandler(include_html=True)
        handler.setLevel(logging.ERROR)
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)

        updater_v170.do_update_old_query_snapshots(queries, lambda r: None, dry_run=True, debug=False)

        self.assertEqual(2, len(mail.outbox))
        for message in mail.outbox:
            self.assertNotIn(self.IPP, message.body)
            self.assertNotIn(self.IPP, message.alternatives[0][0])
            self.assertIn("Traceback", message.body)

    def test_debug_mode_saves_queries_before_and_after(self):
        query = {"version": "v1.6.4", "_type": "resource", "resourceType": "Observation", "fhirFilter": "code=123&encounter.status=finished"}

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(query_request_updater_module.tempfile, "mkdtemp", return_value=directory):
                updater_v170.do_update_old_query_snapshots([Request(json.dumps(query))], lambda r: None, dry_run=True, debug=True)
            before = json.loads(Path(directory, "before").read_text())
            after = json.loads(Path(directory, "after").read_text())

        self.assertEqual([query], before)
        self.assertEqual([{**query, "version": "v1.7.0", "fhirFilter": "code=123"}], after)

    def test_debug_files_are_not_written_by_default(self):
        with (
            patch.object(query_request_updater_module.RequestQuerySnapshot.objects, "all", return_value=FakeQuerySet()),
            patch.object(query_request_updater_module.FhirFilter.objects, "all", return_value=FakeQuerySet()),
            patch.object(query_request_updater_module.tempfile, "mkdtemp") as mkdtemp,
        ):
            updater_v170.update_old_query_snapshots()
            updater_v170.update_old_filters()

        mkdtemp.assert_not_called()


class TestQueryPatchBatches(BaseTests):
    VERSION_ONLY = {"version": "v1.6.4", "_type": "resource", "resourceType": "Condition", "fhirFilter": "code=123"}
    REWRITTEN = {"version": "v1.6.4", "_type": "resource", "resourceType": "Observation", "fhirFilter": "code=123&encounter.status=finished"}

    def setUp(self):
        super().setUp()
        self.user = new_random_user()
        folder = Folder.objects.create(owner=self.user, name="folder")
        self.request = RequestModel.objects.create(owner=self.user, name="request", parent_folder=folder)

    def create_snapshot(self, query):
        return RequestQuerySnapshot.objects.create(owner=self.user, request=self.request, serialized_query=json.dumps(query))

    @staticmethod
    def version_of(snapshot):
        snapshot.refresh_from_db()
        return json.loads(snapshot.serialized_query)["version"]

    def test_every_batch_is_saved(self):
        snapshots = [self.create_snapshot(self.VERSION_ONLY) for _ in range(5)]

        with patch.object(query_request_updater_module, "BATCH_SIZE", 2):
            updater_v170.update_old_query_snapshots(dry_run=False, with_filters=False)

        self.assertEqual(["v1.7.0"] * 5, [self.version_of(s) for s in snapshots])

    def test_number_of_sql_queries_does_not_grow_with_the_number_of_rows(self):
        def count_queries(rows):
            RequestQuerySnapshot.all_objects.all().delete()
            for _ in range(rows):
                self.create_snapshot(self.REWRITTEN)
            with CaptureQueriesContext(connection) as queries:
                updater_v170.update_old_query_snapshots(dry_run=False, with_filters=False)
            return len(queries)

        self.assertEqual(count_queries(2), count_queries(10))

    def test_backup_is_only_kept_when_the_content_changes(self):
        version_only = self.create_snapshot(self.VERSION_ONLY)
        rewritten = self.create_snapshot(self.REWRITTEN)
        before = rewritten.serialized_query

        updater_v170.update_old_query_snapshots(dry_run=False, with_filters=False)

        self.assertEqual("v1.7.0", self.version_of(version_only))
        self.assertEqual([], list(version_only.patches.all()))
        self.assertEqual([(1, before)], [(p.patch_version, p.serialized_query) for p in rewritten.patches.all()])
        rewritten.restore_from_patch(str(rewritten.uuid), 1)
        self.assertEqual("v1.6.4", self.version_of(rewritten))

    def test_backup_follows_the_previous_ones(self):
        snapshot = self.create_snapshot(self.VERSION_ONLY)
        snapshot.serialized_query = json.dumps(self.REWRITTEN)
        snapshot.save()

        updater_v170.update_old_query_snapshots(dry_run=False, with_filters=False)

        self.assertEqual([1, 2], [p.patch_version for p in snapshot.patches.all()])

    def test_filter_backup_is_only_kept_when_the_content_changes(self):
        version_only = create_filter(self.user, "Condition", "code=123", name="version only")
        rewritten = create_filter(self.user, "Observation", "code=123&encounter.status=finished", name="rewritten")

        updater_v170.update_old_filters(dry_run=False)

        version_only.refresh_from_db()
        self.assertEqual("v1.7.0", version_only.query_version)
        self.assertEqual([], list(version_only.patches.all()))
        self.assertEqual([(1, "code=123&encounter.status=finished")], [(p.patch_version, p.filter) for p in rewritten.patches.all()])

    def test_cache_is_invalidated_once_at_the_end(self):
        for _ in range(3):
            self.create_snapshot(self.REWRITTEN)

        with (
            patch.object(cohort_basemodel, "invalidate_cache") as per_row,
            patch.object(query_request_updater_module, "invalidate_cache") as at_the_end,
        ):
            updater_v170.update_old_query_snapshots(dry_run=False, with_filters=False)

        per_row.assert_not_called()
        self.assertCountEqual(["Request", "RequestQuerySnapshot", "User"], [c.kwargs["model_name"] for c in at_the_end.call_args_list])

    def test_cache_is_invalidated_even_when_nothing_is_left_to_write(self):
        # a rerun after an interrupted patch must not leave the cache stale
        with patch.object(query_request_updater_module, "invalidate_cache") as invalidate:
            updater_v170.update_old_query_snapshots(dry_run=False, with_filters=False)

        self.assertCountEqual(["Request", "RequestQuerySnapshot", "User"], [c.kwargs["model_name"] for c in invalidate.call_args_list])

    def test_dry_run_changes_nothing(self):
        snapshot = self.create_snapshot(self.REWRITTEN)

        with patch.object(query_request_updater_module, "invalidate_cache") as invalidate:
            updater_v170.update_old_query_snapshots(dry_run=True, with_filters=False)

        self.assertEqual("v1.6.4", self.version_of(snapshot))
        self.assertEqual([], list(snapshot.patches.all()))
        invalidate.assert_not_called()

    def test_progress_is_logged(self):
        for _ in range(5):
            self.create_snapshot(self.VERSION_ONLY)

        with patch.object(query_request_updater_module, "BATCH_SIZE", 2):
            with self.assertLogs("cohort.scripts.query_request_updater", level="INFO") as logs:
                updater_v170.update_old_query_snapshots(dry_run=True, with_filters=False)

        output = "\n".join(logs.output)
        for step in ["Snapshots: 2/5", "Snapshots: 4/5", "Snapshots: 5/5"]:
            self.assertIn(step, output)


class TestPatchRequestsCommand(BaseTests):
    def setUp(self):
        super().setUp()
        self.filter = create_filter(new_random_user(), "Observation", "code=123&encounter.status=finished")

    def test_dry_run_by_default(self):
        call_command("patch_requests", "v1.7.0")

        self.filter.refresh_from_db()
        self.assertEqual("v1.6.4", self.filter.query_version)

    def test_apply_writes_the_changes(self):
        call_command("patch_requests", "v1.7.0", "--apply")

        self.filter.refresh_from_db()
        self.assertEqual("v1.7.0", self.filter.query_version)
        self.assertEqual("code=123", self.filter.filter)

    def test_filters_can_be_left_out(self):
        call_command("patch_requests", "v1.7.0", "--apply", "--without-filters")

        self.filter.refresh_from_db()
        self.assertEqual("v1.6.4", self.filter.query_version)

    def test_every_patch_script_can_be_run_by_its_version(self):
        scripts = Path(query_request_updater_module.__file__).parent.glob("patch_requests_v*.py")
        versions = ["v" + ".".join(script.stem.removeprefix("patch_requests_v")) for script in scripts]
        versions.remove("v1.3.0")

        for version in versions:
            with self.subTest(version), patch.object(QueryRequestUpdater, "update_old_query_snapshots") as run:
                call_command("patch_requests", version)
                run.assert_called_once_with(dry_run=True, debug=False, with_filters=True)

    def test_patch_that_would_rewrite_queries_of_any_version_is_refused(self):
        with patch.object(QueryRequestUpdater, "update_old_query_snapshots") as run, self.assertRaisesRegex(CommandError, "any version"):
            call_command("patch_requests", "v1.3.0", "--apply")

        run.assert_not_called()

    def test_unknown_version_is_refused(self):
        for version in ["v9.9.9", "latest"]:
            with self.subTest(version), self.assertRaises(CommandError):
                call_command("patch_requests", version)
