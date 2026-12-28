import time
import uuid
from pathlib import Path

from anyio import to_thread
from fastapi import APIRouter, File, HTTPException, Query, UploadFile, status

from app.api.compare import _record_timing, compare_video_path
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
    timings: dict[str, float] | None = None,
) -> list[SearchMatch]:
    request_timings = timings if timings is not None else {}
    started_at = time.perf_counter()
    existing = catalog.find_by_sha256(sha256)
    _record_timing(request_timings, "metadata", started_at)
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
        timings=request_timings,
    )
    started_at = time.perf_counter()
    durations = await to_thread.run_sync(load_candidate_durations)
    _record_timing(request_timings, "metadata", started_at)
    started_at = time.perf_counter()
    matches = score_candidates(compare_response, durations)
    _record_timing(request_timings, "scoring", started_at)
    return matches


@router.post("/search", response_model=SearchResponse)
async def search_video(
    file: UploadFile = File(...),
    top_k: int = Query(default=5, ge=1, le=100),
):
    query_video_id = f"query_{uuid.uuid4().hex}"
    job = create_job("search", query_video_id=query_video_id)
    job_id = job["job_id"]
    temp_path = None
    try:
        timings: dict[str, float] = {}
        started_at = time.perf_counter()
        temp_path, sha256, _ = await _write_temp_and_hash(file)
        _record_timing(timings, "upload", started_at)
        update_job(job_id, status="running")

        matches = await run_search_path(
            temp_path,
            sha256=sha256,
            query_video_id=query_video_id,
            catalog=catalog_store,
            timings=timings,
        )
        matches.sort(
            key=lambda match: (
                -match.similarity_percentage,
                -(match.matched_frames or 0),
                match.video_id,
            )
        )
        matches = matches[:top_k]
        response = SearchResponse(
            job_id=job_id,
            query_video_id=query_video_id,
            status="completed",
            scoring_version=config.SCORE_VERSION,
            matches=matches,
            timings_ms=dict(timings),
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
