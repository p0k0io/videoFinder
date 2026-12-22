import uuid
from pathlib import Path

from anyio import to_thread
from fastapi import APIRouter, File, HTTPException, UploadFile, status

from app.api.compare import compare_video_path
from app.core import config
from app.models.search import SearchMatch, SearchResponse
from app.services.candidates import load_candidate_durations
from app.services.catalog import CatalogStore, catalog_store
from app.services.errors import (
    FingerprintError,
    FrameExtractionError,
    FramesAlreadyExistError,
    IndexingError,
    InvalidVideoError,
    PartitionStoreError,
    UnsupportedMediaError,
    VideoTooLargeError,
)
from app.services.ingest import _write_temp_and_hash
from app.services.jobs import create_job, update_job
from app.services.partitions import PartitionStore
from app.services.scoring import (
    build_exact_duplicate_match,
    score_candidates,
)

router = APIRouter(tags=["search"])


async def run_search_path(
    video_path: Path,
    *,
    sha256: str,
    query_video_id: str,
    catalog: CatalogStore,
    partition_store: PartitionStore | None = None,
) -> list[SearchMatch]:
    existing = catalog.find_by_sha256(sha256)
    if existing is not None:
        return [
            build_exact_duplicate_match(
                existing["video_id"],
                existing.get("duration_seconds"),
            )
        ]

    compare_response = await compare_video_path(
        video_path,
        query_id=query_video_id,
        sha256=sha256,
        partition_store=partition_store,
    )
    durations = await to_thread.run_sync(load_candidate_durations)
    return score_candidates(compare_response, durations)


@router.post("/search", response_model=SearchResponse)
async def search_video(file: UploadFile = File(...)):
    query_video_id = f"query_{uuid.uuid4().hex}"
    job = create_job("search", query_video_id=query_video_id)
    job_id = job["job_id"]
    temp_path = None
    try:
        temp_path, sha256, _ = await _write_temp_and_hash(file)
        update_job(job_id, status="running")

        matches = await run_search_path(
            temp_path,
            sha256=sha256,
            query_video_id=query_video_id,
            catalog=catalog_store,
        )
        response = SearchResponse(
            job_id=job_id,
            query_video_id=query_video_id,
            status="completed",
            scoring_version=config.SCORE_VERSION,
            matches=matches,
        )

        update_job(
            job_id,
            status="completed",
            result=response.model_dump(mode="json"),
        )
        return response
    except Exception as exc:
        update_job(job_id, status="failed", error=str(exc))
        if isinstance(exc, InvalidVideoError):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
            ) from exc
        if isinstance(exc, VideoTooLargeError):
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=str(exc),
            ) from exc
        if isinstance(exc, UnsupportedMediaError):
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail=str(exc),
            ) from exc
        if isinstance(exc, FramesAlreadyExistError):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=str(exc)
            ) from exc
        if isinstance(
            exc,
            (
                FrameExtractionError,
                FingerprintError,
                IndexingError,
                PartitionStoreError,
            ),
        ):
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=str(exc),
            ) from exc
        raise
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
