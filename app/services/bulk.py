import os
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from fastapi import UploadFile

from app.core import config
from app.services.catalog import CatalogStore
from app.services.errors import (
    DuplicateVideoError,
    InvalidVideoError,
)
from app.services.ingest import ingest_video
from app.services.partitions import PartitionStore

_ZIP_CHUNK_SIZE = 1024 * 1024
_IGNORED_FILENAMES = {".DS_Store", "Thumbs.db"}


async def stage_zip_upload(upload: UploadFile) -> Path:
    config.ensure_directories()
    temp_path = config.TEMPORARY_DIR / f"bulk-{uuid.uuid4().hex}.zip"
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


def _entry_is_ignored_metadata(filename: str) -> bool:
    normalized = filename.replace("\\", "/")
    parts = normalized.split("/")
    basename = parts[-1]
    return (
        "__MACOSX" in parts
        or basename in _IGNORED_FILENAMES
        or basename.startswith("._")
    )


def _entry_is_safe(filename: str) -> bool:
    normalized = filename.replace("\\", "/")
    if normalized.startswith("/"):
        return False
    if len(normalized) >= 2 and normalized[1] == ":":
        return False
    path = PurePosixPath(normalized)
    if path.is_absolute():
        return False
    return ".." not in path.parts


async def process_bulk_zip(
    zip_path: Path,
    catalog: CatalogStore,
    partition_store: PartitionStore,
) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    try:
        archive = zipfile.ZipFile(zip_path, "r")
    except zipfile.BadZipFile as exc:
        raise InvalidVideoError("El archivo no es un ZIP válido") from exc

    with archive:
        for info in archive.infolist():
            if info.is_dir():
                continue

            filename = info.filename
            if _entry_is_ignored_metadata(filename):
                results.append(
                    {
                        "filename": filename,
                        "status": "skipped",
                        "detail": "Archivo de metadatos ignorado",
                    }
                )
                continue

            if not _entry_is_safe(filename):
                results.append(
                    {
                        "filename": filename,
                        "status": "error",
                        "detail": "Ruta de entrada no segura",
                    }
                )
                continue

            if info.flag_bits & 0x1:
                results.append(
                    {
                        "filename": filename,
                        "status": "error",
                        "detail": "Entrada ZIP cifrada no soportada",
                    }
                )
                continue

            original_name = PurePosixPath(filename.replace("\\", "/")).name
            try:
                with archive.open(info) as entry_file:
                    upload = UploadFile(
                        file=entry_file,
                        filename=original_name or "video",
                        size=info.file_size,
                    )
                    record = await ingest_video(
                        upload,
                        None,
                        catalog,
                        partition_store,
                    )
                results.append(
                    {
                        "filename": filename,
                        "status": "processed",
                        "video_id": record["video_id"],
                        "sha256": record["sha256"],
                    }
                )
            except DuplicateVideoError as exc:
                results.append(
                    {
                        "filename": filename,
                        "status": "duplicate",
                        "existing_video_id": exc.video_id,
                        "sha256": exc.sha256,
                        "detail": "El vídeo ya existe",
                    }
                )
            except Exception as exc:
                results.append(
                    {
                        "filename": filename,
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
