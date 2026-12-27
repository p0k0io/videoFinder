import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core import config
from app.services.candidates import CandidateGroup


@dataclass(frozen=True)
class FusedMatch:
    query_frame_index: int
    query_timestamp_us: int
    candidate_hash_id: int
    candidate_timestamp_us: int
    algorithms: dict[str, int]

    @property
    def delta_us(self) -> int:
        return self.candidate_timestamp_us - self.query_timestamp_us


@dataclass
class VerifiedCandidate:
    candidate_video_id: str
    phash_matches: int
    blockhash_matches: int
    total_matches: int
    matches: list[FusedMatch] = field(default_factory=list)
    segments: list[dict[str, Any]] = field(default_factory=list)
    orientation_index: int = 0
    evidence_pairs: int = 0


def fuse_candidate_matches(
    candidate: CandidateGroup,
    *,
    max_evidence_per_query_frame: int | None = None,
) -> list[FusedMatch]:
    """Fusiona pHash y Blockhash por par (fotograma nuevo, hash candidato)."""
    cap = int(
        config.TEMPORAL_MAX_EVIDENCE_PER_QUERY_FRAME
        if max_evidence_per_query_frame is None
        else max_evidence_per_query_frame
    )
    if cap <= 0:
        raise ValueError("max_evidence_per_query_frame debe ser > 0")

    merged: dict[tuple[int, int], dict[str, Any]] = {}
    for raw in candidate.matches:
        key = (raw.query_frame_index, raw.candidate_hash_id)
        entry = merged.get(key)
        if entry is None:
            entry = {
                "query_timestamp_us": raw.query_timestamp_us,
                "candidate_timestamp_us": raw.candidate_timestamp_us,
                "algorithms": {},
            }
            merged[key] = entry
        algorithms: dict[str, int] = entry["algorithms"]
        previous = algorithms.get(raw.algorithm)
        if previous is None or raw.distance < previous:
            algorithms[raw.algorithm] = int(raw.distance)

    fused = [
        FusedMatch(
            query_frame_index=key[0],
            candidate_hash_id=key[1],
            query_timestamp_us=int(value["query_timestamp_us"]),
            candidate_timestamp_us=int(value["candidate_timestamp_us"]),
            algorithms=dict(value["algorithms"]),
        )
        for key, value in merged.items()
    ]

    by_query_timestamp: dict[int, list[FusedMatch]] = {}
    for match in fused:
        by_query_timestamp.setdefault(match.query_timestamp_us, []).append(match)

    limited: list[FusedMatch] = []
    for query_timestamp_us in sorted(by_query_timestamp):
        candidates = sorted(
            by_query_timestamp[query_timestamp_us],
            key=lambda item: (
                -len(item.algorithms),
                min(item.algorithms.values()),
                abs(item.delta_us),
                item.candidate_timestamp_us,
                item.candidate_hash_id,
            ),
        )
        limited.extend(candidates[:cap])

    limited.sort(
        key=lambda item: (
            item.query_timestamp_us,
            item.candidate_timestamp_us,
            item.candidate_hash_id,
        )
    )
    return limited


