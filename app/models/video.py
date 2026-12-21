from datetime import datetime

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: str


class ProcessResponse(BaseModel):
    message: str
    filename: str
    base64: str


class VideoInfo(BaseModel):
    filename: str
    size: int


class VideoListResponse(BaseModel):
    videos: list[VideoInfo]


class VideoRecord(BaseModel):
    video_id: str
    external_id: str | None = None
    original_filename: str | None = None
    file_path: str | None = None
    file_size: int
    sha256: str
    container: str
    codec: str
    duration_seconds: float
    width: int
    height: int
    original_fps: float
    fps_mode: str
    status: str
    catalog_version: int
    created_at: datetime
    updated_at: datetime
