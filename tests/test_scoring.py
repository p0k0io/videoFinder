import pytest

from app.core import config
from app.models.compare import (
    AlgorithmDistance,
    CandidateResult,
    CompareMatch,
    CompareResponse,
    CompareSegment,
    QueryInfo,
    SegmentDistances,
)
from app.services.scoring import (
    build_exact_duplicate_match,
    score_candidate,
    score_candidates,
    score_segment_metrics,
)


def _segment(
    *,
    relation: str = "full",
    matched_pairs: int = 4,
    gaps: int = 0,
    new_start_us: int = 0,
    new_end_us: int = 3_000_000,
    candidate_start_us: int = 0,
    candidate_end_us: int = 3_000_000,
    new_duration_us: int = 4_000_000,
    candidate_duration_us: int = 4_000_000,
) -> CompareSegment:
    return CompareSegment(
        candidate_video_id="vid_000001",
        new_start_us=new_start_us,
        new_end_us=new_end_us,
        candidate_start_us=candidate_start_us,
        candidate_end_us=candidate_end_us,
        delta_us=0,
        matched_pairs=matched_pairs,
        gaps=gaps,
        segment_duration_us=new_end_us - new_start_us,
        new_duration_us=new_duration_us,
        candidate_duration_us=candidate_duration_us,
        algorithms=["phash", "blockhash"],
        distances=SegmentDistances(
            phash_min=1,
            phash_avg=2.0,
            blockhash_min=2,
            blockhash_avg=4.0,
        ),
        average_hamming_distance=3.0,
        relation=relation,
    )


def _candidate(
    segments: list[CompareSegment],
    matches: list[CompareMatch] | None = None,
    video_id: str = "vid_000001",
) -> CandidateResult:
    return CandidateResult(
        candidate_video_id=video_id,
        phash_matches=4,
        blockhash_matches=4,
        total_matches=max(len(matches or []), 4),
        matches=matches or [],
        segments=segments,
    )


def test_segment_metrics_and_visual_duplicate():
    segment = _segment()
    metrics = score_segment_metrics(segment, query_frame_count=4)
    assert metrics["matched_frames"] == 4
    assert metrics["match_ratio"] == 1.0
    assert metrics["average_hamming_distance"] == 3.0
    assert metrics["sequence_length_seconds"] == 3.0
    assert metrics["continuity"] == 1.0
    assert metrics["coverage_new"] == 0.75
    assert metrics["coverage_candidate"] == 0.75
    assert metrics["confidence"] == pytest.approx(0.8602, abs=0.001)

    match = score_candidate(
        _candidate([segment]),
        query_frame_count=4,
        new_duration_us=4_000_000,
        candidate_durations_us={"vid_000001": 4_000_000},
    )
    assert match.match_type == "visual_duplicate"
    assert match.confidence == pytest.approx(0.8602, abs=0.001)
    assert match.query_interval == [0.0, 3.0]
    assert match.matched_interval == [0.0, 3.0]
    assert match.coverage_new == 0.75
    assert match.coverage_candidate == 0.75


def test_partial_match_classification():
    segment = _segment(
        relation="partial",
        matched_pairs=7,
        new_start_us=0,
        new_end_us=6_000_000,
        candidate_start_us=10_000_000,
        candidate_end_us=16_000_000,
        new_duration_us=10_000_000,
        candidate_duration_us=20_000_000,
    )
    match = score_candidate(
        _candidate([segment]),
        query_frame_count=10,
        new_duration_us=10_000_000,
    )
    assert match.match_type == "partial_match"
    assert 0.50 <= match.confidence < 0.85
    assert match.query_interval == [0.0, 6.0]
    assert match.matched_interval == [10.0, 16.0]


def test_probable_match_below_partial_threshold():
    segment = _segment(
        matched_pairs=3,
        new_start_us=0,
        new_end_us=2_000_000,
        candidate_start_us=0,
        candidate_end_us=2_000_000,
        new_duration_us=100_000_000,
        candidate_duration_us=100_000_000,
    )
    match = score_candidate(
        _candidate([segment]),
        query_frame_count=100,
        new_duration_us=100_000_000,
    )
    assert match.match_type == "probable_match"
    assert match.confidence < config.SCORE_CONFIDENCE_PARTIAL_MIN


def test_candidate_without_segment_is_probable():
    matches = [
        CompareMatch(
            query_frame_index=index,
            query_timestamp_us=index * 1_000_000,
            candidate_hash_id=100 + index,
            candidate_timestamp_us=index * 3_000_000,
            algorithms={
                "phash": AlgorithmDistance(distance=2),
                "blockhash": AlgorithmDistance(distance=5),
            },
        )
        for index in range(3)
    ]
    candidate = _candidate([], matches=matches)
    match = score_candidate(
        candidate,
        query_frame_count=10,
        new_duration_us=10_000_000,
        candidate_durations_us={"vid_000001": 20_000_000},
    )
    assert match.match_type == "probable_match"
    assert match.matched_frames == 3
    assert match.match_ratio == 0.3
    assert match.continuity == 0.0
    assert match.average_hamming_distance == 3.5
    assert match.query_interval == [0.0, 2.0]
    assert match.matched_interval == [0.0, 6.0]
    assert match.phash_average_distance == 2.0
    assert match.blockhash_average_distance == 5.0


def test_probable_can_be_disabled_and_no_match_filtered(monkeypatch):
    matches = [
        CompareMatch(
            query_frame_index=0,
            query_timestamp_us=0,
            candidate_hash_id=1,
            candidate_timestamp_us=0,
            algorithms={"phash": AlgorithmDistance(distance=2)},
        )
    ]
    candidate = _candidate([], matches=matches)
    monkeypatch.setattr(config, "SCORE_INCLUDE_PROBABLE", False)
    monkeypatch.setattr(config, "SCORE_EXCLUDE_NO_MATCH", True)
    response = CompareResponse(
        query=QueryInfo(sha256="a" * 64, duration_us=5_000_000, frame_count=5),
        candidates=[candidate],
    )
    assert score_candidates(response) == []

    monkeypatch.setattr(config, "SCORE_EXCLUDE_NO_MATCH", False)
    matches_result = score_candidates(response)
    assert len(matches_result) == 1
    assert matches_result[0].match_type == "no_match"


def test_score_candidates_sorted_by_confidence():
    high = _candidate(
        [_segment()],
        video_id="vid_000001",
    )
    low = _candidate(
        [
            _segment(
                relation="partial",
                matched_pairs=3,
                new_start_us=0,
                new_end_us=2_000_000,
                candidate_start_us=0,
                candidate_end_us=2_000_000,
                new_duration_us=100_000_000,
                candidate_duration_us=100_000_000,
            )
        ],
        video_id="vid_000002",
    )
    response = CompareResponse(
        query=QueryInfo(sha256="a" * 64, duration_us=100_000_000, frame_count=100),
        candidates=[low, high],
    )
    results = score_candidates(response)
    assert [item.video_id for item in results] == ["vid_000001", "vid_000002"]
    assert results[0].confidence > results[1].confidence


def test_exact_duplicate_match_builder():
    match = build_exact_duplicate_match("vid_000001", 20.12345)
    assert match.video_id == "vid_000001"
    assert match.match_type == "exact_duplicate"
    assert match.confidence == 1.0
    assert match.query_interval == [0.0, 20.123]
    assert match.matched_interval == [0.0, 20.123]
    assert match.match_ratio == 1.0
    assert match.coverage_new == 1.0
    assert match.coverage_candidate == 1.0
