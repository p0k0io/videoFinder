from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status

from app.models.video import ProcessResponse, VideoListResponse, VideoRecord
from app.services.catalog import catalog_store
from app.services.errors import (
    DuplicateVideoError,
    InvalidVideoError,
    UnsupportedMediaError,
    VideoTooLargeError,
)
from app.services.ingest import ingest_video
from app.services.video_service import (
    encode_base64,
    list_processed_videos,
    list_received_videos,
    save_received_video,
)

router = APIRouter(tags=["videos"])


@router.post(
    "/videos",
    response_model=VideoRecord,
    status_code=status.HTTP_201_CREATED,
)
async def create_video(
    file: UploadFile = File(...),
    external_id: str | None = Form(
        default=None,
        description=(
            "Identificador externo opcional; se deja libre para una futura "
            "integración con base de datos."
        ),
    ),
):
    try:
        return await ingest_video(file, external_id, catalog_store)
    except VideoTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=str(exc),
        ) from exc
    except UnsupportedMediaError as exc:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=str(exc),
        ) from exc
    except DuplicateVideoError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "El vídeo ya existe",
                "video_id": exc.video_id,
                "sha256": exc.sha256,
            },
        ) from exc
    except InvalidVideoError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.post("/api/process", response_model=ProcessResponse)
async def process_data(video: UploadFile = File(...)):
    content = await video.read()
    save_received_video(video.filename or "video.mp4", content)
    return ProcessResponse(
        message="Data processed successfully",
        filename=video.filename or "video.mp4",
        base64=encode_base64(content),
    )


@router.get("/api/received", response_model=VideoListResponse)
async def get_received_videos():
    return VideoListResponse(videos=list_received_videos())


@router.get("/api/processed", response_model=VideoListResponse)
async def get_processed_videos():
    return VideoListResponse(videos=list_processed_videos())
