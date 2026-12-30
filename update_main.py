"""Run once, in the same folder as main.py:  python update_main.py"""
import re
import shutil
from pathlib import Path

path = Path("main.py")
s = path.read_text(encoding="utf-8")

if "from job_store import" in s:
    raise SystemExit("main.py is already updated.")


def sub(pattern, new):
    global s
    s, count = re.subn(pattern, lambda m: new, s, flags=re.DOTALL)
    if count != 1:
        raise SystemExit(f"Nothing changed. Could not find: {pattern}")


sub(r"import sqlite3\n", "")
sub(r'DB_PATH = os\.getenv\("DB_PATH"[^\n]*\n', "")

# Remove the SQLite job store section
sub(r"# =+\n# PERSISTENT SQLITE JOB STORE.*?(?=# =+\n# DOCUMENT PARSING)", "")

sub(r"from pypdf\.errors import FileNotDecryptedError, PdfReadError\n",
    """from pypdf.errors import FileNotDecryptedError, PdfReadError

from job_store import (
    init_db, db_get_by_idempotency, db_get_by_reference, db_insert_job,
    db_fetch_next_queued_job, db_mark_completed, db_mark_failed,
    db_delete_job, db_get_health_metrics, db_cleanup_expired_jobs,
)
from agreement_store import init_agreements_db, list_agreements, save_agreement
""")

sub(r"    init_db\(\)\n", "    init_db()\n    init_agreements_db()\n")

sub(r" {16}db_mark_completed\(ref, result_dict\)\n",
    """                outcome = save_agreement(job["file_sha256"], result_dict)
                logger.info("Storage reference=%s status=%s", ref, outcome["status"])
                db_mark_completed(ref, result_dict)
""")

sub(r"async def extract_agreement_sync\(file: UploadFile = File\(\.\.\.\)\):",
    """async def extract_agreement_sync(
    file: UploadFile = File(...),
    _api_key: str = Depends(verify_api_key),
):""")

sub(r"        return result\n(?=    except DocumentParseError)",
    """        result["storage"] = save_agreement(hashlib.sha256(file_bytes).hexdigest(), result)
        return result
""")

sub(r'@app\.get\("/v1/health"',
    '''@app.get("/v1/agreements", tags=["Saved Agreements"])
async def get_agreements(limit: int = 100, offset: int = 0, _api_key: str = Depends(verify_api_key)):
    return {"agreements": list_agreements(max(1, min(limit, 500)), max(0, offset))}


@app.get("/v1/health"''')

shutil.copy("main.py", "main_backup.py")
path.write_text(s, encoding="utf-8")
print("main.py updated. The old version is saved as main_backup.py.")