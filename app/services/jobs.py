import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core import config

_JOB_ID_PATTERN = re.compile(r"^job_[A-Za-z0-9_-]+$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _job_path(job_id: str) -> Path | None:
    if not _JOB_ID_PATTERN.match(job_id or ""):
        return None
    return config.JOBS_DIR / f"{job_id}.json"


def _write_job(job: dict[str, Any]) -> None:
    config.JOBS_DIR.mkdir(parents=True, exist_ok=True)
    path = _job_path(job["job_id"])
    if path is None:
        raise ValueError("job_id no válido")
    tmp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp_path, "w", encoding="utf-8") as output_file:
            json.dump(job, output_file, ensure_ascii=False, indent=2)
            output_file.write("\n")
            output_file.flush()
            os.fsync(output_file.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def create_job(
    job_type: str = "search",
    query_video_id: str | None = None,
) -> dict[str, Any]:
    now = _utc_now()
    job = {
        "job_id": f"job_{uuid.uuid4().hex}",
        "type": job_type,
        "status": "queued",
        "query_video_id": query_video_id,
        "created_at": now,
        "updated_at": now,
        "result": None,
        "error": None,
    }
    _write_job(job)
    return job


def get_job(job_id: str) -> dict[str, Any] | None:
    path = _job_path(job_id)
    if path is None or not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def update_job(job_id: str, **fields: Any) -> dict[str, Any]:
    job = get_job(job_id)
    if job is None:
        raise KeyError(f"No existe el job {job_id}")
    job.update(fields)
    job["updated_at"] = _utc_now()
    _write_job(job)
    return job


def count_jobs() -> int:
    if not config.JOBS_DIR.is_dir():
        return 0
    return sum(
        1
        for path in config.JOBS_DIR.glob("job_*.json")
        if path.is_file()
    )
