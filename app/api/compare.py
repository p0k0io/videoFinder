import hashlib
import shutil
import time
import uuid
from functools import partial
from pathlib import Path

from anyio import to_thread
from fastapi import APIRouter, File, HTTPException, UploadFile, status

from app.core import config
from app.models.compare import (
    AlgorithmDistance,
    CandidateResult,
    CompareMatch,
    CompareResponse,
    CompareSegment,
    QueryInfo,
)
from app.services.candidates import find_candidates, load_candidate_durations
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
from app.services.ffprobe import FFprobeError, probe_video
from app.services.fingerprints import compute_fingerprints_for_video
from app.services.frames import extract_frames, frames_directory
from app.services.ingest import _write_temp_and_hash
from app.services.partitions import PartitionStore, get_partition_store
from app.services.temporal import verify_candidates

router = APIRouter(tags=["videos"])


def _record_timing(
    timings: dict[str, float], phase: str, started_at: float
) -> None:
    elapsed_ms = (time.perf_counter() - started_at) * 1000.0
    timings[phase] = round(timings.get(phase, 0.0) + elapsed_ms, 3)


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with open(path, "rb") as source:
        while True:
            chunk = source.read(1024 * 1024)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest()


async def compare_video_path(
    video_path: Path,
    *,
    query_id: str | None = None,
    sha256: str | None = None,
    k_phash: int | None = None,
    k_blockhash: int | None = None,
    max_distance_phash: int | None = None,
    max_distance_blockhash: int | None = None,
    partition_store: PartitionStore | None = None,
    timings: dict[str, float] | None = None,
) -> CompareResponse:
    config.ensure_directories()
    query_id = query_id or f"query_{uuid.uuid4().hex}"
    source_path = Path(video_path)
    request_timings = timings if timings is not None else {}
    try:
        started_at = time.perf_counter()
        try:
            metadata = await to_thread.run_sync(probe_video, source_path)
        except FFprobeError as exc:
            raise InvalidVideoError(str(exc)) from exc
        finally:
            _record_timing(request_timings, "ffprobe", started_at)

        started_at = time.perf_counter()
        await to_thread.run_sync(extract_frames, source_path, query_id, None)
        _record_timing(request_timings, "ffmpeg", started_at)

        started_at = time.perf_counter()
        query_samples = await to_thread.run_sync(
            compute_fingerprints_for_video, query_id
        )
        _record_timing(request_timings, "fingerprints", started_at)

        if sha256 is None:
            started_at = time.perf_counter()
            sha256 = await to_thread.run_sync(_sha256_file, source_path)
            _record_timing(request_timings, "upload", started_at)

        started_at = time.perf_counter()
        store = partition_store or get_partition_store()
        candidates = await to_thread.run_sync(
            partial(
                find_candidates,
                query_samples,
                partition_store=store,
                k_phash=k_phash,
                k_blockhash=k_blockhash,
                max_distance_phash=max_distance_phash,
                max_distance_blockhash=max_distance_blockhash,
            )
        )
        _record_timing(request_timings, "faiss", started_at)

        started_at = time.perf_counter()
        durations = await to_thread.run_sync(load_candidate_durations)
        _record_timing(request_timings, "metadata", started_at)

        started_at = time.perf_counter()
        new_duration_us = int(round(metadata.duration_seconds * 1_000_000))
        verified = await to_thread.run_sync(
            partial(
                verify_candidates,
                candidates,
                new_duration_us=new_duration_us,
                candidate_durations_us=durations,
            )
        )
        _record_timing(request_timings, "temporal", started_at)

        candidate_results: list[CandidateResult] = []
        for candidate in verified:
            matches = [
                CompareMatch(
                    query_frame_index=match.query_frame_index,
                    query_timestamp_us=match.query_timestamp_us,
                    candidate_hash_id=match.candidate_hash_id,
                    candidate_timestamp_us=match.candidate_timestamp_us,
                    algorithms={
                        name: AlgorithmDistance(distance=distance)
                        for name, distance in match.algorithms.items()
                    },
                )
                for match in candidate.matches
            ]
            segments = [
                CompareSegment(**segment) for segment in candidate.segments
            ]
            candidate_results.append(
                CandidateResult(
                    candidate_video_id=candidate.candidate_video_id,
                    phash_matches=candidate.phash_matches,
                    blockhash_matches=candidate.blockhash_matches,
                    total_matches=candidate.total_matches,
                    matches=matches,
                    segments=segments,
                    orientation_index=candidate.orientation_index,
                    evidence_pairs=candidate.evidence_pairs,
                )
            )
        return CompareResponse(
            query=QueryInfo(
                sha256=sha256,
                duration_us=new_duration_us,
                frame_count=len(query_samples),
            ),
            candidates=candidate_results,
            timings_ms=dict(request_timings),
        )
    finally:
        shutil.rmtree(frames_directory(query_id), ignore_errors=True)


@router.post("/compare", response_model=CompareResponse)
async def compare_video(file: UploadFile = File(...)):
    query_id = f"query_{uuid.uuid4().hex}"
    temp_path: Path | None = None
    try:
        timings: dict[str, float] = {}
        started_at = time.perf_counter()
        temp_path, sha256, _ = await _write_temp_and_hash(file)
        _record_timing(timings, "upload", started_at)
        return await compare_video_path(
            temp_path,
            query_id=query_id,
            sha256=sha256,
            timings=timings,
        )
    except InvalidVideoError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except VideoTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=str(exc)
        ) from exc
    except UnsupportedMediaError as exc:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc)
        ) from exc
    except FramesAlreadyExistError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except (
        FrameExtractionError,
        FingerprintError,
        IndexingError,
        PartitionStoreError,
    ) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
