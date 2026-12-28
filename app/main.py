from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api.compare import router as compare_router
from app.api.health import router as health_router
from app.api.jobs import router as jobs_router
from app.api.maintenance import router as maintenance_router
from app.api.search import router as search_router
from app.api.stats import router as stats_router
from app.api.videos import router as videos_router
from app.api.web import STATIC_DIR
from app.api.web import router as web_router
from app.core.config import ensure_directories


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_directories()
    yield


app = FastAPI(title="videoFinder", lifespan=lifespan)
app.include_router(health_router)
app.include_router(maintenance_router)
app.include_router(compare_router)
app.include_router(search_router)
app.include_router(jobs_router)
app.include_router(stats_router)
app.include_router(videos_router)
app.include_router(web_router)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
