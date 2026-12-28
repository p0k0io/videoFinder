from typing import Any

from app.core import config
from app.models.compare import CandidateResult, CompareResponse, CompareSegment
from app.models.search import SearchMatch


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _seconds_from_us(value: int | float) -> float:
    return round(float(value) / 1_000_000, 3)


def _distance_quality(
    phash_avg: float | None, blockhash_avg: float | None
) -> float:
    qualities: list[float] = []
    if phash_avg is not None:
        qualities.append(_clamp(1.0 - float(phash_avg) / config.PHASH_BITS))
    if blockhash_avg is not None:
        qualities.append(
            _clamp(1.0 - float(blockhash_avg) / config.BLOCKHASH_BITS)
        )
    if not qualities:
        return 0.0
    return sum(qualities) / len(qualities)


def _weighted_confidence(
    *,
    coverage_new: float,
    coverage_candidate: float,
    continuity: float,
    match_ratio: float,
    distance_quality: float,
) -> float:
    weights = (
        (config.SCORE_WEIGHT_COVERAGE_NEW, coverage_new),
        (config.SCORE_WEIGHT_COVERAGE_CANDIDATE, coverage_candidate),
        (config.SCORE_WEIGHT_CONTINUITY, continuity),
        (config.SCORE_WEIGHT_MATCH_RATIO, match_ratio),
        (config.SCORE_WEIGHT_DISTANCE_QUALITY, distance_quality),
    )
    total_weight = sum(weight for weight, _ in weights)
    if total_weight <= 0:
        return 0.0
    weighted = sum(weight * value for weight, value in weights)
    return round(_clamp(weighted / total_weight), 4)


def score_segment_metrics(
    segment: CompareSegment, query_frame_count: int
) -> dict[str, Any]:
    matched_frames = int(segment.matched_pairs)
    match_ratio = _clamp(matched_frames / max(1, int(query_frame_count)))
    sequence_us = max(0, int(segment.segment_duration_us))
    continuity = (
        1.0
        if matched_frames <= 1
        else _clamp(1.0 - int(segment.gaps) / max(1, matched_frames - 1))
    )
    new_duration = segment.new_duration_us or 0
    candidate_duration = segment.candidate_duration_us or 0
    coverage_new = (
        _clamp(sequence_us / new_duration) if new_duration > 0 else 0.0
    )
    candidate_span = max(
        0, int(segment.candidate_end_us) - int(segment.candidate_start_us)
    )
    coverage_candidate = (
        _clamp(candidate_span / candidate_duration)
        if candidate_duration > 0
        else 0.0
    )
    quality = _distance_quality(
        segment.distances.phash_avg, segment.distances.blockhash_avg
    )
    confidence = _weighted_confidence(
        coverage_new=coverage_new,
        coverage_candidate=coverage_candidate,
        continuity=continuity,
        match_ratio=match_ratio,
        distance_quality=quality,
    )
    return {
        "matched_frames": matched_frames,
        "match_ratio": round(match_ratio, 4),
        "average_hamming_distance": segment.average_hamming_distance,
        "sequence_length_seconds": _seconds_from_us(sequence_us),
        "continuity": round(continuity, 4),
        "coverage_new": round(coverage_new, 4),
        "coverage_candidate": round(coverage_candidate, 4),
        "phash_average_distance": segment.distances.phash_avg,
        "blockhash_average_distance": segment.distances.blockhash_avg,
        "confidence": confidence,
    }