def _build_chains(
    evidences: list[FusedMatch],
    *,
    delta_tolerance_us: int,
    max_gap_us: int,
    min_matches: int,
) -> list[list[FusedMatch]]:
    if not evidences:
        return []
    grouped: dict[int, list[FusedMatch]] = {}
    for evidence in evidences:
        grouped.setdefault(evidence.query_timestamp_us, []).append(evidence)
    for timestamp in grouped:
        grouped[timestamp].sort(
            key=lambda item: (
                item.candidate_timestamp_us,
                item.candidate_hash_id,
            )
        )
    timestamps = sorted(grouped)

    candidate_chains: dict[tuple[tuple[int, int], ...], list[FusedMatch]] = {}
    for anchor_timestamp in timestamps:
        for anchor in grouped[anchor_timestamp]:
            chain = [anchor]
            deltas = [anchor.delta_us]
            last = anchor
            for query_timestamp_us in timestamps:
                if query_timestamp_us <= last.query_timestamp_us:
                    continue
                query_gap = query_timestamp_us - last.query_timestamp_us
                if query_gap > max_gap_us:
                    break
                reference_delta = statistics.median(deltas)
                feasible: list[FusedMatch] = []
                for evidence in grouped[query_timestamp_us]:
                    if evidence.candidate_timestamp_us <= last.candidate_timestamp_us:
                        continue
                    candidate_gap = (
                        evidence.candidate_timestamp_us
                        - last.candidate_timestamp_us
                    )
                    if candidate_gap > max_gap_us:
                        continue
                    if abs(evidence.delta_us - reference_delta) > delta_tolerance_us:
                        continue
                    feasible.append(evidence)
                if not feasible:
                    continue
                next_evidence = min(
                    feasible,
                    key=lambda item: (
                        abs(item.delta_us - reference_delta),
                        min(item.algorithms.values()),
                        item.candidate_timestamp_us,
                        item.candidate_hash_id,
                    ),
                )
                chain.append(next_evidence)
                deltas.append(next_evidence.delta_us)
                last = next_evidence
            if len(chain) >= min_matches:
                chain_key = tuple(
                    (item.query_frame_index, item.candidate_hash_id)
                    for item in chain
                )
                candidate_chains[chain_key] = chain

    ordered = sorted(
        candidate_chains.items(),
        key=lambda item: (-len(item[0]), item[0]),
    )
    kept: list[list[FusedMatch]] = []
    kept_key_sets: list[set[tuple[int, int]]] = []
    for chain_key, chain in ordered:
        key_set = set(chain_key)
        if any(key_set.issubset(existing) for existing in kept_key_sets):
            continue
        kept_key_sets.append(key_set)
        kept.append(chain)
    return kept


def classify_relation(
    *,
    new_start_us: int,
    new_end_us: int,
    candidate_start_us: int,
    candidate_end_us: int,
    new_duration_us: int | None,
    candidate_duration_us: int | None,
    margin_us: int,
) -> str:
    if new_duration_us is None or candidate_duration_us is None:
        return "partial"
    new_covered = (
        new_start_us <= margin_us
        and new_end_us >= new_duration_us - margin_us
    )
    candidate_covered = (
        candidate_start_us <= margin_us
        and candidate_end_us >= candidate_duration_us - margin_us
    )
    if new_covered and candidate_covered:
        return "full"
    if new_covered:
        return "contained"
    if candidate_covered:
        return "contains"
    return "partial"


def _expected_interval_us(profile: str | None = None) -> int:
    selected = profile or config.SAMPLING_DEFAULT_PROFILE
    rate_hz = config.SAMPLING_PROFILES[selected]
    return int(round(1_000_000 / rate_hz))


def _segment_from_chain(
    chain: list[FusedMatch],
    *,
    candidate_video_id: str,
    new_duration_us: int | None,
    candidate_duration_us: int | None,
    expected_interval_us: int,
    margin_us: int,
) -> dict[str, Any]:
    new_start_us = chain[0].query_timestamp_us
    new_end_us = chain[-1].query_timestamp_us
    candidate_start_us = chain[0].candidate_timestamp_us
    candidate_end_us = chain[-1].candidate_timestamp_us
    delta_us = int(round(statistics.median(item.delta_us for item in chain)))

    algorithms = [
        name
        for name in ("phash", "blockhash")
        if any(name in item.algorithms for item in chain)
    ]
    distances: dict[str, int | float | None] = {}
    all_distances: list[int] = []
    for algorithm in ("phash", "blockhash"):
        values = [
            item.algorithms[algorithm]
            for item in chain
            if algorithm in item.algorithms
        ]
        all_distances.extend(values)
        if values:
            distances[f"{algorithm}_min"] = min(values)
            distances[f"{algorithm}_avg"] = round(sum(values) / len(values), 2)
        else:
            distances[f"{algorithm}_min"] = None
            distances[f"{algorithm}_avg"] = None
    average_hamming_distance = (
        round(sum(all_distances) / len(all_distances), 2)
        if all_distances
        else None
    )

    gap_threshold_us = int(round(expected_interval_us * 1.5))
    gaps = 0
    for previous, current in zip(chain, chain[1:]):
        query_gap = current.query_timestamp_us - previous.query_timestamp_us
        candidate_gap = (
            current.candidate_timestamp_us - previous.candidate_timestamp_us
        )
        if max(query_gap, candidate_gap) > gap_threshold_us:
            gaps += 1

    relation = classify_relation(
        new_start_us=new_start_us,
        new_end_us=new_end_us,
        candidate_start_us=candidate_start_us,
        candidate_end_us=candidate_end_us,
        new_duration_us=new_duration_us,
        candidate_duration_us=candidate_duration_us,
        margin_us=margin_us,
    )
    return {
        "candidate_video_id": candidate_video_id,
        "new_start_us": new_start_us,
        "new_end_us": new_end_us,
        "candidate_start_us": candidate_start_us,
        "candidate_end_us": candidate_end_us,
        "delta_us": delta_us,
        "matched_pairs": len(chain),
        "gaps": gaps,
        "segment_duration_us": new_end_us - new_start_us,
        "new_duration_us": new_duration_us,
        "candidate_duration_us": candidate_duration_us,
        "algorithms": algorithms,
        "distances": distances,
        "average_hamming_distance": average_hamming_distance,
        "relation": relation,
    }


