import json
import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter

from app.core import config
from app.models.stats import StatsResponse
from app.services.jobs import count_jobs

router = APIRouter(tags=["stats"])


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _directory_size(path: Path) -> int:
    if not path.is_dir():
        return 0
    total = 0
    for root, _, files in os.walk(path):
        for filename in files:
            file_path = Path(root) / filename
            try:
                total += file_path.stat().st_size
            except OSError:
                continue
    return total


def _count_catalog_videos() -> int:
    catalog_path = config.VIDEOS_DIR / config.CATALOG_FILENAME
    if not catalog_path.is_file():
        return 0
    count = 0
    try:
        lines = catalog_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    for line in lines:
        if not line.strip():
            continue
        try:
            json.loads(line)
            count += 1
        except json.JSONDecodeError:
            continue
    return count


@router.get("/stats", response_model=StatsResponse)
def get_stats():
    partitions_manifest = _read_json(
        config.INDEXES_DIR / config.PARTITION_INDEX_FILENAME
    )
    entries = (
        partitions_manifest.get("partitions", [])
        if partitions_manifest
        else []
    )
    index_manifest = _read_json(
        config.INDEXES_DIR / config.INDEX_MANIFEST_FILENAME
    )

    phash_entries = 0
    blockhash_entries = 0
    index_type = None
    index_revision = None
    if index_manifest:
        index_type = index_manifest.get("index_type")
        index_revision = index_manifest.get("partitions_revision")
        phash_info = index_manifest.get("phash") or {}
        blockhash_info = index_manifest.get("blockhash") or {}
        phash_entries = int(phash_info.get("entries", 0) or 0)
        blockhash_entries = int(blockhash_info.get("entries", 0) or 0)

    storage_bytes = {
        "base64": _directory_size(config.VIDEOS_DIR / "base64"),
        "fingerprints": _directory_size(config.FINGERPRINTS_DIR),
        "partitions": _directory_size(config.PARTITIONS_DIR),
        "indexes": _directory_size(config.INDEXES_DIR),
        "manifests": _directory_size(config.MANIFESTS_DIR),
        "jobs": _directory_size(config.JOBS_DIR),
    }

    return StatsResponse(
        videos_total=_count_catalog_videos(),
        phash_entries=phash_entries,
        blockhash_entries=blockhash_entries,
        partitions_total=len(entries),
        partitions_open=sum(
            1 for entry in entries if entry.get("status") == "open"
        ),
        partitions_sealed=sum(
            1 for entry in entries if entry.get("status") == "sealed"
        ),
        partition_records=sum(
            int(entry.get("record_count", 0) or 0) for entry in entries
        ),
        index_type=index_type,
        index_partitions_revision=index_revision,
        jobs_total=count_jobs(),
        scoring_version=config.SCORE_VERSION,
        storage_bytes=storage_bytes,
    )
