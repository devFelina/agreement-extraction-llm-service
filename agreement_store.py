"""Permanent local storage for extracted agreements, with duplicate prevention.

Kept apart from the job queue database, whose rows are purged after 7 days.
"""
import hashlib
import json
import re
import unicodedata
from typing import Any, Dict, List, Optional

import pymysql

from db import cursor

def init_agreements_db() -> None:
    with cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS agreements (
                id               BIGINT AUTO_INCREMENT PRIMARY KEY,
                file_sha256      CHAR(64) NOT NULL UNIQUE,  -- same file
                business_key     CHAR(64) UNIQUE,           -- same agreement, different file
                agreement_number VARCHAR(100),
                title            VARCHAR(255),
                vendor_customer  VARCHAR(255),
                start_date       DATE,
                expiry_date      DATE,
                amount           DECIMAL(15,2),
                currency         CHAR(3),
                result_json      LONGTEXT NOT NULL,
                created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            ) CHARACTER SET utf8mb4
            """
        )


def _norm(text: Optional[str]) -> str:
    """Ignore case, spacing and punctuation when comparing."""
    text = unicodedata.normalize("NFKC", text or "").casefold()
    text = text.replace("(private)", "(pvt)").replace("limited", "ltd")
    return "".join(ch for ch in text if ch.isalnum())


def build_business_key(number, vendor, title, start, expiry) -> Optional[str]:
    """
    Title is part of the key so an amendment quoting the original agreement
    number is not treated as a duplicate of the original.
    Returns None when there is too little information to compare safely.
    """
    number, vendor, title = _norm(number), _norm(vendor), _norm(title)
    if number and vendor and title:
        parts = ["num", number, vendor, title]
    elif vendor and title and start:
        parts = ["nonum", vendor, title, start, expiry or ""]
    else:
        return None
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def save_agreement(file_sha256: str, result: Dict[str, Any]) -> Dict[str, Any]:
    """Returns {"status": "saved" | "duplicate" | "skipped", ...}."""
    if not result["document_classification"]["is_agreement"]:
        return {"status": "skipped", "reason": "not_an_agreement"}

    fields = result["fields"]
    get = lambda name: fields[name]["value"]
    money = get("value") or {}
    key = build_business_key(
        get("agreement_number"), get("vendor_customer"), get("title"),
        get("start_date"), get("expiry_date"),
    )

    # The UNIQUE constraints block duplicates, even with concurrent requests
    try:
        with cursor() as cur:
            cur.execute(
                """
                INSERT INTO agreements (
                    file_sha256, business_key, agreement_number, title, vendor_customer,
                    start_date, expiry_date, amount, currency, result_json
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    file_sha256, key, get("agreement_number"), get("title"),
                    get("vendor_customer"), get("start_date"), get("expiry_date"),
                    money.get("amount"), money.get("currency"), json.dumps(result),
                ),
            )
            return {"status": "saved", "id": cur.lastrowid}
    except pymysql.err.IntegrityError as exc:
        if exc.args[0] != 1062:  # 1062 = duplicate entry
            raise

    with cursor() as cur:
        cur.execute(
            "SELECT id, file_sha256 FROM agreements WHERE file_sha256 = %s OR business_key = %s",
            (file_sha256, key),
        )
        row = cur.fetchone()
    matched = "same_file" if row["file_sha256"] == file_sha256 else "same_agreement_details"
    return {"status": "duplicate", "id": row["id"], "matched_on": matched}


def list_agreements(limit: int = 100, offset: int = 0) -> List[Dict[str, Any]]:
    with cursor() as cur:
        cur.execute(
            """
            SELECT id, agreement_number, title, vendor_customer, start_date,
                   expiry_date, CAST(amount AS CHAR) AS amount, currency, created_at
            FROM agreements ORDER BY id DESC LIMIT %s OFFSET %s
            """,
            (limit, offset),
        )
        return list(cur.fetchall())
