import json
import logging
import operator
import tempfile
import traceback
from collections import Counter
from dataclasses import dataclass
from functools import reduce
from pathlib import Path
from typing import List, Tuple, TypeVar, Callable, Any, Optional, Dict, Union, Iterable, Iterator

from django.db import transaction
from django.db.backends.base.base import BaseDatabaseWrapper
from django.db.models import Max
from django.utils import timezone

from admin_cohort.tools.cache import invalidate_cache
from cohort.models import CohortResult, RequestQuerySnapshot, FhirFilter
from cohort.models.fhir_filter import FilterFhirPatch
from cohort.models.request_query_snapshot import RequestQuerySnapshotPatch

logger = logging.getLogger(__name__)

RESOURCE_DEFAULT = "_"
MATCH_ALL_VALUES = "__MATCH_ALL_VALUES__"
BATCH_SIZE = 500


@dataclass
class _FilterQuerySnapshot:
    filter_uuid: Any
    serialized_query: str
    instance: Any = None

    @property
    def uuid(self):
        return self.filter_uuid


@dataclass
class _UpgradedQuery:
    """What the recap needs, without keeping the whole row in memory"""

    uuid: Any
    request_id: Any
    deleted: Any


def query_content_changed(old: str, new: str) -> bool:
    """A new version number alone is not worth a backup"""
    old_query, new_query = json.loads(old), json.loads(new)
    old_query.pop("version", None)
    new_query.pop("version", None)
    return old_query != new_query


def bulk_save(
    rows: List[Any],
    content_field: str,
    other_fields: List[str],
    content_changed: Callable[[str, str], bool],
    patch_model: Any,
    parent_field: str,
):
    """
    Writes the rows in one go, after backing up in `patch_model` the content of those whose content changes.
    Only the given fields are written, so that other changes made since the rows were loaded are kept.
    """
    model = type(rows[0])
    with transaction.atomic():
        current = dict(model.all_objects.select_for_update().filter(pk__in=[r.pk for r in rows]).values_list("pk", content_field))
        backups = {r.pk: current[r.pk] for r in rows if r.pk in current and content_changed(current[r.pk], getattr(r, content_field))}
        parent_id = f"{parent_field}_id"
        last_versions = dict(
            patch_model.objects.filter(**{f"{parent_id}__in": list(backups)}).values_list(parent_id).annotate(Max("patch_version")).order_by()
        )
        patch_model.objects.bulk_create(
            [
                patch_model(**{parent_id: pk, content_field: content, "uuid": str(pk), "patch_version": last_versions.get(pk, 0) + 1})
                for pk, content in backups.items()
            ]
        )
        now = timezone.now()
        for row in rows:
            row.modified_at = now
        model.all_objects.bulk_update(rows, [content_field, *other_fields, "modified_at"])


class _Batch:
    """Rows waiting to be written together"""

    def __init__(self, model: Any, **save_options):
        self.model = model
        self.save_options = save_options
        self.rows: List[Any] = []

    def add(self, row: Any):
        self.rows.append(row)
        if len(self.rows) >= BATCH_SIZE:
            self.flush()

    def flush(self):
        if self.rows:
            bulk_save(self.rows, **self.save_options)
            self.rows = []

    def invalidate_caches(self):
        # bulk_update() does not go through save(), which would scan the whole cache for every row
        related_models = {f.related_model.__name__ for f in self.model._meta.fields if f.is_relation}
        for model_name in {self.model.__name__, *related_models}:
            invalidate_cache(model_name=model_name)


def read_with_progress(queryset: Any, label: str) -> Iterator[Any]:
    total = queryset.count()
    for index, row in enumerate(queryset.iterator(chunk_size=BATCH_SIZE), 1):
        yield row
        if index % BATCH_SIZE == 0 or index == total:
            logger.info("%s: %d/%d", label, index, total)


