import asyncio
import logging
import threading
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.agent.views import Problem, ServiceSummaryView, ServiceView
from app.api.agent import router as agent_router
from app.api.live import router
from app.config import get_settings
from app.model import worker
from app.visual_catalog import VisualEmbeddingUnavailable, warm_visual_catalog

settings = get_settings()
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if not settings.worker_enabled:
        yield
        return
    try:
        await asyncio.to_thread(warm_visual_catalog)
    except (OSError, VisualEmbeddingUnavailable) as exc:
        log.warning("Visual catalog prewarm unavailable; requests will use fallback: %s", exc)
    # Synchronous SQLAlchemy must never block the HTTP event loop while awaiting a row lock.
    loop = asyncio.new_event_loop()
    task = loop.create_task(worker())

    def run_worker():
        asyncio.set_event_loop(loop)
        with suppress(asyncio.CancelledError):
            loop.run_until_complete(task)
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.close()

    thread = threading.Thread(target=run_worker, name="service-graph-worker", daemon=True)
    thread.start()
    yield
    if not loop.is_closed():
        loop.call_soon_threadsafe(task.cancel)
    await asyncio.to_thread(thread.join, 5)


app = FastAPI(
    title=settings.app_name,
    version="0.3.0",
    description="Persistent TraceWeave service API",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
for source in (router, agent_router):
    for route in source.routes:
        if isinstance(route, APIRoute):
            route.responses.update(
                {
                    status: {"model": Problem, "description": "Versioned problem response"}
                    for status in (400, 401, 403, 404, 409, 422, 503)
                }
            )
            if (
                route.path.startswith("/services/{ref}")
                and (route.methods == {"POST"} or route.path == "/services/{ref}")
                and not route.response_model
            ):
                route.response_model = ServiceView
            if route.path == "/services":
                route.response_model = (
                    list[ServiceSummaryView] if route.methods == {"GET"} else ServiceView
                )
    app.include_router(source, prefix="/api/v1")
    app.include_router(source, prefix=settings.api_prefix, include_in_schema=False)


@app.exception_handler(StarletteHTTPException)
async def problem_response(request: Request, exc: HTTPException):
    if not request.url.path.startswith("/api/v1"):
        return JSONResponse(
            {"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers
        )
    default_codes = {
        400: "INVALID_REQUEST",
        401: "AUTH_REQUIRED",
        403: "ACCESS_DENIED",
        404: "NOT_FOUND",
        409: "STATE_CONFLICT",
        422: "INVALID_INPUT",
        503: "INTEGRATION_NOT_CONFIGURED",
    }
    detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
    body = Problem(
        title=detail.get("code", default_codes.get(exc.status_code, "REQUEST_FAILED")),
        status=exc.status_code,
        detail=detail.get("message", str(exc.detail)),
        instance=request.url.path,
        code=detail.get("code", default_codes.get(exc.status_code, "REQUEST_FAILED")),
    )
    return JSONResponse(
        body.model_dump(),
        status_code=exc.status_code,
        media_type="application/problem+json",
        headers=exc.headers,
    )


@app.exception_handler(RequestValidationError)
async def validation_problem(request: Request, exc: RequestValidationError):
    if request.url.path.startswith("/api/v1"):
        # Avoid echoing user input or raw validation values into public error bodies.
        return await problem_response(request, HTTPException(422, "请求字段格式无效"))
    from fastapi.exception_handlers import request_validation_exception_handler

    return await request_validation_exception_handler(request, exc)


@app.get("/", include_in_schema=False)
def root() -> dict[str, str]:
    return {
        "service": settings.app_name,
        "docs": "/docs",
        "health": f"{settings.api_prefix}/health",
    }
