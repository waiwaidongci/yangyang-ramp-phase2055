from uuid import uuid4

from psycopg.types.json import Jsonb


SUMMARY = "id, dataset_id, parameters, state, attempts, created_at, finished_at, failure"


def enqueue(conn, data, actor, key):
    params = Jsonb(data.parameters.model_dump())
    created = conn.execute(
        f"""INSERT INTO runs(id,dataset_id,parameters,created_by,request_key)
        VALUES (%s,%s,%s,%s,%s) ON CONFLICT(created_by,request_key) DO NOTHING RETURNING {SUMMARY}""",
        (uuid4(), data.dataset_id, params, actor, key),
    ).fetchone()
    if created:
        return created, True
    existing = find_by_key(conn, actor, key)
    return existing, False


def find_by_key(conn, actor, key):
    return conn.execute(
        f"SELECT {SUMMARY} FROM runs WHERE created_by=%s AND request_key=%s", (actor, key),
    ).fetchone()


def supersede_stale(conn, name, version):
    """Suspend every unreviewed run still bound to an older snapshot of the batch.

    Queued and running runs keep their original binding; they are suspended here so
    their late results are discarded instead of silently mixing observation versions.
    Succeeded runs without a final review keep their report for the audit trail.
    """
    return conn.execute(
        """UPDATE runs r SET state='superseded', claim_token=NULL, lease_until=NULL,
            finished_at=coalesce(r.finished_at, now())
        FROM datasets d
        WHERE r.dataset_id=d.id AND d.name=%s AND d.version<%s
          AND (r.state IN ('queued','running')
               OR (r.state='succeeded' AND NOT EXISTS (SELECT 1 FROM reviews rv WHERE rv.run_id=r.id)))
        RETURNING r.id, r.parameters, r.created_by, (r.report IS NOT NULL) AS had_report""",
        (name, version),
    ).fetchall()


def enqueue_recompute(conn, stale_run, dataset_id):
    """Queue the replacement computation on the new snapshot. The deterministic
    request key makes a repeated supersession of the same run a no-op."""
    return conn.execute(
        f"""INSERT INTO runs(id,dataset_id,parameters,created_by,request_key)
        VALUES (%s,%s,%s,%s,%s) ON CONFLICT(created_by,request_key) DO NOTHING RETURNING {SUMMARY}""",
        (uuid4(), dataset_id, Jsonb(stale_run["parameters"]), stale_run["created_by"],
         f"recompute:{stale_run['id']}"),
    ).fetchone()


def retrieve(conn, run_id, lock=False):
    statement = "SELECT * FROM runs WHERE id=%s FOR UPDATE" if lock else "SELECT * FROM runs WHERE id=%s"
    return conn.execute(statement, (run_id,)).fetchone()


def latest(conn, state, limit, offset):
    if state is None:
        query = f"SELECT {SUMMARY} FROM runs"
        args = ()
    else:
        query = f"SELECT {SUMMARY} FROM runs WHERE state=%s"
        args = (state,)
    return conn.execute(query + " ORDER BY created_at DESC,id DESC LIMIT %s OFFSET %s", (*args, limit, offset)).fetchall()


def claim(conn):
    job = conn.execute(
        """WITH candidate AS (
            SELECT id FROM runs
            WHERE state='queued' OR (state='running' AND lease_until<now() AND attempts<3)
            ORDER BY created_at,id FOR UPDATE SKIP LOCKED LIMIT 1
        ) UPDATE runs r SET state='running', attempts=r.attempts+1, claim_token=%s,
            lease_until=now()+interval '3 minutes'
        FROM candidate c WHERE r.id=c.id RETURNING r.*""", (uuid4(),),
    ).fetchone()
    if job is None:
        conn.execute(
            """UPDATE runs SET state='failed', failure='Worker lease expired three times.',
            finished_at=now(), claim_token=NULL, lease_until=NULL
            WHERE state='running' AND lease_until<now() AND attempts>=3"""
        )
    return job


def finish(conn, run_id, claim_token, report, failure):
    state = "failed" if failure else "succeeded"
    payload = Jsonb(report) if report is not None else None
    return conn.execute(
        """UPDATE runs SET state=%s, report=%s, failure=%s, finished_at=now(),
        lease_until=NULL, claim_token=NULL WHERE id=%s AND claim_token=%s AND state='running' RETURNING id""",
        (state, payload, failure, run_id, claim_token),
    ).fetchone()
