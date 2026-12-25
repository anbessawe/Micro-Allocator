"""FastAPI application entry point for the micro-allocator web app."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from api import auth
from api.config import get_settings
from api.database import SessionLocal, init_db
from api.routers import (
    accounts,
    dashboard,
    process_csv,
    process_doc,
    incomes,
    scenarios,
    sections,
    tracker,
)
from api.services import ledger as ledger_service


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    init_db()
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="2.0.0",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.add_middleware(
        SessionMiddleware,
        secret_key=auth.session_secret(settings.session_secret),
        session_cookie="micro_allocator_session",
        max_age=settings.session_max_age_seconds,
        same_site="lax",
        https_only=settings.cookie_secure,
    )
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
            allow_headers=["Content-Type"],
        )

    app.include_router(auth.router)
    app.include_router(accounts.router)
    app.include_router(dashboard.router)
    app.include_router(scenarios.router)
    app.include_router(process_csv.router)
    app.include_router(incomes.router)
    app.include_router(process_doc.router)
    app.include_router(sections.router)
    app.include_router(tracker.router)

    @app.get("/api/health")
    def health() -> dict:
        with SessionLocal() as db:
            mode = ledger_service.get_trading_mode(db)
        return {
            "status": "ok",
            "mode": mode,
        }

    dist_dir = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    if dist_dir.is_dir():
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str) -> FileResponse:
            if full_path.startswith("api"):
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (dist_dir / full_path).resolve()
            if candidate.is_file() and (
                candidate == dist_dir or dist_dir in candidate.parents
            ):
                return FileResponse(str(candidate))
            return FileResponse(str(dist_dir / "index.html"))

    else:

        @app.get("/", include_in_schema=False)
        def root() -> dict:
            return {
                "name": settings.app_name,
                "api_docs": "/api/docs",
                "frontend": "Run `npm run dev` in frontend/ or build frontend/dist",
            }

    return app


app = create_app()


def run() -> None:
    uvicorn.run("api.main:app", host="0.0.0.0", port=8000, reload=False)


if __name__ == "__main__":
    run()
