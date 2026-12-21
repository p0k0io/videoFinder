from fastapi import APIRouter

from app.models.video import ClearAllResponse
from app.services.catalog import catalog_store
from app.services.maintenance import clear_all_data

router = APIRouter(tags=["maintenance"])


@router.delete("/clear-all", response_model=ClearAllResponse)
@router.post("/clear-all", response_model=ClearAllResponse)
async def clear_all():
    return ClearAllResponse(**clear_all_data(catalog_store))
