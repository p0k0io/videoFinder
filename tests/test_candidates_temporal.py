import pytest

from app.services.candidates import CandidateGroup, RawMatch, find_candidates
from app.services.fingerprints import FingerprintSample
from app.services.indexing import SearchHit
from app.services.temporal import (
    classify_relation,
    fuse_candidate_matches,
    verify_candidates,
    verify_second_pass,
)

US = 1_000_000


def _raw(
    query_index: int,
    query_seconds: float,
    candidate_hash_id: int,
    candidate_seconds: float,
    algorithm: str,
    distance: int,
    video_id: str = "vid_000001",
) -> RawMatch:
    return RawMatch(
        query_frame_index=query_index,
        query_timestamp_us=int(round(query_seconds * US)),
        candidate_video_id=video_id,
        candidate_hash_id=candidate_hash_id,
        candidate_timestamp_us=int(round(candidate_seconds * US)),
        algorithm=algorithm,
        distance=distance,
    )


def _candidate(
    matches: list[RawMatch], video_id: str = "vid_000001"
) -> CandidateGroup:
    return CandidateGroup(
        candidate_video_id=video_id,
        phash_matches=sum(1 for m in matches if m.algorithm == "phash"),
        blockhash_matches=sum(
            1 for m in matches if m.algorithm == "blockhash"
        ),
        total_matches=len(matches),
        matches=matches,
    )


def _pairs(
    rows: list[tuple[int, float, int, float, int, int]],
    *,
    video_id: str = "vid_000001",
) -> CandidateGroup:
    matches: list[RawMatch] = []
    for q_idx, q_s, h_id, c_s, ph_dist, bh_dist in rows:
        matches.append(
            _raw(q_idx, q_s, h_id, c_s, "phash", ph_dist, video_id)
        )
        matches.append(
            _raw(q_idx, q_s, h_id, c_s, "blockhash", bh_dist, video_id)
        )
    return _candidate(matches, video_id)


def _verify(
    candidate: CandidateGroup,
    *,
    new_duration_us: int,
    candidate_duration_us: int,
):
    return verify_candidates(
        [candidate],
        new_duration_us=new_duration_us,
        candidate_durations_us={candidate.candidate_video_id: candidate_duration_us},
        expected_interval_us=US,
    )[0]


def test_exact_match_fuses_algorithms_and_full_relation():
    candidate = _pairs(
        [
            (0, 0.0, 100, 0.0, 1, 4),
            (1, 1.0, 101, 1.0, 2, 6),
            (2, 2.0, 102, 2.0, 3, 8),
        ]
    )
    assert candidate.total_matches == 6
    fused = fuse_candidate_matches(candidate)
    assert len(fused) == 3
    assert fused[0].algorithms == {"phash": 1, "blockhash": 4}

    verified = _verify(
        candidate, new_duration_us=3 * US, candidate_duration_us=3 * US
    )
    assert verified.phash_matches == 3
    assert verified.blockhash_matches == 3
    assert verified.total_matches == 3
    assert len(verified.segments) == 1
    segment = verified.segments[0]
    assert segment["matched_pairs"] == 3
    assert segment["new_start_us"] == 0
    assert segment["new_end_us"] == 2 * US
    assert segment["candidate_start_us"] == 0
    assert segment["candidate_end_us"] == 2 * US
    assert segment["delta_us"] == 0
    assert segment["algorithms"] == ["phash", "blockhash"]
    assert segment["distances"] == {
        "phash_min": 1,
        "phash_avg": 2.0,
        "blockhash_min": 4,
        "blockhash_avg": 6.0,
    }
    assert segment["gaps"] == 0
    assert segment["segment_duration_us"] == 2 * US
    assert segment["new_duration_us"] == 3 * US
    assert segment["candidate_duration_us"] == 3 * US
    assert segment["relation"] == "full"


def test_partial_shifted_10_seconds():
    candidate = _pairs(
        [
            (i, float(i), 100 + i, 10.0 + i, 2, 7)
            for i in range(5)
        ]
    )
    verified = _verify(
        candidate, new_duration_us=20 * US, candidate_duration_us=40 * US
    )
    assert len(verified.segments) == 1
    segment = verified.segments[0]
    assert segment["delta_us"] == 10 * US
    assert segment["new_start_us"] == 0
    assert segment["new_end_us"] == 4 * US
    assert segment["candidate_start_us"] == 10 * US
    assert segment["candidate_end_us"] == 14 * US
    assert segment["relation"] == "partial"