def find_mapped_code(
    code: str, src_system: str, target_system: str, default_value: Callable[[str], str], db: BaseDatabaseWrapper, code_mapping_cache: Dict[str, str]
) -> str:
    if code in code_mapping_cache:
        return code_mapping_cache[code]
    logger.info(f"Searching for code {code}")
    cursor = db.cursor()
    q = """
        WITH src_codes AS (
            SELECT source_concept_id as src_id,source_concept_code as src_code 
            FROM omop.concept_fhir 
            WHERE source_vocabulary_reference = %s AND delete_datetime IS NULL
            ),
            target_codes AS (
            SELECT source_concept_id as target_id,source_concept_code as target_code 
            FROM omop.concept_fhir 
            WHERE source_vocabulary_reference = %s AND delete_datetime IS NULL
            )
        SELECT target_code FROM omop.concept_relationship r
        INNER JOIN src_codes o
        ON o.src_id = r.concept_id_1
        INNER JOIN target_codes a
        ON a.target_id = r.concept_id_2
        WHERE relationship_id = 'Maps to' AND r.delete_datetime IS NULL AND o.src_code = %s;
        """
    cursor.execute(q, (src_system, target_system, code))
    res = cursor.fetchone()
    if not res:
        logger.info(f"Failed to find related atc code {code}")
        code_mapping_cache[code] = default_value(code)
        return code_mapping_cache[code]
    code_mapping_cache[code] = target_system + "|" + res[0]
    return code_mapping_cache[code]


