import hashlib
import json

from src.cache import wake_worker
from src.database import pool
from src.domain.contract import MIN_ROWS, normalize
from src.errors import Problem
from src.models import audit, datasets, runs


def prepare(data):
    try:
        rows = normalize([row.model_dump() for row in data.rows])
    except ValueError as error:
        raise Problem(422, "invalid_observations", str(error)) from None
    if len(rows) < MIN_ROWS:
        raise Problem(422, "insufficient_rows", f"This project requires at least {MIN_ROWS} observations.")
    checksum = hashlib.sha256(
        json.dumps(rows, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(),
    ).hexdigest()
    return rows, checksum


def ingest(data, actor_id):
    """File an observation import as the head version of its batch.

    Repeating the correction that produced the current head returns that version
    without side effects. New content creates the next immutable version, suspends
    unreviewed runs bound to older snapshots, and queues their recomputation so new
    data is never silently merged into a pending report.
    """
    rows, checksum = prepare(data)
    with pool.connection() as conn:
        # Corrections for one batch serialize so version numbers, supersession, and
        # recomputation stay consistent with a single committed head at a time.
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"ramp-cycles:{data.name}",))
        head = datasets.head(conn, data.name)
        if head is not None and head["checksum"] == checksum:
            return head
        version = head["version"] + 1 if head is not None else 1
        item, _created = datasets.insert(conn, data.name, version, checksum, rows, actor_id)
        audit.record(conn, actor_id, "dataset.ingested", item["id"],
                     {"rows": len(rows), "checksum": checksum, "version": version})
        recomputes = 0
        for stale in runs.supersede_stale(conn, data.name, version):
            audit.record(conn, actor_id, "run.superseded", stale["id"],
                         {"dataset": data.name, "version": version, "had_report": stale["had_report"]})
            replacement = runs.enqueue_recompute(conn, stale, item["id"])
            if replacement is not None:
                recomputes += 1
                audit.record(conn, actor_id, "run.queued", replacement["id"],
                             {"dataset_id": str(item["id"]), "recomputes": str(stale["id"])})
    if recomputes:
        wake_worker()
    return item


def detail(dataset_id):
    with pool.connection() as conn:
        record = datasets.retrieve(conn, dataset_id)
    if record is None:
        raise Problem(404, "dataset_missing", "Observation batch was not found.")
    return {**record, "preview": record["rows"][:5]}


def list_batches(limit, offset):
    with pool.connection() as conn:
        return datasets.latest(conn, limit, offset)


def list_versions(dataset_id, limit, offset):
    with pool.connection() as conn:
        record = datasets.retrieve(conn, dataset_id)
        if record is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
        return datasets.versions(conn, record["name"], limit, offset)
