import hashlib
import os
import uuid
from pathlib import Path
from typing import Any

from anyio import to_thread
from fastapi import UploadFile

from app.core import config
from app.services.catalog import CatalogStore
from app.services.errors import (
    DuplicateVideoError,
    InvalidVideoError,
    VideoTooLargeError,
)
from app.services.ffprobe import FFprobeError, probe_video

CHUNK_SIZE = 1024 * 1024


# def save_original_video(video_id: str, source_path: Path, extension: str) -> Path:
#     """Guarda el vídeo original validado en data/videos/{video_id}.{extension}."""
#     config.ensure_directories()
#     destination = config.VIDEOS_DIR / f"{video_id}.{extension}"
#     source_path.replace(destination)
#     return destination


async def _write_temp_and_hash(upload: UploadFile) -> tuple[Path, str, int]:
    config.ensure_directories()
    temp_path = config.TEMPORARY_DIR / f"upload-{uuid.uuid4().hex}.part"
    hasher = hashlib.sha256()
    file_size = 0

    try:
        with open(temp_path, "wb") as temp_file:
            while True:
                chunk = await upload.read(CHUNK_SIZE)
                if not chunk:
                    break
                file_size += len(chunk)
                if config.MAX_FILE_SIZE_BYTES > 0 and file_size > config.MAX_FILE_SIZE_BYTES:
                    raise VideoTooLargeError(
                        f"El archivo supera el tamaño máximo de {config.MAX_FILE_SIZE_BYTES} bytes"
                    )
                hasher.update(chunk)
                temp_file.write(chunk)
            temp_file.flush()
            os.fsync(temp_file.fileno())
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise

    if file_size == 0:
        temp_path.unlink(missing_ok=True)
        raise InvalidVideoError("El archivo está vacío")

    return temp_path, hasher.hexdigest(), file_size


async def ingest_video(
    upload: UploadFile,
    external_id: str ,
    catalog: CatalogStore,
) -> dict[str, Any]:
    temp_path, sha256, file_size = await _write_temp_and_hash(upload)

    try:
        existing = catalog.find_by_sha256(sha256)
        if existing is not None:
            raise DuplicateVideoError(existing["video_id"], sha256)

        try:
            metadata = await to_thread.run_sync(probe_video, temp_path)
        except FFprobeError as exc:
            raise InvalidVideoError(str(exc)) from exc

        cleaned_external_id = (
            external_id.strip() if external_id and external_id.strip() else None
        )
        original_filename = (
            Path(upload.filename).name if upload.filename else None
        )

        # Si en el futuro se guarda el original, llamar aquí a:
        # record_path = save_original_video(video_id, temp_path, extension)
        record_data: dict[str, Any] = {
            "external_id": cleaned_external_id,
            "original_filename": original_filename,
            "file_path": None,
            "file_size": file_size,
            "sha256": sha256,
            "container": metadata.container,
            "codec": metadata.codec,
            "duration_seconds": metadata.duration_seconds,
            "width": metadata.width,
            "height": metadata.height,
            "original_fps": metadata.original_fps,
            "fps_mode": metadata.fps_mode,
        }
        return await to_thread.run_sync(catalog.add_video, record_data)
    finally:
        temp_path.unlink(missing_ok=True)
