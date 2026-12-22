from typing import Literal

from pydantic import BaseModel

from app.models.search import SearchMatch


class BulkVideoResult(BaseModel):
    filename: str
    status: Literal["processed", "duplicate", "error", "skipped"]
    video_id: str | None = None
    existing_video_id: str | None = None
    sha256: str | None = None
    detail: str | None = None


class BulkVideosResponse(BaseModel):
    total_files: int
    processed: int
    duplicates: int
    errors: int
    skipped: int
    results: list[BulkVideoResult]


class BulkScanResult(BaseModel):
    filename: str
    status: Literal["scanned", "error", "skipped"]
    sha256: str | None = None
    query_video_id: str | None = None
    matches: list[SearchMatch] = []
    detail: str | None = None


class BulkScanResponse(BaseModel):
    total_files: int
    scanned: int
    matched: int
    exact_duplicates: int
    errors: int
    skipped: int
    results: list[BulkScanResult]