def test_gaps_are_tolerated_and_counted():
    candidate = _pairs(
        [
            (0, 0.0, 100, 0.0, 1, 2),
            (1, 1.0, 101, 1.0, 1, 2),
            (3, 3.0, 103, 3.0, 1, 2),
            (4, 4.0, 104, 4.0, 1, 2),
        ]
    )
    verified = _verify(
        candidate, new_duration_us=5 * US, candidate_duration_us=5 * US
    )
    segment = verified.segments[0]
    assert segment["matched_pairs"] == 4
    assert segment["gaps"] == 1
    assert segment["segment_duration_us"] == 4 * US


def test_outliers_do_not_create_false_chains():
    candidate = _pairs(
        [
            (0, 0.0, 100, 0.0, 1, 2),
            (1, 1.0, 101, 5.0, 1, 2),
            (2, 2.0, 102, 2.0, 1, 2),
            (3, 3.0, 103, 9.0, 1, 2),
        ]
    )
    verified = _verify(
        candidate, new_duration_us=10 * US, candidate_duration_us=10 * US
    )
    assert verified.segments == []


def test_single_algorithm_evidence_is_kept():
    matches = [
        _raw(0, 0.0, 100, 0.0, "phash", 1),
        _raw(1, 1.0, 101, 1.0, "phash", 2),
        _raw(2, 2.0, 102, 2.0, "phash", 3),
    ]
    candidate = _candidate(matches)
    verified = _verify(
        candidate, new_duration_us=3 * US, candidate_duration_us=3 * US
    )
    assert verified.phash_matches == 3
    assert verified.blockhash_matches == 0
    assert verified.total_matches == 3
    assert len(verified.segments) == 1
    segment = verified.segments[0]
    assert segment["algorithms"] == ["phash"]
    assert segment["distances"]["phash_min"] == 1
    assert segment["distances"]["phash_avg"] == 2.0
    assert segment["distances"]["blockhash_min"] is None
    assert segment["distances"]["blockhash_avg"] is None


def test_candidate_grouping_prefers_lower_distance_when_votes_tie(monkeypatch):
    samples = [
        FingerprintSample(0, 0.0, 1, bytes(32)),
        FingerprintSample(1, 1.0, 2, bytes([1]) * 32),
    ]

    def fake_search(kind, query_hashes, k, max_distance, partition_store):
        if kind == "phash":
            hits = [
                SearchHit(0, 1, 100, "vid_B", 0, 0, 1),
                SearchHit(1, 2, 200, "vid_A", 0, 0, 1),
            ]
        else:
            hits = [
                SearchHit(0, 3, 100, "vid_B", 0, 0, 1),
                SearchHit(1, 4, 200, "vid_A", 0, 0, 1),
            ]
        return [hits for _ in query_hashes]

    monkeypatch.setattr(
        "app.services.candidates.search_similar_many", fake_search
    )
    candidates = find_candidates(samples, min_matches=1)
    assert [c.candidate_video_id for c in candidates] == ["vid_B", "vid_A"]
    for candidate in candidates:
        assert candidate.phash_matches == 2
        assert candidate.blockhash_matches == 2
        assert candidate.total_matches == 2
        assert len(candidate.matches) == 4


def test_orientation_variants_are_batched_and_selected_per_video(monkeypatch):
    samples = [
        FingerprintSample(
            index,
            float(index),
            index,
            bytes([index]) * 32,
            tuple(
                (index * 8 + orientation, bytes([orientation]) * 32)
                for orientation in range(8)
            ),
        )
        for index in range(2)
    ]
    batch_sizes: list[int] = []

    def fake_search(kind, query_hashes, k, max_distance, partition_store):
        batch_sizes.append(len(query_hashes))
        rows = []
        for query_index, _ in enumerate(query_hashes):
            orientation = query_index % 8
            if orientation in (0, 1):
                distance = 4 if orientation == 0 else 0
                rows.append(
                    [SearchHit(0, distance, 100, "vid_A", 0, 0, 1)]
                )
            else:
                rows.append([])
        return rows

    monkeypatch.setattr(
        "app.services.candidates.search_similar_many", fake_search
    )
    candidates = find_candidates(samples, min_matches=2)

    assert batch_sizes == [16, 16]
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.total_matches == 2
    assert candidate.phash_matches == 2
    assert candidate.blockhash_matches == 2
    assert {match.orientation_index for match in candidate.matches} == {1}