class QueryRequestUpdater:
    def __init__(
        self,
        version_name: str,
        previous_version_name: Optional[List[str]],
        filter_mapping: Dict[str, Dict[str, str]],
        filter_names_to_skip: Dict[str, List[str | Callable[[str, str], bool]]],
        filter_values_mapping: Dict[str, Dict[str, Dict[str, Union[str, Callable[[str], str]]]]],
        static_required_filters: Dict[str, List[Union[str, Callable[[List[str]], Optional[str]]]]],
        resource_name_mapping: Dict[str, str],
        post_process_basic_resource: Optional[Callable[[Any], bool]] = lambda x: False,
        post_process_group_resource: Optional[Callable[[Any], bool]] = lambda x: False,
    ):
        self.version_name = version_name
        self.previous_version_name = previous_version_name
        self.filter_mapping = filter_mapping
        self.filter_names_to_skip = filter_names_to_skip
        self.filter_values_mapping = filter_values_mapping
        self.static_required_filters = static_required_filters
        self.resource_name_mapping = resource_name_mapping
        self.post_process_basic_resource = post_process_basic_resource
        self.post_process_group_resource = post_process_group_resource

    def map_resource_name(self, resource_name: str) -> Tuple[str, bool]:
        if resource_name in self.resource_name_mapping:
            return self.resource_name_mapping[resource_name], True
        return resource_name, False

    def map_filter_name(self, filter_name: str, resource: str) -> Tuple[str, bool]:
        if resource in self.filter_mapping and filter_name in self.filter_mapping[resource]:
            new_name = self.filter_mapping[resource][filter_name]
            logger.info(f"Remapping {filter_name} for {resource} into {new_name}")
            return new_name, True
        elif RESOURCE_DEFAULT in self.filter_mapping and filter_name in self.filter_mapping[RESOURCE_DEFAULT]:
            new_name = self.filter_mapping[RESOURCE_DEFAULT][filter_name]
            logger.info(f"Remapping {filter_name} for {resource} into {new_name}")
            return new_name, True
        return filter_name, False

    def map_filter_value(self, filter_name: str, resource: str, filter_value: str) -> Tuple[str, bool]:
        if resource in self.filter_values_mapping and filter_name in self.filter_values_mapping[resource]:
            if filter_value in self.filter_values_mapping[resource][filter_name]:
                return self.filter_values_mapping[resource][filter_name][filter_value], True
            elif MATCH_ALL_VALUES in self.filter_values_mapping[resource][filter_name]:
                new_val = self.filter_values_mapping[resource][filter_name][MATCH_ALL_VALUES](filter_value)
                return new_val, True
        return filter_value, False

    def add_static_required_filters(self, filters: List[str], resource: str) -> bool:
        has_changed = False
        if resource in self.static_required_filters:
            for static_filter in self.static_required_filters[resource]:
                if callable(static_filter):
                    new_filter = static_filter([*filters])
                    if new_filter:
                        has_changed = True
                        filters.append(new_filter)
                elif static_filter not in filters:
                    has_changed = True
                    filters.append(static_filter)
        return has_changed

    def skip_filter(self, filter_name, resource, filter_value="") -> bool:
        for to_skip in self.filter_names_to_skip.get(resource, []):
            if callable(to_skip):
                if to_skip(filter_name, filter_value):
                    return True
            elif to_skip == filter_name:
                return True
        return False

    def process_filters(self, filter_items: List[str], resource: str) -> Tuple[str, bool]:
        updated_filters = []
        changed = False
        for filter_item in filter_items:
            if filter_item.strip():
                if "=" not in filter_item:
                    updated_filters.append(filter_item)
                    continue
                filter_name, filter_value = filter_item.split("=", 1)
                if not self.skip_filter(filter_name, resource, filter_value):
                    new_filter_name, has_changed = self.map_filter_name(filter_name, resource)
                    new_filter_value, value_changed = self.map_filter_value(filter_name, resource, filter_value)
                    updated_filters.append(f"{new_filter_name}={new_filter_value}")
                    changed = changed or has_changed or value_changed
                else:
                    changed = True
        self.add_static_required_filters(updated_filters, resource)
        return "&".join(updated_filters), changed

    def process_resource(self, resource_query, filter_key) -> bool:
        preprocess_filter = resource_query[filter_key].strip().replace(" & ", "__AND__").replace(" && ", "__ANDX2__")
        original_resource_name = resource_query["resourceType"]
        new_resource_name, resource_name_changed = self.map_resource_name(original_resource_name)
        resource_query["resourceType"] = new_resource_name
        filter_items = preprocess_filter.split("&")
        updated_filter, changed = self.process_filters(filter_items, original_resource_name)
        resource_query[filter_key] = updated_filter.replace("__AND__", " & ").replace("__ANDX2__", " && ")
        return changed or resource_name_changed

    def process_inner_join(self, query) -> bool:
        if query.get("_type") == "InnerJoin":
            # every child must be processed, even once one of them has changed
            changes = [self.process_inner_join(child) for child in query["child"]]
            return True in changes
        else:
            return self.process_resource(query, "fhirFilter")

    def process_basic_resource(self, resource: Any) -> bool:
        has_changed = self.process_resource(resource, "filterFhir")
        post_process_changed = self.post_process_basic_resource(resource)
        return post_process_changed or has_changed

    def process_group_resource(self, resource: Any, has_changed: List[bool]) -> bool:
        group_changed = self.post_process_group_resource(resource)
        return reduce(lambda x, y: x or y, has_changed, group_changed)

    T = TypeVar("T")

    def walk_query(
        self, query: Any, basic_resource_visitor: Callable[[Any], T], group_resource_visitor: Callable[[Any, List[T]], Optional[T]]
    ) -> Optional[T]:
        if "criteria" in query:
            group_criteria_expression_result = []
            for criteria in query["criteria"]:
                criteria_result = self.walk_query(criteria, basic_resource_visitor, group_resource_visitor)
                if criteria_result:
                    group_criteria_expression_result.append(criteria_result)
            return group_resource_visitor(query, group_criteria_expression_result)

        return basic_resource_visitor(query)

    def process_request(self, query) -> bool:
        if "request" in query:
            has_changed = self.walk_query(query["request"], self.process_basic_resource, self.process_group_resource) or False
            return has_changed
        return False

    def is_from_previous_version(self, query_version) -> bool:
        return self.previous_version_name is None or query_version in self.previous_version_name

    def process_query(self, query, debug_path: Optional[Path] = None, query_id: Any = None) -> Tuple[bool, bool]:
        """
        By default has_changed will be True even if there is no modification since we need to upgrade the version number
        Returns: A tuple has_changed, was_upgraded
        """
        if not query:
            return False, False

        # skip queries already updated or not from the previous version
        query_version = query.get("version", None)
        if query_version == self.version_name or not self.is_from_previous_version(query_version):
            return False, False
        _type = query.get("_type", None)
        was_upgraded = False
        try:
            if "request" == _type:
                was_upgraded = self.process_request(query)
            elif "InnerJoin" == _type:
                was_upgraded = self.process_inner_join(query)
            elif "resource" == _type:
                was_upgraded = self.process_resource(query, "fhirFilter")
            else:
                raise ValueError(f"Unknown query type {_type}")

            query["version"] = self.version_name
        except Exception:
            # no exc_info: the admin email would include local variables, so the query itself
            logger.error("Failed to process query %s\n%s", query_id, traceback.format_exc())  # NOSONAR
            if debug_path:
                failed_path, _ = tempfile.mkstemp(dir=str(debug_path))
                with open(failed_path, "w") as fh:
                    json.dump(query, fh)
        # if the process failed then we don't want to save the changes
        return query.get("version", None) == self.version_name, was_upgraded

    def do_update_old_query_snapshots(self, queries: Iterable[Any], save_query: Callable[[Any], None], dry_run, debug) -> List[_UpgradedQuery]:
        """
        Returns: the queries whose content was actually modified (not only their version number)
        """
        error_loading = 0
        processed = 0
        changed_queries = []
        upgraded_queries = []
        versions_recap = {}
        loaded_versions: Counter = Counter()
        debug_path = Path(tempfile.mkdtemp(prefix=f"update_{self.version_name}_")) if debug else None
        for rqs in queries:
            query_id = getattr(rqs, "uuid", None)
            try:
                query = json.loads(rqs.serialized_query)
                query_version = query.get("version", None)
            except Exception:
                error_loading += 1
                logger.error("Could not load query %s\n%s", query_id, traceback.format_exc())  # NOSONAR
                continue
            loaded_versions[query_version] += 1
            has_changed, was_upgraded = self.process_query(query, debug_path, query_id)
            updated_query = json.dumps(query)
            new_query_version = self.version_name if has_changed else query_version
            versions_recap[new_query_version] = versions_recap.get(new_query_version, 0) + 1
            if not has_changed:
                continue
            processed += 1
            if was_upgraded:
                upgraded_queries.append(_UpgradedQuery(query_id, getattr(rqs, "request_id", None), getattr(rqs, "deleted", None)))
                if debug:
                    logger.info("Updating query %s", query_id)
                    changed_queries.append({"before": rqs.serialized_query, "after": updated_query})
            rqs.serialized_query = updated_query
            if not dry_run:
                save_query(rqs)
        logger.info(f"Processed {processed} queries ({len(upgraded_queries)} upgraded)")
        logger.info(f"Versions recap : {versions_recap}")
        self.log_skipped(loaded_versions, error_loading)
        self.write_debug_files(debug_path, changed_queries)
        return upgraded_queries

    def log_skipped(self, loaded_versions: Counter, error_loading: int):
        logger.info(f"Skipped, already updated: {loaded_versions[self.version_name]}")
        other_versions = {
            version: count
            for version, count in loaded_versions.items()
            if version != self.version_name and not self.is_from_previous_version(version)
        }
        if other_versions:
            logger.info(f"Skipped, not from previous version (expected: {self.previous_version_name}): {other_versions}")
        if error_loading:
            logger.warning(f"{error_loading} failed to load")

    @staticmethod
    def write_debug_files(debug_path: Optional[Path], changed_queries: List[Dict[str, str]]):
        if not debug_path:
            return
        for state in ("before", "after"):
            with open(debug_path / state, "w") as fh:
                json.dump([json.loads(c[state]) for c in changed_queries], fh, indent=2)

    def update_old_query_snapshots(self, dry_run: bool = True, debug: bool = False, with_filters: bool = True):
        """
        Logs a recap of the modified snapshots, requests, cohorts and filters.
        RequestQuerySnapshot.objects includes soft deleted snapshots: they are migrated but counted apart.
        """
        logger.info(f"Will update requests to version {self.version_name}. Dry run : {dry_run}")
        batch = _Batch(
            RequestQuerySnapshot,
            content_field="serialized_query",
            other_fields=[],
            content_changed=query_content_changed,
            patch_model=RequestQuerySnapshotPatch,
            parent_field="snapshot",
        )
        try:
            all_rqs = read_with_progress(RequestQuerySnapshot.objects.all(), "Snapshots")
            upgraded_rqs = self.do_update_old_query_snapshots(all_rqs, batch.add, dry_run, debug)
            batch.flush()
        finally:
            if not dry_run:
                batch.invalidate_caches()
        active_rqs = [rqs for rqs in upgraded_rqs if rqs.deleted is None]
        recap = {
            "snapshots": len(upgraded_rqs),
            "active_snapshots": len(active_rqs),
            "requests": len({rqs.request_id for rqs in active_rqs}),
            "cohorts": CohortResult.objects.filter(request_query_snapshot_id__in=[rqs.uuid for rqs in active_rqs]).count(),
        }
        if with_filters:
            recap["filters"] = len(self.update_old_filters(dry_run, debug))
        self.log_recap_table(recap, dry_run)

    RECAP_LABELS = {
        "snapshots": "Snapshots modifiés (supprimés compris)",
        "active_snapshots": "Snapshots modifiés (hors supprimés)",
        "requests": "Requêtes distinctes",
        "cohorts": "Cohortes liées",
        "filters": "Filtres modifiés",
    }

    def log_recap_table(self, recap: Dict[str, int], dry_run: bool):
        title = f"PATCH {self.version_name}{' — DRY RUN' if dry_run else ''}"
        separator = "+" + "-" * 42 + "+" + "-" * 10 + "+"
        rows = [separator, f"| {title:<40} | {'Nombre':>8} |", separator]
        rows += [f"| {self.RECAP_LABELS.get(key, key):<40} | {value:>8} |" for key, value in recap.items()]
        rows.append(separator)
        logger.info("Upgraded recap :\n" + "\n".join(rows))

    def update_old_filters(self, dry_run: bool = True, debug: bool = False) -> List[_UpgradedQuery]:
        logger.info(f"Will update filters to version {self.version_name}. Dry run : {dry_run}")
        batch = _Batch(
            FhirFilter,
            content_field="filter",
            other_fields=["query_version"],
            content_changed=operator.ne,
            patch_model=FilterFhirPatch,
            parent_field="filter_fhir",
        )

        def add_to_batch(f: _FilterQuerySnapshot):
            query = json.loads(f.serialized_query)
            f.instance.query_version = query.get("version", self.version_name)
            # trimmed as FhirFilter.save() does, which bulk_update() does not call
            f.instance.filter = query["fhirFilter"].strip("&=")
            batch.add(f.instance)

        queries = (
            _FilterQuerySnapshot(
                filter_uuid=f.uuid,
                serialized_query=json.dumps(
                    {"version": f.query_version, "_type": "resource", "resourceType": f.fhir_resource, "fhirFilter": f.filter}
                ),
                instance=f,
            )
            for f in read_with_progress(FhirFilter.objects.all(), "Filters")
        )
        try:
            upgraded = self.do_update_old_query_snapshots(queries, add_to_batch, dry_run, debug)
            batch.flush()
        finally:
            if not dry_run:
                batch.invalidate_caches()
        return upgraded
