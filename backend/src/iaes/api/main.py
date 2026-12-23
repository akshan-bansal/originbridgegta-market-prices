"""API service entry point: `uvicorn iaes.api.main:app`."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from iaes import __version__
from iaes.api.routers import clients, data, intelligence, operations, orchestration, procurement, registry
from iaes.data.db import init_db


@asynccontextmanager
async def lifespan(app: FastAPI):  # noqa: ANN201
    # Dev convenience: create tables on SQLite. PostgreSQL deployments run `alembic upgrade head`.
    if os.environ.get("IAES_AUTO_CREATE", "1") == "1":
        init_db()
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="IAES API",
        version=__version__,
        description="Client intake, capability mapping, data registry, ingestion, provenance, audit and agent orchestration.",
        lifespan=lifespan,
    )
    origins = [o for o in os.environ.get("IAES_CORS_ORIGINS", "http://localhost:5173").split(",") if o]
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"])

    @app.get("/health", tags=["meta"])
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    app.include_router(clients.router)
    app.include_router(registry.router)
    app.include_router(data.router)
    app.include_router(orchestration.router)
    app.include_router(procurement.router)
    app.include_router(operations.router)
    app.include_router(intelligence.router)
    return app


app = create_app()
