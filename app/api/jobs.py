from fastapi import APIRouter, HTTPException, status

from app.models.jobs import JobResponse
from app.services.jobs import get_job

router = APIRouter(tags=["jobs"])


@router.get("/jobs/{job_id}", response_model=JobResponse)
async def get_job_by_id(job_id: str):
    job = get_job(job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Job no encontrado",
        )
    return JobResponse(**job)
