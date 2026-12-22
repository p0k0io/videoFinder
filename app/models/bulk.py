from typing import Literal

from pydantic import BaseModel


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
