"""FastAPI entry point for castline-worker."""

from __future__ import annotations

import os
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Response
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel

from . import __version__
from .config import Settings
from .control import ControlClient
from .logging_config import configure_logging
from .metrics import MetricsMiddleware
from .tracing import configure_tracing, tracing_enabled
from .worker import Worker
from .workspace import Workspace

configure_logging(level=os.environ.get("LOG_LEVEL", "INFO"))
if tracing_enabled():
    configure_tracing()

log = structlog.get_logger()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Start the worker thread; on shutdown (SIGTERM) end a running build and wipe the disk."""
    settings = Settings()  # type: ignore[call-arg]
    control = ControlClient(settings.control_url, settings.worker_auth, settings.worker_id)
    workspace = Workspace(settings.worktree_dir, settings.runtime_dir)
    worker = Worker(settings=settings, control=control, workspace=workspace)
    app.state.worker = worker
    thread = threading.Thread(target=worker.run, name="worker", daemon=True)
    thread.start()
    try:
        yield
    finally:
        worker.terminate()
        thread.join(timeout=30)
        try:
            workspace.wipe()
        except OSError as exc:
            log.error("wipe_failed", error=type(exc).__name__)
        app.state.worker = None
        if not thread.is_alive():
            control.close()


app = FastAPI(title="castline-worker", version=__version__, lifespan=lifespan)
app.state.worker = None
app.add_middleware(MetricsMiddleware)
if tracing_enabled():
    FastAPIInstrumentor.instrument_app(app)


class HealthResponse(BaseModel):
    status: str


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Liveness probe — returns 200 as long as the process is responding."""
    return HealthResponse(status="ok")


@app.get("/ready", response_model=HealthResponse)
def ready(response: Response) -> HealthResponse:
    """Readiness probe: 200 once control answered a claim call (200 or 204), else 503."""
    worker: Worker | None = app.state.worker
    if worker is None or not worker.ready.is_set():
        response.status_code = 503
        return HealthResponse(status="waiting for control")
    return HealthResponse(status="ready")


@app.get("/ping")
def ping() -> dict[str, str]:
    """Simple ping endpoint."""
    return {"pong": "castline-worker"}


@app.get("/metrics")
def metrics() -> Response:
    """Prometheus scrape endpoint."""
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)
