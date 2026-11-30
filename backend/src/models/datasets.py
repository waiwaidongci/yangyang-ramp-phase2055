from uuid import uuid4

from psycopg.types.json import Jsonb


SUMMARY = "id, name, version, checksum, row_count, created_at"


def head(conn, name):
    """The newest version of a batch, if the name exists at all."""
    return conn.execute(
        f"SELECT {SUMMARY} FROM datasets WHERE name=%s ORDER BY version DESC LIMIT 1", (name,),
    ).fetchone()


def insert(conn, name, version, checksum, rows, actor_id):
    created = conn.execute(
        f"INSERT INTO datasets(id,name,version,checksum,rows,row_count,created_by) "
        f"VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(name,version) DO NOTHING RETURNING {SUMMARY}",
        (uuid4(), name, version, checksum, Jsonb(rows), len(rows), actor_id),
    ).fetchone()
    if created:
        return created, True
    return conn.execute(
        f"SELECT {SUMMARY} FROM datasets WHERE name=%s AND version=%s", (name, version),
    ).fetchone(), False


def retrieve(conn, dataset_id):
    return conn.execute("SELECT * FROM datasets WHERE id=%s", (dataset_id,)).fetchone()


def latest(conn, limit, offset):
    """One row per batch: its newest version."""
    return conn.execute(
        f"""SELECT * FROM (
            SELECT DISTINCT ON (name) {SUMMARY} FROM datasets ORDER BY name, version DESC
        ) heads ORDER BY created_at DESC, id DESC LIMIT %s OFFSET %s""",
        (limit, offset),
    ).fetchall()


def versions(conn, name, limit, offset):
    return conn.execute(
        f"SELECT {SUMMARY} FROM datasets WHERE name=%s ORDER BY version DESC LIMIT %s OFFSET %s",
        (name, limit, offset),
    ).fetchall()


def newer_version(conn, dataset_id):
    """The head of the batch once it has moved past the given snapshot, else None."""
    return conn.execute(
        f"""SELECT {SUMMARY} FROM datasets head
        WHERE head.name = (SELECT name FROM datasets WHERE id=%s)
          AND head.version > (SELECT version FROM datasets WHERE id=%s)
        ORDER BY head.version DESC LIMIT 1""",
        (dataset_id, dataset_id),
    ).fetchone()