def _no_segment_metrics(
    candidate: CandidateResult,
    *,
    query_frame_count: int,
    new_duration_us: int | None,
    candidate_durations_us: dict[str, int | None] | None,
) -> dict[str, Any]:
    matches = candidate.matches
    unique_query_frames = {match.query_frame_index for match in matches}
    matched_frames = len(unique_query_frames)
    match_ratio = _clamp(
        matched_frames / max(1, int(query_frame_count))
    )

    distances_by_frame: dict[int, dict[str, int]] = {}
    for match in matches:
        for algorithm, evidence in match.algorithms.items():
            distance = int(evidence.distance)
            frame_distances = distances_by_frame.setdefault(
                match.query_frame_index, {}
            )
            frame_distances[algorithm] = min(
                frame_distances.get(algorithm, distance), distance
            )

    all_distances = [
        distance
        for frame_distances in distances_by_frame.values()
        for distance in frame_distances.values()
    ]
    phash_distances = [
        distances["phash"]
        for distances in distances_by_frame.values()
        if "phash" in distances
    ]
    blockhash_distances = [
        distances["blockhash"]
        for distances in distances_by_frame.values()
        if "blockhash" in distances
    ]

    average = (
        round(sum(all_distances) / len(all_distances), 2)
        if all_distances
        else None
    )
    phash_avg = (
        round(sum(phash_distances) / len(phash_distances), 2)
        if phash_distances
        else None
    )
    blockhash_avg = (
        round(sum(blockhash_distances) / len(blockhash_distances), 2)
        if blockhash_distances
        else None
    )

    if matches:
        min_query_us = min(match.query_timestamp_us for match in matches)
        max_query_us = max(match.query_timestamp_us for match in matches)
        min_candidate_us = min(
            match.candidate_timestamp_us for match in matches
        )
        max_candidate_us = max(
            match.candidate_timestamp_us for match in matches
        )
    else:
        min_query_us = max_query_us = 0
        min_candidate_us = max_candidate_us = 0

    sequence_us = max(0, max_query_us - min_query_us)
    candidate_span = max(0, max_candidate_us - min_candidate_us)
    candidate_duration = (candidate_durations_us or {}).get(
        candidate.candidate_video_id
    )
    coverage_new = (
        _clamp(sequence_us / new_duration_us)
        if new_duration_us and new_duration_us > 0
        else 0.0
    )
    coverage_candidate = (
        _clamp(candidate_span / candidate_duration)
        if candidate_duration and candidate_duration > 0
        else 0.0
    )
    quality = _distance_quality(phash_avg, blockhash_avg)
    confidence = _weighted_confidence(
        coverage_new=coverage_new,
        coverage_candidate=coverage_candidate,
        continuity=0.0,
        match_ratio=match_ratio,
        distance_quality=quality,
    )
    return {
        "matched_frames": matched_frames,
        "match_ratio": round(match_ratio, 4),
        "average_hamming_distance": average,
        "sequence_length_seconds": _seconds_from_us(sequence_us),
        "continuity": 0.0,
        "coverage_new": round(coverage_new, 4),
        "coverage_candidate": round(coverage_candidate, 4),
        "phash_average_distance": phash_avg,
        "blockhash_average_distance": blockhash_avg,
        "confidence": confidence,
        "query_interval": [
            _seconds_from_us(min_query_us),
            _seconds_from_us(max_query_us),
        ],
        "matched_interval": [
            _seconds_from_us(min_candidate_us),
            _seconds_from_us(max_candidate_us),
        ],
    }


