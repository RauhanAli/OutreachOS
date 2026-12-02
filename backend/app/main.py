import time
import uuid

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.router import api_router
from app.core.config import settings
from app.core.db import engine
from app.core.errors import AppError
from app.core.logging import configure_logging, log
from app.core.observability import setup_observability
from app.core.ratelimit import get_redis

configure_logging()

app = FastAPI(
    title=f"{settings.app_name} API",
    version="0.1.0",
    docs_url="/api/docs" if settings.is_dev else None,
    openapi_url="/api/openapi.json" if settings.is_dev else None,
    redoc_url=None,
)
setup_observability(app)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_context(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id=request_id, path=request.url.path, method=request.method)
    start = time.perf_counter()
    response = await call_next(request)
    response.headers["x-request-id"] = request_id
    response.headers["x-content-type-options"] = "nosniff"
    response.headers["referrer-policy"] = "strict-origin-when-cross-origin"
    response.headers["x-frame-options"] = "DENY"
    if not request.url.path.startswith(("/healthz", "/readyz")):
        log.info("request", status=response.status_code, ms=round((time.perf_counter() - start) * 1000, 1))
    return response


@app.exception_handler(AppError)
async def app_error_handler(_: Request, exc: AppError):
    return JSONResponse(status_code=exc.status_code,
                        content={"detail": {"code": exc.code, "message": exc.message, **({"details": exc.details} if exc.details else {})}})


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_: Request, exc: RequestValidationError):
    errors = [{"field": ".".join(str(p) for p in e["loc"][1:]), "message": e["msg"]} for e in exc.errors()]
    msg = errors[0]["message"] if errors else "Invalid request"
    return JSONResponse(status_code=422, content={"detail": {"code": "validation_error", "message": msg, "errors": errors}})


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"status": "ok"}


@app.get("/healthz/worker", include_in_schema=False)
def healthz_worker():
    """For an external uptime check: 503 when no worker has run the monitor task recently (beat or worker down).
    Kept out of /readyz so a worker outage doesn't take the API out of the load balancer."""
    from app.services.monitoring import heartbeat_age

    age = heartbeat_age("worker")
    ok = age is not None and age <= settings.worker_heartbeat_max_age_seconds
    return JSONResponse(status_code=200 if ok else 503,
                        content={"status": "ok" if ok else "stale", "last_heartbeat_seconds": None if age is None else round(age)})


@app.get("/readyz", include_in_schema=False)
def readyz():
    checks = {}
    try:
        with engine.connect() as conn:
            conn.execute(text("select 1"))
        checks["database"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["database"] = f"error: {type(exc).__name__}"
    try:
        get_redis().ping()
        checks["redis"] = "ok"
    except Exception as exc:  # noqa: BLE001
        checks["redis"] = f"error: {type(exc).__name__}"
    ok = all(v == "ok" for v in checks.values())
    from app.services.monitoring import db_pool_status

    return JSONResponse(status_code=200 if ok else 503,
                        content={"status": "ok" if ok else "degraded", **checks, "db_pool": db_pool_status()})


app.include_router(api_router, prefix="/api/v1")
