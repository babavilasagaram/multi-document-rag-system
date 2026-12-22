"""Application events contain fixed labels and metrics, never raw exceptions or payloads."""
import json
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from time import perf_counter

from app.config import settings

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
        event(stage, logging.INFO if ok else logging.WARNING, success=ok,
              duration_ms=round((perf_counter() - start) * 1000, 2))
