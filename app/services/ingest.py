import hashlib
import logging
import os
import uuid
from pathlib import Path
from typing import Any

from anyio import to_thread
from fastapi import UploadFile

from app.core import config
from app.services.base64_store import relative_path_for_catalog, save_video_base64
from app.services.catalog import CatalogStore
from app.services.errors import (
    DuplicateVideoError,
    FramesAlreadyExistError,
    InvalidVideoError,
    VideoTooLargeError,
)
from app.services.ffprobe import FFprobeError, probe_video
from app.services.fingerprints import (
    blockhash_fingerprint_path,
    fingerprint_manifest_path,
    generate_fingerprints,
    phash_fingerprint_path,
)
from app.services.frames import extract_frames, frames_directory
from app.services.indexing import update_indexes_after_append
from app.services.partitions import PartitionStore

CHUNK_SIZE = 1024 * 1024
logger = logging.getLogger(__name__)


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
    external_id: str | None,
    catalog: CatalogStore,
    partition_store: PartitionStore,
    profile: str | None = None,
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

        video_id = catalog.reserve_video_id()
        target_frames_dir = frames_directory(video_id)
        if target_frames_dir.exists():
            raise FramesAlreadyExistError(
                f"Ya existen fotogramas para el vídeo {video_id}"
            )

        try:
            await to_thread.run_sync(
                extract_frames,
                temp_path,
                video_id,
                profile or config.SAMPLING_INGEST_PROFILE,
            )
        except BaseException:
            if not target_frames_dir.exists():
                catalog.release_video_id(video_id)
            raise

        fingerprint_samples = await to_thread.run_sync(
            generate_fingerprints, video_id
        )
        partition_info = await to_thread.run_sync(
            partition_store.add_video, video_id, fingerprint_samples
        )
        try:
            await to_thread.run_sync(
                update_indexes_after_append,
                partition_store,
                partition_info,
                fingerprint_samples,
            )
        except Exception as exc:
            logger.warning(
                "No se pudieron actualizar los índices FAISS: %s", exc
            )

        base64_destination = await to_thread.run_sync(
            save_video_base64, video_id, temp_path
        )
        base64_path = relative_path_for_catalog(base64_destination)
        phash_file = phash_fingerprint_path(video_id)
        blockhash_file = blockhash_fingerprint_path(video_id)
        fingerprint_manifest_file = fingerprint_manifest_path(video_id)

        record_data: dict[str, Any] = {
            "external_id": cleaned_external_id,
            "original_filename": original_filename,
            "file_path": None,
            "base64_path": base64_path,
            "phash_path": relative_path_for_catalog(phash_file),
            "blockhash_path": relative_path_for_catalog(blockhash_file),
            "fingerprint_manifest_path": relative_path_for_catalog(
                fingerprint_manifest_file
            ),
            "fingerprint_profile": config.FINGERPRINT_PROFILE,
            "fingerprint_partition_id": partition_info["partition_id"],
            "fingerprint_record_start": partition_info["start_index"],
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
        return await to_thread.run_sync(catalog.add_video, record_data, video_id)
    finally:
        temp_path.unlink(missing_ok=True)
