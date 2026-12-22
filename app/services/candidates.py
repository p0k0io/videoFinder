import json
from dataclasses import dataclass, field
from typing import Any

from app.core import config
from app.services.errors import IndexingError
from app.services.fingerprints import FingerprintSample
from app.services.indexing import search_similar
from app.services.partitions import PartitionStore


@dataclass(frozen=True)
class RawMatch:
    query_frame_index: int
    query_timestamp_us: int
    candidate_video_id: str
    candidate_hash_id: int
    candidate_timestamp_us: int
    algorithm: str
    distance: int


@dataclass
class CandidateGroup:
    candidate_video_id: str
    phash_matches: int
    blockhash_matches: int
    total_matches: int
    matches: list[RawMatch] = field(default_factory=list)


def _to_us(seconds: float) -> int:
    return int(round(float(seconds) * 1_000_000))


def find_candidates(
    query_samples: list[FingerprintSample],
    *,
    partition_store: PartitionStore | None = None,
    k_phash: int | None = None,
    k_blockhash: int | None = None,
    max_distance_phash: int | None = None,
    max_distance_blockhash: int | None = None,
    min_matches: int | None = None,
    exclude_video_id: str | None = None,
) -> list[CandidateGroup]:
    """Consulta ambos índices y agrupa coincidencias por vídeo candidato."""
    if not query_samples:
        return []

    effective_k_phash = int(
        config.CANDIDATE_K_PHASH if k_phash is None else k_phash
    )
    effective_k_blockhash = int(
        config.CANDIDATE_K_BLOCKHASH if k_blockhash is None else k_blockhash
    )
    effective_dist_phash = (
        config.CANDIDATE_MAX_DISTANCE_PHASH
        if max_distance_phash is None
        else max_distance_phash
    )
    effective_dist_blockhash = (
        config.CANDIDATE_MAX_DISTANCE_BLOCKHASH
        if max_distance_blockhash is None
        else max_distance_blockhash
    )
    effective_min_matches = int(
        config.CANDIDATE_MIN_MATCHES
        if min_matches is None
        else min_matches
    )
    if effective_k_phash <= 0 or effective_k_blockhash <= 0:
        raise IndexingError("k debe ser mayor que 0")

    grouped: dict[str, CandidateGroup] = {}

    def add_match(
        query_sample: FingerprintSample,
        candidate_video_id: str,
        candidate_hash_id: int,
        candidate_timestamp_us: int,
        algorithm: str,
        distance: int,
    ) -> None:
        if exclude_video_id is not None and candidate_video_id == exclude_video_id:
            return
        group = grouped.get(candidate_video_id)
        if group is None:
            group = CandidateGroup(
                candidate_video_id=candidate_video_id,
                phash_matches=0,
                blockhash_matches=0,
                total_matches=0,
            )
            grouped[candidate_video_id] = group
        group.matches.append(
            RawMatch(
                query_frame_index=query_sample.frame_index,
                query_timestamp_us=_to_us(query_sample.pts_seconds),
                candidate_video_id=candidate_video_id,
                candidate_hash_id=candidate_hash_id,
                candidate_timestamp_us=candidate_timestamp_us,
                algorithm=algorithm,
                distance=int(distance),
            )
        )

    for sample in query_samples:
        phash_hits = search_similar(
            "phash",
            sample.phash,
            k=effective_k_phash,
            max_distance=effective_dist_phash,
            partition_store=partition_store,
        )
        for hit in phash_hits:
            add_match(
                sample,
                hit.video_id,
                hit.hash_id,
                hit.timestamp_us,
                "phash",
                hit.distance,
            )

        blockhash_hits = search_similar(
            "blockhash",
            sample.blockhash,
            k=effective_k_blockhash,
            max_distance=effective_dist_blockhash,
            partition_store=partition_store,
        )
        for hit in blockhash_hits:
            add_match(
                sample,
                hit.video_id,
                hit.hash_id,
                hit.timestamp_us,
                "blockhash",
                hit.distance,
            )

    results: list[CandidateGroup] = []
    for group in grouped.values():
        group.phash_matches = sum(
            1 for match in group.matches if match.algorithm == "phash"
        )
        group.blockhash_matches = sum(
            1 for match in group.matches if match.algorithm == "blockhash"
        )
        group.total_matches = len(group.matches)
        if group.total_matches < effective_min_matches:
            continue
        group.matches.sort(
            key=lambda item: (
                item.query_timestamp_us,
                item.candidate_timestamp_us,
                item.algorithm,
                item.candidate_hash_id,
            )
        )
        results.append(group)

    results.sort(
        key=lambda item: (-item.total_matches, item.candidate_video_id)
    )
    return results


def load_candidate_durations() -> dict[str, int | None]:
    catalog_path = config.VIDEOS_DIR / config.CATALOG_FILENAME
    durations: dict[str, int | None] = {}
    if not catalog_path.is_file():
        return durations
    try:
        lines = catalog_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return durations
    for line in lines:
        if not line.strip():
            continue
        try:
            record = json.loads(line)
            video_id = record["video_id"]
            duration_seconds = record.get("duration_seconds")
            durations[str(video_id)] = (
                _to_us(duration_seconds)
                if duration_seconds is not None
                else None
            )
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            continue
    return durations
