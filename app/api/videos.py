from fastapi import APIRouter, File, UploadFile

from app.models.video import ProcessResponse, VideoListResponse
from app.services.video_service import (
    encode_base64,
    list_processed_videos,
    list_received_videos,
    save_received_video,
)

router = APIRouter(prefix="/api", tags=["videos"])


@router.post("/process", response_model=ProcessResponse)
async def process_data(video: UploadFile = File(...)):
    content = await video.read()
    save_received_video(video.filename or "video.mp4", content)
    return ProcessResponse(
        message="Data processed successfully",
        filename=video.filename or "video.mp4",
        base64=encode_base64(content),
    )


@router.get("/received", response_model=VideoListResponse)
async def get_received_videos():
    return VideoListResponse(videos=list_received_videos())


@router.get("/processed", response_model=VideoListResponse)
async def get_processed_videos():
    return VideoListResponse(videos=list_processed_videos())
