import secrets

from fastapi import APIRouter, HTTPException, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Gauge, generate_latest

from app.config import settings
from app.database.budget import daily_totals
from app.observability import registry

router = APIRouter()


@router.get("/metrics", include_in_schema=False)
def metrics(request: Request):
    secret = settings.metrics_token and settings.metrics_token.get_secret_value()
    if not secret or len(secret) < 32:
        raise HTTPException(404, "Not found")
    supplied = request.headers.get("authorization", "")
    if not secrets.compare_digest(supplied.encode(), f"Bearer {secret}".encode()):
        raise HTTPException(401, "Unauthorized", headers={"WWW-Authenticate": "Bearer"})
    # Isolate each scrape so no partial values are shared between collectors.
    daily = CollectorRegistry()
    values = daily_totals()
    values["limit_tokens"] = settings.llm_daily_tokens
    for name, value in values.items():
        Gauge(f"rag_daily_{name}", "Application generation budget, UTC day", registry=daily).set(value)
    return Response(generate_latest(registry) + generate_latest(daily), media_type=CONTENT_TYPE_LATEST)
