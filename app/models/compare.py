from typing import Literal

from pydantic import BaseModel


class AlgorithmDistance(BaseModel):
    distance: int


class CompareMatch(BaseModel):
    query_frame_index: int
    query_timestamp_us: int
    candidate_hash_id: int
    candidate_timestamp_us: int
    algorithms: dict[str, AlgorithmDistance]


class SegmentDistances(BaseModel):
    phash_min: int | None = None
    phash_avg: float | None = None
    blockhash_min: int | None = None
    blockhash_avg: float | None = None


class CompareSegment(BaseModel):
    candidate_video_id: str
    new_start_us: int
    new_end_us: int
    candidate_start_us: int
    candidate_end_us: int
    delta_us: int
    matched_pairs: int
    gaps: int
    segment_duration_us: int
    new_duration_us: int | None = None
    candidate_duration_us: int | None = None
    algorithms: list[str]
    distances: SegmentDistances
    average_hamming_distance: float | None = None
    relation: Literal["full", "partial", "contained", "contains"]


class CandidateResult(BaseModel):
    candidate_video_id: str
    phash_matches: int
    blockhash_matches: int
    total_matches: int
    matches: list[CompareMatch]
    segments: list[CompareSegment]
    orientation_index: int | None = None
    evidence_pairs: int | None = None


class QueryInfo(BaseModel):
    sha256: str
    duration_us: int
    frame_count: int


class CompareResponse(BaseModel):
    query: QueryInfo
    candidates: list[CandidateResult]
    timings_ms: dict[str, float] | None = None
