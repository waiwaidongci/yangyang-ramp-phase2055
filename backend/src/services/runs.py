from src.cache import wake_worker
from src.database import pool
from src.errors import Problem
from src.models import audit, datasets, runs


def submit(data, actor_id, key):
    with pool.connection() as conn:
        dataset = datasets.retrieve(conn, data.dataset_id)
        if dataset is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
        # Submissions serialize with corrections of the same batch so a run never
        # starts on a snapshot that a committed correction has already replaced.
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"ramp-cycles:{dataset['name']}",))
        if key is not None:
            replay = runs.find_by_key(conn, actor_id, key)
            if replay is not None:
                if replay["dataset_id"] != data.dataset_id or replay["parameters"] != data.parameters.model_dump():
                    raise Problem(409, "request_key_conflict", "Use a different idempotency key for this run.")
                return replay
        head = datasets.newer_version(conn, data.dataset_id)
        if head is not None:
            raise Problem(409, "dataset_version_stale",
                          f"Batch '{dataset['name']}' is at version {head['version']}; submit against the latest snapshot.")
        run, created = runs.enqueue(conn, data, actor_id, key)
        if not created:
            # A concurrent request holding the same key won the insert.
            if run["dataset_id"] != data.dataset_id or run["parameters"] != data.parameters.model_dump():
                raise Problem(409, "request_key_conflict", "Use a different idempotency key for this run.")
            return run
        audit.record(conn, actor_id, "run.queued", run["id"], {"dataset_id": str(data.dataset_id)})
    wake_worker()
    return run


def detail(run_id):
    with pool.connection() as conn:
        run = runs.retrieve(conn, run_id)
    if run is None:
        raise Problem(404, "run_missing", "Run was not found.")
    return run


def list_runs(state, limit, offset):
    with pool.connection() as conn:
        return runs.latest(conn, state.value if state else None, limit, offset)