def test_no_candidates_returns_empty(monkeypatch):
    monkeypatch.setattr(
        "app.services.candidates.search_similar_many",
        lambda kind, hashes, **kwargs: [[] for _ in hashes],
    )
    samples = [FingerprintSample(0, 0.0, 1, bytes(32))]
    assert find_candidates(samples) == []
    assert verify_candidates([], new_duration_us=US) == []


def test_two_separate_segments_in_same_candidate():
    rows = [
        (0, 0.0, 100, 0.0, 1, 2),
        (1, 1.0, 101, 1.0, 1, 2),
        (2, 2.0, 102, 2.0, 1, 2),
        (5, 5.0, 200, 20.0, 1, 2),
        (6, 6.0, 201, 21.0, 1, 2),
        (7, 7.0, 202, 22.0, 1, 2),
    ]
    candidate = _pairs(rows)
    verified = _verify(
        candidate, new_duration_us=10 * US, candidate_duration_us=30 * US
    )
    assert len(verified.segments) == 2
    segments = sorted(verified.segments, key=lambda item: item["new_start_us"])
    assert segments[0]["new_start_us"] == 0
    assert segments[0]["new_end_us"] == 2 * US
    assert segments[0]["candidate_start_us"] == 0
    assert segments[1]["new_start_us"] == 5 * US
    assert segments[1]["new_end_us"] == 7 * US
    assert segments[1]["candidate_start_us"] == 20 * US
    assert segments[1]["delta_us"] == 15 * US


def test_repeated_scenes_do_not_merge_incompatible_deltas():
    rows = [
        (0, 0.0, 100, 0.0, 1, 2),
        (1, 1.0, 101, 1.0, 1, 2),
        (2, 2.0, 200, 10.0, 1, 2),
        (3, 3.0, 201, 11.0, 1, 2),
        (4, 4.0, 202, 12.0, 1, 2),
    ]
    candidate = _pairs(rows)
    verified = _verify(
        candidate, new_duration_us=10 * US, candidate_duration_us=20 * US
    )
    assert len(verified.segments) == 1
    segment = verified.segments[0]
    assert segment["matched_pairs"] == 3
    assert segment["new_start_us"] == 2 * US
    assert segment["delta_us"] == 8 * US


def test_same_query_timestamp_is_not_counted_twice():
    matches = [
        _raw(0, 0.0, 100, 0.0, "phash", 1),
        _raw(0, 0.0, 101, 0.0, "phash", 1),
        _raw(1, 1.0, 102, 1.0, "phash", 1),
    ]
    candidate = _candidate(matches)
    verified = _verify(
        candidate, new_duration_us=3 * US, candidate_duration_us=3 * US
    )
    assert verified.segments == []


def test_relation_classification_and_end_margin():
    common = {
        "new_duration_us": 10 * US,
        "candidate_duration_us": 10 * US,
        "margin_us": int(1.5 * US),
    }
    assert (
        classify_relation(
            new_start_us=0,
            new_end_us=9 * US,
            candidate_start_us=0,
            candidate_end_us=9 * US,
            **common,
        )
        == "full"
    )
    assert (
        classify_relation(
            new_start_us=int(1.4 * US),
            new_end_us=int(8.6 * US),
            candidate_start_us=0,
            candidate_end_us=9 * US,
            **common,
        )
        == "full"
    )
    assert (
        classify_relation(
            new_start_us=0,
            new_end_us=9 * US,
            candidate_start_us=5 * US,
            candidate_end_us=30 * US,
            new_duration_us=10 * US,
            candidate_duration_us=40 * US,
            margin_us=int(1.5 * US),
        )
        == "contained"
    )
    assert (
        classify_relation(
            new_start_us=5 * US,
            new_end_us=14 * US,
            candidate_start_us=0,
            candidate_end_us=9 * US,
            new_duration_us=40 * US,
            candidate_duration_us=10 * US,
            margin_us=int(1.5 * US),
        )
        == "contains"
    )
    assert (
        classify_relation(
            new_start_us=3 * US,
            new_end_us=7 * US,
            candidate_start_us=10 * US,
            candidate_end_us=14 * US,
            new_duration_us=20 * US,
            candidate_duration_us=40 * US,
            margin_us=int(1.5 * US),
        )
        == "partial"
    )


def test_verify_second_pass_is_prepared_but_not_implemented():
    with pytest.raises(NotImplementedError):
        verify_second_pass(
            candidate_video_id="vid_000001",
            segment={},
        )
