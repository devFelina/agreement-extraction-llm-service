"""MySQL job queue. Same function names as the old SQLite functions in main.py."""
import datetime
import json
import time
from typing import Any, Dict, Optional, Tuple

from db import cursor

RETENTION_DAYS = 7


def init_db():
    with cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS extraction_jobs (
                reference       VARCHAR(40) PRIMARY KEY,
                idempotency_key VARCHAR(255) COLLATE utf8mb4_bin UNIQUE,
                file_sha256     CHAR(64) NOT NULL,
                file_ext        VARCHAR(10) NOT NULL,
                file_path       VARCHAR(500),
                schema_version  VARCHAR(10) NOT NULL DEFAULT '1.0',
                priority        VARCHAR(20) NOT NULL DEFAULT 'interactive',
                status          VARCHAR(20) NOT NULL DEFAULT 'queued',
                received_at     VARCHAR(32) NOT NULL,
                completed_at    DOUBLE,
                result_json     LONGTEXT,
                error_json      TEXT,
                INDEX (status, received_at)
            ) CHARACTER SET utf8mb4
            """
        )


def _one(sql: str, args=()) -> Optional[Dict[str, Any]]:
    with cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchone()


def _run(sql: str, args=()):
    with cursor() as cur:
        cur.execute(sql, args)


def db_get_by_idempotency(idem_key: str):
    return _one("SELECT * FROM extraction_jobs WHERE idempotency_key = %s", (idem_key,))


def db_get_by_reference(ref: str):
    return _one("SELECT * FROM extraction_jobs WHERE reference = %s", (ref,))


def db_insert_job(reference, idempotency_key, file_sha256, file_ext,
                  file_path, schema_version, priority, received_at):
    _run(
        """
        INSERT INTO extraction_jobs (reference, idempotency_key, file_sha256, file_ext,
            file_path, schema_version, priority, received_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (reference, idempotency_key, file_sha256, file_ext,
         file_path, schema_version, priority, received_at),
    )


def db_fetch_next_queued_job():
    """Interactive jobs go first. The row lock stops two workers taking one job."""
    with cursor() as cur:
        cur.execute(
            """
            SELECT * FROM extraction_jobs WHERE status = 'queued'
            ORDER BY (priority <> 'interactive'), received_at
            LIMIT 1 FOR UPDATE SKIP LOCKED
            """
        )
        job = cur.fetchone()
        if job:
            cur.execute(
                "UPDATE extraction_jobs SET status = 'processing' WHERE reference = %s",
                (job["reference"],),
            )
        return job


def db_mark_completed(reference: str, result_dict: Dict[str, Any]):
    _run(
        "UPDATE extraction_jobs SET status = 'completed', completed_at = %s, "
        "result_json = %s, file_path = NULL WHERE reference = %s",
        (time.time(), json.dumps(result_dict), reference),
    )


def db_mark_failed(reference: str, code: str, message: str, retryable: bool):
    error = {"code": code, "message": message, "retryable": retryable}
    _run(
        "UPDATE extraction_jobs SET status = 'failed', completed_at = %s, "
        "error_json = %s, file_path = NULL WHERE reference = %s",
        (time.time(), json.dumps(error), reference),
    )


def db_delete_job(reference: str):
    job = db_get_by_reference(reference)
    if job:
        _run("DELETE FROM extraction_jobs WHERE reference = %s", (reference,))
    return job


def db_get_health_metrics() -> Tuple[int, Optional[int]]:
    row = _one(
        "SELECT COUNT(*) AS depth, MIN(received_at) AS oldest "
        "FROM extraction_jobs WHERE status = 'queued'"
    )
    age = None
    if row["oldest"]:
        oldest = datetime.datetime.fromisoformat(row["oldest"].replace("Z", "+00:00"))
        now = datetime.datetime.now(datetime.timezone.utc)
        age = max(0, int((now - oldest).total_seconds()))
    return row["depth"], age


def db_cleanup_expired_jobs():
    _run(
        "DELETE FROM extraction_jobs WHERE completed_at < %s",
        (time.time() - RETENTION_DAYS * 86400,),
    )