def verify_candidates(
    candidates: list[CandidateGroup],
    *,
    new_duration_us: int | None,
    candidate_durations_us: dict[str, int | None] | None = None,
    delta_tolerance_us: int | None = None,
    max_gap_us: int | None = None,
    min_matches: int | None = None,
    full_coverage_margin_us: int | None = None,
    expected_interval_us: int | None = None,
    max_evidence_per_query_frame: int | None = None,
) -> list[VerifiedCandidate]:
    tolerance = int(
        config.TEMPORAL_DELTA_TOLERANCE_US
        if delta_tolerance_us is None
        else delta_tolerance_us
    )
    gap_limit = int(
        config.TEMPORAL_MAX_GAP_US if max_gap_us is None else max_gap_us
    )
    minimum = int(
        config.TEMPORAL_MIN_MATCHES if min_matches is None else min_matches
    )
    margin = int(
        config.TEMPORAL_FULL_COVERAGE_MARGIN_US
        if full_coverage_margin_us is None
        else full_coverage_margin_us
    )
    interval_us = (
        _expected_interval_us()
        if expected_interval_us is None
        else int(expected_interval_us)
    )
    if tolerance < 0 or gap_limit <= 0 or minimum <= 0 or margin < 0:
        raise ValueError("Parámetros temporales inválidos")

    duration_map = candidate_durations_us or {}
    verified: list[VerifiedCandidate] = []
    for candidate in candidates:
        fused = fuse_candidate_matches(
            candidate,
            max_evidence_per_query_frame=max_evidence_per_query_frame,
        )
        chains = _build_chains(
            fused,
            delta_tolerance_us=tolerance,
            max_gap_us=gap_limit,
            min_matches=minimum,
        )
        candidate_duration = duration_map.get(candidate.candidate_video_id)
        segments = [
            _segment_from_chain(
                chain,
                candidate_video_id=candidate.candidate_video_id,
                new_duration_us=new_duration_us,
                candidate_duration_us=candidate_duration,
                expected_interval_us=interval_us,
                margin_us=margin,
            )
            for chain in chains
        ]
        segments.sort(
            key=lambda segment: (
                segment["new_start_us"],
                segment["candidate_start_us"],
            )
        )
        verified.append(
            VerifiedCandidate(
                candidate_video_id=candidate.candidate_video_id,
                phash_matches=sum(
                    1 for match in fused if "phash" in match.algorithms
                ),
                blockhash_matches=sum(
                    1 for match in fused if "blockhash" in match.algorithms
                ),
                total_matches=len(
                    {match.query_frame_index for match in fused}
                ),
                matches=fused,
                segments=segments,
                orientation_index=candidate.orientation_index,
                evidence_pairs=len(fused),
            )
        )
    return verified


def verify_second_pass(
    *,
    candidate_video_id: str,
    segment: dict[str, Any],
    query_video_path: Path | None = None,
    candidate_video_path: Path | None = None,
    dense_profile: str = "high",
) -> dict[str, Any]:
    """Interfaz preparada para la verificación densa a 2/4 Hz (no implementada aún)."""
    raise NotImplementedError(
        "La verificación de segunda pasada se implementará en una fase posterior"
    )
