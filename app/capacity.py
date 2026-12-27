"""Bound model work per worker. Never put owner IDs into metrics."""
from collections import Counter
from contextlib import contextmanager
from threading import BoundedSemaphore, Lock
from time import perf_counter

import psutil
from fastapi import HTTPException

from app.config import settings
from app.observability import capacity, pressure, wait

_lock = Lock()
_owners = Counter()
_embeddings = BoundedSemaphore(settings.embedding_slots)
_process = psutil.Process()


def reject(reason):
    pressure.labels(reason).inc()
    raise HTTPException(503, "Service busy. Please retry shortly.", headers={"Retry-After": "2"})


def check_memory():
    if settings.admission_rss_mib and _process.memory_info().rss >= settings.admission_rss_mib * 1024**2:
        reject("memory_busy")


@contextmanager
def query_slot(owner):
    check_memory()
    with _lock:
        if _owners[owner] >= settings.owner_slots:
            reject("owner_busy")
        if _owners.total() >= settings.query_slots:
            reject("query_busy")
        _owners[owner] += 1
        capacity.labels("queries").inc()
    try:
        yield
    finally:
        with _lock:
            _owners[owner] -= 1
            if not _owners[owner]:
                del _owners[owner]
            capacity.labels("queries").dec()


@contextmanager
def embedding_slot():
    start = perf_counter()
    if not _embeddings.acquire(timeout=2):
        reject("embedding_busy")
    wait.labels("embedding").observe(perf_counter() - start)
    try:
        yield
    finally:
        _embeddings.release()
