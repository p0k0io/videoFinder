import hashlib
import os
import uuid
from pathlib import Path
from typing import Any

from fastapi import UploadFile

from app.core import config
from app.services.archives import ArchiveEntry, extract_archive
from app.services.catalog import CatalogStore
from app.services.errors import (
    DuplicateVideoError,
    InvalidVideoError,
)
from app.services.ingest import ingest_video
from app.services.partitions import PartitionStore

_ZIP_CHUNK_SIZE = 1024 * 1024


async def stage_archive_upload(upload: UploadFile) -> Path:
    config.ensure_directories()
    temp_path = config.TEMPORARY_DIR / f"bulk-{uuid.uuid4().hex}.bin"
    try:
        with open(temp_path, "wb") as output_file:
            while True:
                chunk = await upload.read(_ZIP_CHUNK_SIZE)
                if not chunk:
                    break
                output_file.write(chunk)
            output_file.flush()
            os.fsync(output_file.fileno())
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise
    return temp_path


def _original_filename(entry: ArchiveEntry) -> str:
    return Path(entry.filename.replace("\\", "/")).name or "video"


async def process_bulk_archive(
    archive_path: Path,
    extract_dir: Path,
    catalog: CatalogStore,
    partition_store: PartitionStore,
) -> dict[str, Any]:
    entries = extract_archive(archive_path, extract_dir)
    results: list[dict[str, Any]] = []
    for entry in entries:
        if entry.status is not None:
            results.append(
                {
                    "filename": entry.filename,
                    "status": entry.status,
                    "detail": entry.detail,
                }
            )
            continue
        if entry.path is None or not entry.path.is_file():
            results.append(
                {
                    "filename": entry.filename,
                    "status": "error",
                    "detail": "No se pudo extraer la entrada",
                }
            )
            continue
        try:
            with open(entry.path, "rb") as input_file:
                upload = UploadFile(
                    file=input_file,
                    filename=_original_filename(entry),
                    size=entry.size,
                )
                record = await ingest_video(
                    upload,
                    None,
                    catalog,
                    partition_store,
                )
            results.append(
                {
                    "filename": entry.filename,
                    "status": "processed",
                    "video_id": record["video_id"],
                    "sha256": record["sha256"],
                }
            )
        except DuplicateVideoError as exc:
            results.append(
                {
                    "filename": entry.filename,
                    "status": "duplicate",
                    "existing_video_id": exc.video_id,
                    "sha256": exc.sha256,
                    "detail": "El vídeo ya existe",
                }
            )
        except Exception as exc:
            results.append(
                {
                    "filename": entry.filename,
                    "status": "error",
                    "detail": str(exc),
                }
            )

    return {
        "total_files": len(results),
        "processed": sum(1 for item in results if item["status"] == "processed"),
        "duplicates": sum(1 for item in results if item["status"] == "duplicate"),
        "errors": sum(1 for item in results if item["status"] == "error"),
        "skipped": sum(1 for item in results if item["status"] == "skipped"),
        "results": results,
    }


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as input_file:
        while True:
            chunk = input_file.read(_ZIP_CHUNK_SIZE)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


async def scan_bulk_archive(
    archive_path: Path,
    extract_dir: Path,
    catalog: CatalogStore,
    partition_store: PartitionStore,
) -> dict[str, Any]:
    from app.api.search import run_search_path

    entries = extract_archive(archive_path, extract_dir)
    results: list[dict[str, Any]] = []
    for entry in entries:
        if entry.status is not None:
            results.append(
                {
                    "filename": entry.filename,
                    "status": entry.status,
                    "detail": entry.detail,
                }
            )
            continue
        if entry.path is None or not entry.path.is_file():
            results.append(
                {
                    "filename": entry.filename,
                    "status": "error",
                    "detail": "No se pudo extraer la entrada",
                }
            )
            continue
        query_video_id = f"query_{uuid.uuid4().hex}"
        try:
            sha256 = _sha256_file(entry.path)
            matches = await run_search_path(
                entry.path,
                sha256=sha256,
                query_video_id=query_video_id,
                catalog=catalog,
                partition_store=partition_store,
            )
            results.append(
                {
                    "filename": entry.filename,
                    "status": "scanned",
                    "sha256": sha256,
                    "query_video_id": query_video_id,
                    "matches": [
                        match.model_dump(mode="json") for match in matches
                    ],
                }
            )
        except Exception as exc:
            results.append(
                {
                    "filename": entry.filename,
                    "status": "error",
                    "detail": str(exc),
                }
            )

    return {
        "total_files": len(results),
        "scanned": sum(1 for item in results if item["status"] == "scanned"),
        "matched": sum(
            1
            for item in results
            if item["status"] == "scanned" and item.get("matches")
        ),
        "exact_duplicates": sum(
            1
            for item in results
            if item["status"] == "scanned"
            and any(
                match.get("match_type") == "exact_duplicate"
                for match in item.get("matches", [])
            )
        ),
        "errors": sum(1 for item in results if item["status"] == "error"),
        "skipped": sum(1 for item in results if item["status"] == "skipped"),
        "results": results,
    }