def score_candidate(
    candidate: CandidateResult,
    *,
    query_frame_count: int,
    new_duration_us: int | None = None,
    candidate_durations_us: dict[str, int | None] | None = None,
) -> SearchMatch:
    if candidate.segments:
        scored = [
            (segment, score_segment_metrics(segment, query_frame_count))
            for segment in candidate.segments
        ]
        best_segment, metrics = max(
            scored,
            key=lambda item: (
                item[1]["matched_frames"],
                item[1]["confidence"],
                item[1]["coverage_new"],
                item[1]["coverage_candidate"],
            ),
        )
        confidence = metrics["confidence"]
        has_algorithm_agreement = {"phash", "blockhash"}.issubset(
            best_segment.algorithms
        )
        if not has_algorithm_agreement and config.SCORE_INCLUDE_PROBABLE:
            match_type = "probable_match"
        elif not has_algorithm_agreement:
            match_type = "no_match"
        elif (
            best_segment.relation == "full"
            and confidence >= config.SCORE_CONFIDENCE_VISUAL_DUPLICATE_MIN
        ):
            match_type = "visual_duplicate"
        elif confidence >= config.SCORE_CONFIDENCE_PARTIAL_MIN:
            match_type = "partial_match"
        elif config.SCORE_INCLUDE_PROBABLE:
            match_type = "probable_match"
        else:
            match_type = "no_match"
        query_interval = [
            _seconds_from_us(best_segment.new_start_us),
            _seconds_from_us(best_segment.new_end_us),
        ]
        matched_interval = [
            _seconds_from_us(best_segment.candidate_start_us),
            _seconds_from_us(best_segment.candidate_end_us),
        ]
        metrics.pop("confidence", None)
        return SearchMatch(
            video_id=candidate.candidate_video_id,
            match_type=match_type,
            confidence=confidence,
            similarity_percentage=round(confidence * 100, 2),
            query_interval=query_interval,
            matched_interval=matched_interval,
            orientation_index=candidate.orientation_index,
            total_matches=candidate.total_matches,
            matched_pairs=best_segment.matched_pairs,
            evidence_pairs=candidate.evidence_pairs,
            **metrics,
        )

    metrics = _no_segment_metrics(
        candidate,
        query_frame_count=query_frame_count,
        new_duration_us=new_duration_us,
        candidate_durations_us=candidate_durations_us,
    )
    confidence = metrics.pop("confidence")
    query_interval = metrics.pop("query_interval")
    matched_interval = metrics.pop("matched_interval")
    match_type = (
        "probable_match" if config.SCORE_INCLUDE_PROBABLE else "no_match"
    )
    return SearchMatch(
        video_id=candidate.candidate_video_id,
        match_type=match_type,
        confidence=confidence,
        similarity_percentage=round(confidence * 100, 2),
        query_interval=query_interval,
        matched_interval=matched_interval,
        orientation_index=candidate.orientation_index,
        total_matches=candidate.total_matches,
        matched_pairs=0,
        evidence_pairs=candidate.evidence_pairs,
        **metrics,
    )


def score_candidates(
    compare_response: CompareResponse,
    candidate_durations_us: dict[str, int | None] | None = None,
) -> list[SearchMatch]:
    results: list[SearchMatch] = []
    for candidate in compare_response.candidates:
        match = score_candidate(
            candidate,
            query_frame_count=compare_response.query.frame_count,
            new_duration_us=compare_response.query.duration_us,
            candidate_durations_us=candidate_durations_us,
        )
        if match.match_type == "no_match" and config.SCORE_EXCLUDE_NO_MATCH:
            continue
        results.append(match)
    results.sort(
        key=lambda item: (
            0 if item.match_type == "exact_duplicate" else 1,
            -(item.matched_frames or 0),
            _normalized_distance(item),
            -item.confidence,
            item.video_id,
        )
    )
    return results


def _normalized_distance(match: SearchMatch) -> float:
    distances = []
    if match.phash_average_distance is not None:
        distances.append(match.phash_average_distance / config.PHASH_BITS)
    if match.blockhash_average_distance is not None:
        distances.append(
            match.blockhash_average_distance / config.BLOCKHASH_BITS
        )
    return sum(distances) / len(distances) if distances else 0.0


def build_exact_duplicate_match(
    video_id: str, duration_seconds: float | None
) -> SearchMatch:
    duration = round(float(duration_seconds or 0.0), 3)
    return SearchMatch(
        video_id=video_id,
        match_type="exact_duplicate",
        confidence=1.0,
        similarity_percentage=100.0,
        query_interval=[0.0, duration],
        matched_interval=[0.0, duration],
        matched_frames=None,
        match_ratio=1.0,
        average_hamming_distance=None,
        sequence_length_seconds=duration,
        continuity=1.0,
        coverage_new=1.0,
        coverage_candidate=1.0,
        phash_average_distance=None,
        blockhash_average_distance=None,
    )
