from typing import Literal

from pydantic import BaseModel

MatchType = Literal[
    "exact_duplicate",
    "visual_duplicate",
    "partial_match",
    "probable_match",
    "no_match",
]


class SearchMatch(BaseModel):
    video_id: str
    match_type: MatchType
    confidence: float
    similarity_percentage: float
    query_interval: list[float]
    matched_interval: list[float]
    matched_frames: int | None = None
    match_ratio: float | None = None
    average_hamming_distance: float | None = None
    sequence_length_seconds: float | None = None
    continuity: float | None = None
    coverage_new: float | None = None
    coverage_candidate: float | None = None
    phash_average_distance: float | None = None
    blockhash_average_distance: float | None = None
    orientation_index: int | None = None
    total_matches: int | None = None
    matched_pairs: int | None = None
    evidence_pairs: int | None = None


class SearchResponse(BaseModel):
    job_id: str
    query_video_id: str
    status: str
    scoring_version: str
    matches: list[SearchMatch]
    timings_ms: dict[str, float] | None = None
