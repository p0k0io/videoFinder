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
