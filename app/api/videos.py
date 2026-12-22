from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status

from app.models.bulk import BulkVideosResponse
from app.models.video import ProcessResponse, VideoListResponse, VideoRecord
from app.services.bulk import process_bulk_zip, stage_zip_upload
from app.services.catalog import catalog_store
from app.services.errors import (
    DuplicateVideoError,
    FingerprintError,
    FingerprintsAlreadyExistError,
    FrameExtractionError,
    FramesAlreadyExistError,
    InvalidFingerprintProfileError,
    InvalidSamplingProfileError,
    InvalidVideoError,
    PartitionStoreError,
    UnsupportedMediaError,
    VideoAlreadyPersistedError,
    VideoTooLargeError,
)
from app.services.ingest import ingest_video
from app.services.partitions import get_partition_store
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
        return await ingest_video(
            file, external_id, catalog_store, get_partition_store()
        )
    except InvalidSamplingProfileError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except FramesAlreadyExistError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except FingerprintsAlreadyExistError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except InvalidFingerprintProfileError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except FingerprintError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    except VideoAlreadyPersistedError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except PartitionStoreError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
    except FrameExtractionError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc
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


@router.post("/videos/bulk", response_model=BulkVideosResponse)
@router.post("/bulk-videos", response_model=BulkVideosResponse)
async def bulk_videos(file: UploadFile = File(...)):
    temp_zip: Path | None = None
    try:
        temp_zip = await stage_zip_upload(file)
        try:
            summary = await process_bulk_zip(
                temp_zip, catalog_store, get_partition_store()
            )
        except InvalidVideoError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        return BulkVideosResponse(**summary)
    finally:
        if temp_zip is not None:
            temp_zip.unlink(missing_ok=True)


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
