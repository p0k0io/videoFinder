from typing import Any, Literal

from pydantic import BaseModel


class JobResponse(BaseModel):
    job_id: str
    type: str
    status: Literal["queued", "running", "completed", "failed"]
    query_video_id: str | None = None
    created_at: str
    updated_at: str
    result: dict[str, Any] | None = None
    error: str | None = None
