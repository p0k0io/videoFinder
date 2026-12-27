import json
import threading
from dataclasses import dataclass, field

from app.core import config
from app.services.errors import IndexingError
from app.services.fingerprints import FingerprintSample
from app.services.indexing import search_similar_many
from app.services.partitions import PartitionStore

_DURATION_CACHE_LOCK = threading.RLock()
_DURATION_CACHE_SIGNATURE: tuple[str, int, int, int] | None = None
_DURATION_CACHE: dict[str, int | None] = {}


@dataclass(frozen=True)
class RawMatch:
    query_frame_index: int
    query_timestamp_us: int
    candidate_video_id: str
    candidate_hash_id: int
    candidate_timestamp_us: int
    algorithm: str
    distance: int
    orientation_index: int = 0


@dataclass
class CandidateGroup:
    candidate_video_id: str
    phash_matches: int
    blockhash_matches: int
    total_matches: int
    matches: list[RawMatch] = field(default_factory=list)
    orientation_index: int = 0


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
        orientation_index: int,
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
                orientation_index=orientation_index,
            )
        )

    query_variants: list[tuple[FingerprintSample, int, int, bytes]] = []
    for sample in query_samples:
        variants = sample.orientation_hashes or (
            (sample.phash, sample.blockhash),
        )
        if len(variants) != 8 and sample.orientation_hashes:
            raise IndexingError("Se requieren ocho variantes de orientación")
        query_variants.extend(
            (sample, orientation, phash, blockhash)
            for orientation, (phash, blockhash) in enumerate(variants)
        )

    phash_results = search_similar_many(
        "phash",
        [variant[2] for variant in query_variants],
        k=effective_k_phash,
        max_distance=effective_dist_phash,
        partition_store=partition_store,
    )
    blockhash_results = search_similar_many(
        "blockhash",
        [variant[3] for variant in query_variants],
        k=effective_k_blockhash,
        max_distance=effective_dist_blockhash,
        partition_store=partition_store,
    )
    if len(phash_results) != len(query_variants) or len(blockhash_results) != len(
        query_variants
    ):
        raise IndexingError("FAISS devolvió un número inesperado de resultados")

    for (sample, orientation, _, _), phash_hits, blockhash_hits in zip(
        query_variants, phash_results, blockhash_results
    ):
        for hit in phash_hits:
            add_match(
                sample,
                orientation,
                hit.video_id,
                hit.hash_id,
                hit.timestamp_us,
                "phash",
                hit.distance,
            )
        for hit in blockhash_hits:
            add_match(
                sample,
                orientation,
                hit.video_id,
                hit.hash_id,
                hit.timestamp_us,
                "blockhash",
                hit.distance,
            )

    results: list[CandidateGroup] = []
    for group in grouped.values():
        orientation_matches: dict[int, list[RawMatch]] = {}
        for match in group.matches:
            orientation_matches.setdefault(match.orientation_index, []).append(
                match
            )
        selected_orientation = min(
            orientation_matches,
            key=lambda orientation: _orientation_rank(
                orientation_matches[orientation]
            ),
        )
        group.orientation_index = int(selected_orientation)
        group.matches = [
            match
            for match in group.matches
            if match.orientation_index == selected_orientation
        ]
        group.phash_matches = len(
            {
                match.query_frame_index
                for match in group.matches
                if match.algorithm == "phash"
            }
        )
        group.blockhash_matches = len(
            {
                match.query_frame_index
                for match in group.matches
                if match.algorithm == "blockhash"
            }
        )
        group.total_matches = len(
            {match.query_frame_index for match in group.matches}
        )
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
        key=lambda item: (
            -item.total_matches,
            _normalized_match_metrics(item.matches)[1],
            item.candidate_video_id,
        )
    )
    return results


def _orientation_rank(matches: list[RawMatch]) -> tuple[float, float, int]:
    support, average_distance = _normalized_match_metrics(matches)
    return (-float(support), average_distance, matches[0].orientation_index)


def _normalized_match_metrics(matches: list[RawMatch]) -> tuple[int, float]:
    per_frame: dict[int, dict[str, float]] = {}
    for match in matches:
        bit_count = 64 if match.algorithm == "phash" else 256
        distances = per_frame.setdefault(match.query_frame_index, {})
        normalized_distance = match.distance / bit_count
        distances[match.algorithm] = min(
            distances.get(match.algorithm, 1.0), normalized_distance
        )
    costs = [
        sum(algorithm_distances.values()) / len(algorithm_distances)
        for algorithm_distances in per_frame.values()
    ]
    average_cost = sum(costs) / len(costs) if costs else 1.0
    return len(per_frame), average_cost


def load_candidate_durations() -> dict[str, int | None]:
    global _DURATION_CACHE_SIGNATURE, _DURATION_CACHE
    catalog_path = config.VIDEOS_DIR / config.CATALOG_FILENAME
    try:
        stat = catalog_path.stat()
    except FileNotFoundError:
        signature = None
    else:
        signature = (
            str(catalog_path),
            stat.st_size,
            stat.st_mtime_ns,
            stat.st_ctime_ns,
        )

    with _DURATION_CACHE_LOCK:
        if signature is None:
            _DURATION_CACHE_SIGNATURE = None
            _DURATION_CACHE = {}
            return {}
        if signature == _DURATION_CACHE_SIGNATURE:
            return dict(_DURATION_CACHE)

        durations: dict[str, int | None] = {}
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
        _DURATION_CACHE_SIGNATURE = signature
        _DURATION_CACHE = durations
        return dict(durations)
