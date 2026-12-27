from app.services.candidates import CandidateGroup, RawMatch
from app.services.temporal import verify_candidates

US = 1_000_000


def test_exposed_total_matches_never_exceeds_queried_frames():
    matches: list[RawMatch] = []
    for query_frame_index in range(2):
        for candidate_hash_id in range(10):
            matches.append(
                RawMatch(
                    query_frame_index=query_frame_index,
                    query_timestamp_us=query_frame_index * US,
                    candidate_video_id="vid_000001",
                    candidate_hash_id=100 + query_frame_index * 10 + candidate_hash_id,
                    candidate_timestamp_us=query_frame_index * US,
                    algorithm="blockhash",
                    distance=5,
                )
            )
    candidate = CandidateGroup(
        candidate_video_id="vid_000001",
        phash_matches=0,
        blockhash_matches=len(matches),
        total_matches=2,
        matches=matches,
    )

    verified = verify_candidates(
        [candidate],
        new_duration_us=2 * US,
        candidate_durations_us={"vid_000001": 10 * US},
        expected_interval_us=US,
    )[0]

    queried_frames = 2
    assert verified.total_matches <= queried_frames
    assert verified.total_matches == 2
    assert verified.evidence_pairs == 20
