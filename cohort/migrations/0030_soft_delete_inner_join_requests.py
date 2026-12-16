import json
import logging
from datetime import datetime, timezone

from django.db import migrations

from admin_cohort.tools.cache import invalidate_cache

logger = logging.getLogger(__name__)

# Fixed timestamp: lets the reverse migration restore only the rows soft deleted by this migration
DELETED_AT = datetime(2026, 12, 10, 0, 0, 0, tzinfo=timezone.utc)


def is_inner_join(serialized_query):
    try:
        query = json.loads(serialized_query)
    except ValueError:
        return False
    return isinstance(query, dict) and query.get("_type") == "InnerJoin"


def soft_delete_inner_join_requests(apps, schema_editor):
    # Early 2021 queries that the application can no longer open
    Request = apps.get_model("cohort", "Request")
    RequestQuerySnapshot = apps.get_model("cohort", "RequestQuerySnapshot")
    DatedMeasure = apps.get_model("cohort", "DatedMeasure")
    # the default manager of the snapshots hides those of the subsets
    snapshots = RequestQuerySnapshot._base_manager.filter(deleted__isnull=True)
    used_by = [
        (apps.get_model("cohort", "CohortResult"), "request_query_snapshot_id__in"),
        (apps.get_model("cohort", "FeasibilityStudy"), "request_query_snapshot_id__in"),
        (apps.get_model("cohort", "RequestRefreshSchedule"), "request_snapshot_id__in"),
    ]

    candidates = set(snapshots.filter(serialized_query__contains="InnerJoin", request__deleted__isnull=True).values_list("request_id", flat=True))
    request_ids, snapshot_ids = [], []
    for request_id in candidates:
        rows = list(snapshots.filter(request_id=request_id).values_list("uuid", "serialized_query"))
        if not all(is_inner_join(query) for _, query in rows):
            continue
        ids = [uuid for uuid, _ in rows]
        if any(model._base_manager.filter(deleted__isnull=True, **{lookup: ids}).exists() for model, lookup in used_by):
            continue
        request_ids.append(request_id)
        snapshot_ids.extend(ids)

    if not request_ids:
        logger.info("No request made only of InnerJoin queries, nothing to soft delete")
        return

    logger.info("Soft deleting request(s): %s", sorted(str(uuid) for uuid in request_ids))
    Request._base_manager.filter(uuid__in=request_ids).update(deleted=DELETED_AT, modified_at=DELETED_AT)
    cascade = dict(deleted=DELETED_AT, modified_at=DELETED_AT, deleted_by_cascade=True)
    snapshots.filter(uuid__in=snapshot_ids).update(**cascade)
    DatedMeasure._base_manager.filter(deleted__isnull=True, request_query_snapshot_id__in=snapshot_ids).update(**cascade)
    invalidate_caches()
    logger.info("Soft deleted %d request(s) and %d query snapshot(s)", len(request_ids), len(snapshot_ids))


def restore_inner_join_requests(apps, schema_editor):
    for model_name in ["Request", "RequestQuerySnapshot", "DatedMeasure"]:
        model = apps.get_model("cohort", model_name)
        restored = model._base_manager.filter(deleted=DELETED_AT).update(deleted=None, deleted_by_cascade=False)
        logger.info("Restored %d %s", restored, model_name)
    invalidate_caches()


def invalidate_caches():
    # update() does not go through save(), which would invalidate the cached lists
    for model_name in ["Folder", "Request", "RequestQuerySnapshot", "DatedMeasure"]:
        invalidate_cache(model_name=model_name)


class Migration(migrations.Migration):
    dependencies = [
        ("cohort", "0029_finish_long_pending_dated_measures"),
    ]

    operations = [
        migrations.RunPython(code=soft_delete_inner_join_requests, reverse_code=restore_inner_join_requests),
    ]
