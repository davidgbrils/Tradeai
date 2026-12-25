"""NEXUS AI Quantitative Trading Terminal — FastAPI application entrypoint."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from nexus.api.deps import NexusRuntime
from nexus.api.routes import ALL_V1_ROUTERS
from nexus.api.ws import WebSocketManager, router as ws_router
from nexus.config import get_settings
from nexus.core.audit import get_logger
from nexus.security.secrets import redact_dict

logger = get_logger("nexus.main")

_RATE_LIMIT_EXEMPT_PREFIXES = (
    "/api/v1/health",
    "/ws/",
    "/api/v1/ws/",
    "/docs",
    "/redoc",
    "/openapi.json",
)


def _scrub_error_text(text: str) -> str:
    cleaned = redact_dict({"msg": text})
    return str(cleaned.get("msg", "Request failed."))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    runtime = NexusRuntime()
    runtime.ws_manager = WebSocketManager(heartbeat_seconds=25.0)
    app.state.runtime = runtime
    await runtime.startup()
    try:
        yield
    finally:
        await runtime.shutdown()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="NEXUS AI Quantitative Trading Terminal",
        description="Local-first multi-agent quantitative trading research, risk-gated execution, and virtual office API.",
        version="1.0.0",
        lifespan=lifespan,
    )

    # Strict localhost CORS from configured allowed origins
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Accept"],
    )

    @app.middleware("http")
    async def rate_limit_middleware(request: Request, call_next: Any) -> Any:
        path = request.url.path
        if path == "/" or any(path.startswith(prefix) for prefix in _RATE_LIMIT_EXEMPT_PREFIXES):
            return await call_next(request)
        runtime: NexusRuntime | None = getattr(request.app.state, "runtime", None)
        if runtime is not None:
            client_host = request.client.host if request.client else "unknown"
            bucket = f"{client_host}:{request.method}"
            allowed, retry_after = runtime.rate_limiter.allow(bucket)
            if not allowed:
                return JSONResponse(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    content={"detail": "Rate limit exceeded. Retry shortly.", "code": "RATE_LIMITED"},
                    headers={"Retry-After": str(retry_after)},
                )
        return await call_next(request)

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
        detail: Any = exc.detail
        if isinstance(detail, str):
            detail = _scrub_error_text(detail)
        elif isinstance(detail, (dict, list)):
            detail = redact_dict(detail)
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": detail, "code": f"HTTP_{exc.status_code}"},
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        safe_errors = []
        for err in exc.errors():
            safe_errors.append(
                {
                    "loc": [str(part) for part in err.get("loc", ())],
                    "msg": _scrub_error_text(str(err.get("msg", "Invalid input."))),
                    "type": str(err.get("type", "value_error")),
                }
            )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={"detail": "Request validation failed.", "code": "VALIDATION_ERROR", "errors": safe_errors},
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "unhandled_exception",
            path=request.url.path,
            method=request.method,
            error_type=type(exc).__name__,
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error.", "code": "INTERNAL_ERROR"},
        )

    @app.get("/", tags=["root"])
    def root() -> dict[str, Any]:
        return {
            "service": "nexus-api",
            "status": "OK",
            "version": "1.0.0",
            "health": "/api/v1/health",
            "docs": "/docs",
            "ws": "/api/v1/ws/events",
        }

    for sub_router in ALL_V1_ROUTERS:
        app.include_router(sub_router, prefix="/api/v1")
    app.include_router(ws_router)
    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    cfg = get_settings()
    uvicorn.run("nexus.main:app", host=cfg.NEXUS_HOST, port=cfg.NEXUS_PORT, reload=False)
