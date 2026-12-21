from fastapi import APIRouter

from app.models.video import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/", response_model=HealthResponse)
async def root():
    return HealthResponse(status="ok")


@router.get("/health", response_model=HealthResponse)
async def health():
    return HealthResponse(status="ok")
