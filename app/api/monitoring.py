import asyncio
import logging
import os
import re
import secrets
from contextlib import asynccontextmanager, suppress

import httpx

from fastapi import APIRouter, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Gauge, generate_latest

from app.config import settings
from app.database.budget import daily_totals
from app.database.connection import start_pool, stop_pool
from app.observability import registry, event, provider
from prometheus_client import Counter

router = APIRouter()
server_errors = Counter("rag_server_errors", "All server failures", registry=registry)
for outcome in ("error", "unconfirmed", "reported"):
    provider.labels(outcome)


@router.get("/metrics", include_in_schema=False)
def metrics(request: Request):
    secret = settings.metrics_token and settings.metrics_token.get_secret_value()
    if not secret or len(secret) < 32:
        raise HTTPException(404, "Not found")
    supplied = request.headers.get("authorization", "")
    if not secrets.compare_digest(supplied.encode(), f"Bearer {secret}".encode()):
        raise HTTPException(401, "Unauthorized", headers={"WWW-Authenticate": "Bearer"})
    return Response(generate_latest(registry) + generate_latest(daily_registry()),
                    media_type=CONTENT_TYPE_LATEST)


def daily_registry():
    daily = CollectorRegistry()
    values = daily_totals()
    values["limit_tokens"] = settings.llm_daily_tokens
    for name, value in values.items():
        Gauge(f"rag_daily_{name}", "Application generation budget, UTC day", registry=daily).set(value)
    return daily


def payload():
    # Only fixed dimensions from the private registry may leave this process.
    lines = []
    try:
        sources = (registry, daily_registry())
    except Exception:
        event("metrics_budget_unavailable", logging.WARNING)
        sources = (registry,)
    lines.append(f"rag,job=rag-api budget_read_ok={len(sources)-1}")
    for source in sources:
        for family in source.collect():
            for sample in family.samples:
                if not sample.name.startswith("rag_") or sample.name.endswith("_created"):
                    continue
                if sample.labels.keys() - {"route", "status", "stage", "result", "scope", "le"}:
                    continue
                if any(not re.fullmatch(r"[A-Za-z0-9_./{}+-]+", v) for v in sample.labels.values()):
                    continue
                tags = "".join(f",{k}={v}" for k, v in sorted(sample.labels.items()))
                lines.append(f"rag,job=rag-api{tags} {sample.name[4:]}={sample.value}")
    return "\n".join(lines).encode()


def destination(env):
    match = re.fullmatch(r"https://prometheus-([a-z0-9-]+)\.grafana\.net/api/prom/push/?",
                         env.get("GRAFANA_METRICS_URL", ""))
    user = env.get("GRAFANA_METRICS_USER", "")
    token = env.get("GRAFANA_METRICS_TOKEN", "")
    if match and user.isdecimal() and token:
        return (f"https://influx-{match[1]}.grafana.net/api/v1/push/influx/write",
                {"Authorization": f"Bearer {user}:{token}", "Content-Type": "text/plain"})


def publish(url, headers):
    try:
        httpx.post(url, headers=headers, content=payload(), timeout=6,
                   follow_redirects=False).raise_for_status()
    except Exception:
        event("metrics_push_failed", logging.WARNING)


async def export_loop(target):
    while True:
        await asyncio.to_thread(publish, *target)
        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(app):
    # Explicit process opt-in prevents local .env credentials mixing test and live data.
    start_pool()
    task = None
    if os.getenv("GRAFANA_PUSH_ENABLED") == "1":
        target = destination(os.environ)
        if target:
            task = asyncio.create_task(export_loop(target))
        else:
            event("metrics_push_misconfigured", logging.WARNING)
    try:
        yield
    finally:
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        stop_pool()
