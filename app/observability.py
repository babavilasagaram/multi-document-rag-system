"""Application events contain fixed labels and metrics, never raw exceptions or payloads."""
import json
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from time import perf_counter
from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram
import psutil

from app.config import settings

registry = CollectorRegistry()
db_calls = Counter("rag_db_calls", "Application cursor calls (batches count once)", registry=registry)
capacity = Gauge("rag_capacity", "Process capacity readings", ["stage"], registry=registry)
pressure = Counter("rag_pressure", "Admission and cache outcomes", ["result"], registry=registry)
wait = Histogram("rag_wait_seconds", "Wait or first content duration", ["stage"], registry=registry,
                 buckets=(.001, .005, .01, .025, .05, .1, .25, .5, 1, 2, 5, 10, 30))
for outcome in ("cache_hit", "cache_miss", "query_busy", "owner_busy", "memory_busy",
                "embedding_busy", "pool_busy"):
    pressure.labels(outcome)
uploads = Counter("rag_upload_jobs", "Background indexing results", ["result"], registry=registry)
research_results = Counter("rag_research", "Research stream outcomes", ["result"], registry=registry)
page_views = Counter("rag_page_views", "Successful cited page requests", registry=registry)
for outcome in ("complete", "failed"):
    uploads.labels(outcome)
for outcome in ("cited", "uncited", "abstained", "limited", "error"):
    research_results.labels(outcome)
requests = Counter("rag_requests", "HTTP requests", ["route", "status"], registry=registry)
latency = Histogram("rag_request_seconds", "Request duration", ["route"], registry=registry,
                    buckets=(.01, .05, .1, .25, .5, 1, 2, 5, 10, 30, 60, 120))
stages = Histogram("rag_stage_seconds", "Pipeline stage duration", ["stage", "result"], registry=registry,
                   buckets=(.01, .05, .1, .25, .5, 1, 2, 5, 10, 30, 60, 120))
inflight = Gauge("rag_inflight", "Requests in progress", registry=registry)
budget_denials = Counter("rag_budget_denials", "Blocked generation attempts", ["scope"], registry=registry)
provider = Counter("rag_generation_attempts", "Groq attempts", ["result"], registry=registry)
Gauge("rag_process_rss_bytes", "Resident memory", registry=registry).set_function(
    lambda: psutil.Process().memory_info().rss
)

request_id = ContextVar("request_id", default=None)
logger = logging.getLogger("rag")
logger.setLevel(settings.log_level)
logger.propagate = False
if not logger.handlers:
    logger.addHandler(logging.StreamHandler())


def event(name, level=logging.INFO, **fields):
    logger.log(level, json.dumps({
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "level": logging.getLevelName(level), "event": name,
        "request_id": request_id.get(), **fields,
    }))


@contextmanager
def timed(stage):
    start = perf_counter()
    ok = False
    try:
        yield
        ok = True
    finally:
        elapsed = perf_counter() - start
        stages.labels(stage, "ok" if ok else "error").observe(elapsed)
        event(stage, logging.INFO if ok else logging.WARNING, success=ok,
              duration_ms=round(elapsed * 1000, 2))
