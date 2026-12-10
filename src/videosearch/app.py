from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from videosearch.controllers.entities.controller import router as entities_router
from videosearch.controllers.exports.controller import router as exports_router
from videosearch.controllers.health.controller import router as health_router
from videosearch.controllers.insights.controller import router as insights_router
from videosearch.controllers.jobs.controller import router as jobs_router
from videosearch.controllers.media.controller import router as media_router
from videosearch.controllers.videos.controller import router as videos_router
from videosearch.core.config import settings
from videosearch.core.database import init_db
from videosearch.core.deps import session_scope
from videosearch.services.media_health.service import audit_and_heal_database_assets


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    init_db()
    with session_scope() as db:
        audit_and_heal_database_assets(db, auto_fix=True)
    yield


def create_app() -> FastAPI:
    application = FastAPI(
        title="VideoSearch Engine API",
        description="Viral short-video hunter, anti-guessing entity grounder, and authentic original 3-view / App UI asset engine.",
        version="0.3.0",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    application.include_router(health_router)
    application.include_router(videos_router)
    application.include_router(jobs_router)
    application.include_router(entities_router)
    application.include_router(insights_router)
    application.include_router(exports_router)
    application.include_router(media_router)

    dist_dir = settings.web_dist_dir
    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        application.mount("/assets", StaticFiles(directory=str(assets_dir)), name="web-assets")

    @application.get("/", include_in_schema=False, response_model=None)
    def serve_spa_index() -> FileResponse | JSONResponse:
        index_html = settings.web_dist_dir / "index.html"
        if index_html.is_file():
            return FileResponse(index_html, media_type="text/html")
        return JSONResponse(
            {
                "service": "VideoSearch Engine API",
                "status": "ready",
                "web_ui": "Frontend dist not built yet. Run `corepack pnpm --dir web build`.",
            }
        )

    @application.get("/{full_path:path}", include_in_schema=False, response_model=None)
    def serve_spa_fallback(full_path: str) -> FileResponse | JSONResponse:
        if full_path.startswith(("api/", "media/", "docs", "redoc", "openapi.json", "readyz")):
            raise HTTPException(status_code=404, detail="Not Found")
        dist_root = settings.web_dist_dir.resolve()
        candidate = (dist_root / full_path).resolve()
        if candidate.is_relative_to(dist_root) and candidate.is_file():
            return FileResponse(candidate)
        index_html = dist_root / "index.html"
        if index_html.is_file():
            return FileResponse(index_html, media_type="text/html")
        raise HTTPException(status_code=404, detail="Frontend bundle not found")

    return application


app = create_app()
