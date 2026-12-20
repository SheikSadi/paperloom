"""PaperLoom FastAPI application."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.adapters.base import AdapterNotReady
from app.agent.router import router as agent_router
from app.billing.router import router as billing_router
from app.config import Settings
from app.factory import build_services
from app.papers.arxiv import ArxivError
from app.papers.router import router as papers_router
from app.security.identity import AuthRequired
from app.security.middleware import InternalAuthMiddleware
from app.security.redact import install_redaction
from app.memory_router import router as memory_router
from app.settings.router import router as settings_router

logging.basicConfig(level=logging.INFO)
install_redaction()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.services = await build_services(app.state.settings)
        try:
            yield
        finally:
            await app.state.services.close()

    app = FastAPI(
        title="PaperLoom API",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = settings
    # Auth is added first so CORS stays outermost and answers preflight.
    app.add_middleware(InternalAuthMiddleware, settings=settings)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list or ["http://localhost:3000"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(ArxivError)
    async def arxiv_error(_request, exc: ArxivError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})

    @app.exception_handler(AdapterNotReady)
    async def not_ready(_request, exc: AdapterNotReady) -> JSONResponse:
        return JSONResponse(status_code=501, content={"detail": str(exc)})

    @app.exception_handler(AuthRequired)
    async def auth_required(_request, _exc: AuthRequired) -> JSONResponse:
        return JSONResponse(status_code=401, content={"detail": "Authentication required."})

    @app.get("/health")
    @app.get("/healthz")
    async def health() -> dict[str, object]:
        return {"ok": True, "storage": settings.storage}

    app.include_router(papers_router, prefix="/api")
    app.include_router(agent_router, prefix="/api")
    app.include_router(settings_router, prefix="/api")
    app.include_router(memory_router, prefix="/api")
    app.include_router(billing_router, prefix="/api")
    return app


app = create_app()
