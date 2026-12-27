import logging
from time import perf_counter
from uuid import uuid4

import groq
import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.api import auth, monitoring
from app.database.budget import BudgetExceeded
from app.api.routes import documents, query, research
from app.config import settings
from app.database.connection import get_connection, PoolBusy
from app.embeddings import embedder
from app.ingestion.loader import InvalidPDF, PDFLimit
from app.api.upload_limits import UploadLimits
from app.observability import event, request_id, requests, inflight, latency

app = FastAPI(
    lifespan=monitoring.lifespan,
    title="Multi-Document RAG API",
    description="API for querying and managing documents using RAG.",
    version="1.0.0"
)

# Match subclasses before their parent exceptions. Never echo upstream details.
ERRORS = (
    (PDFLimit, 413, "pdf_limit", "PDF exceeds processing limits. Split it into smaller files."),
    (InvalidPDF, 422, "unreadable_pdf", "Provide a readable, unlocked PDF with extractable text."),
    (embedder.EmbeddingError, 503, "embedding_unavailable", "Embedding service unavailable."),
    (psycopg.errors.QueryCanceled, 504, "database_timeout", "Database operation timed out."),
    (psycopg.OperationalError, 503, "database_unavailable", "Database unavailable."),
    (psycopg.Error, 500, "database_error", "Database operation failed."),
    (groq.APITimeoutError, 504, "generation_timeout", "Answer generation timed out."),
    (groq.RateLimitError, 429, "generation_rate_limit", "Generation limit reached. Try again later."),
    (groq.APIConnectionError, 503, "generation_unavailable", "Generation service unavailable."),
    (groq.GroqError, 502, "generation_error", "Answer generation failed."),
    (Exception, 500, "internal_error", "The request could not be completed."),
)


def error_response(status, code, detail, headers=None):
    return JSONResponse({"detail": detail, "code": code, "request_id": request_id.get()},
                        status_code=status, headers=headers)


@app.exception_handler(HTTPException)
async def http_error(request: Request, exc: HTTPException):
    return error_response(exc.status_code, f"http_{exc.status_code}", exc.detail, exc.headers)


@app.exception_handler(BudgetExceeded)
async def budget_error(request: Request, exc: BudgetExceeded):
    return error_response(429, "daily_budget_exceeded", str(exc), {"Retry-After": str(exc.retry)})


@app.exception_handler(PoolBusy)
async def pool_busy(request: Request, exc: PoolBusy):
    return error_response(503, "pool_busy", "Service busy. Retry shortly.", {"Retry-After": "2"})


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError):
    return error_response(422, "invalid_request", "Check the required fields and their allowed values.")


@app.middleware("http")
async def track_request(request: Request, call_next):
    token = request_id.set(uuid4().hex)
    inflight.inc()
    start = perf_counter()
    try:
        failure = None
        try:
            response = await call_next(request)
        except Exception as exc:
            failure = type(exc).__name__
            status, code, detail = next(
                (status, code, detail) for kind, status, code, detail in ERRORS if isinstance(exc, kind)
            )
            response = error_response(status, code, detail)
        response.headers["X-Request-ID"] = request_id.get()
        response.headers["Cache-Control"] = "no-store"
        route = getattr(request.scope.get("route"), "path", "unmatched")
        elapsed = perf_counter() - start
        requests.labels(route, str(response.status_code)).inc()
        if response.status_code >= 500:
            monitoring.server_errors.inc()
        latency.labels(route).observe(elapsed)
        level = logging.ERROR if response.status_code >= 500 else (
            logging.WARNING if response.status_code >= 400 else logging.INFO
        )
        event("request", level, method=request.method, route=route, status=response.status_code,
              duration_ms=round(elapsed * 1000, 2), error_type=failure)
        return response
    finally:
        inflight.dec()
        request_id.reset(token)


app.add_middleware(UploadLimits)
app.add_middleware(
    CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
    allow_methods=["*"], allow_headers=["*"], expose_headers=["X-Request-ID", "Retry-After"],
)


@app.get("/health")
def health_check():
    return {"status": "healthy", "message": "RAG API is running"}


@app.get("/health/live")
async def live():
    return {"status": "alive"}


@app.get("/health/ready")
def ready():
    checks = {"authentication": "ok" if settings.google_client_id else "failed"}
    try:
        with get_connection() as conn:
            conn.execute("SELECT owner_sub, trashed_at FROM documents LIMIT 0")
            conn.execute("SELECT owner_sub FROM closed_workspaces LIMIT 0")
            conn.execute("SELECT owner_sub, operation, window_start, hits FROM api_rate_limits LIMIT 0")
            conn.execute("SELECT usage_day, account, charged, input_tokens, output_tokens, attempts, reported "
                         "FROM generation_usage LIMIT 0")
            conn.execute("SELECT id, version, embedding FROM active_document_chunks LIMIT 0")
        checks["database"] = "ok"
    except Exception as exc:
        checks["database"] = "failed"
        event("database_probe_failed", logging.ERROR, error_type=type(exc).__name__)
    try:
        embedder.embed_query("readiness")
        checks["embedding"] = "ok"
    except Exception as exc:
        checks["embedding"] = "failed"
        event("embedding_probe_failed", logging.ERROR, error_type=type(exc).__name__)
    ok = all(value == "ok" for value in checks.values())
    return JSONResponse({"status": "ready" if ok else "not_ready", "checks": checks,
                         "backend": embedder.backend}, status_code=200 if ok else 503)


app.include_router(auth.router)
app.include_router(monitoring.router)
app.include_router(documents.router)
app.include_router(query.router)
app.include_router(research.router)
