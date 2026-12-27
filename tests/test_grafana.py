from threading import Event
from unittest.mock import Mock

from fastapi.testclient import TestClient
import httpx
import pytest

from app.api import main, monitoring
from scripts import grafana

ENV = {"GRAFANA_METRICS_URL": "https://prometheus-prod-1.grafana.net/api/prom/push",
       "GRAFANA_METRICS_USER": "123", "GRAFANA_METRICS_TOKEN": "private-test"}


def test_capacity_dashboard(monkeypatch):
    monkeypatch.setattr(monitoring, "daily_totals", lambda: {})
    data = monitoring.payload().decode()
    assert "db_calls_total=" in data and "capacity=" in data and "pressure_total=" in data
    panels = grafana.dashboard("test", "Capacity", grafana.CAPACITY)["panels"]
    assert len(panels) == 10
    assert all('job="rag-api"' in panel["targets"][0]["expr"] for panel in panels)


def test_quality_dashboard(monkeypatch):
    monkeypatch.setattr(monitoring, "daily_totals", lambda: {"helpful": 4, "unhelpful": 2})
    data = monitoring.payload().decode()
    for name in ("research_total", "upload_jobs_total", "page_views_total", "daily_helpful", "daily_unhelpful"):
        assert name + "=" in data
    panels = grafana.dashboard("test", "Quality", grafana.QUALITY)["panels"]
    assert len(panels) == 8
    for panel in panels:
        expr = panel["targets"][0]["expr"]
        assert 'job="rag-api"' in expr and "owner" not in expr


def test_push_is_private(monkeypatch):
    monkeypatch.setattr(monitoring, "daily_totals", lambda: {"charged_tokens": 12})
    TestClient(main.app).get("/sensitive-document?text=secret")
    data = monitoring.payload().decode()
    assert "rag,job=rag-api charged" not in data
    assert "rag,job=rag-api daily_charged_tokens=12" in data
    assert "server_errors_total=" in data and "request_seconds_bucket=" in data
    assert not any(v in data for v in ("sensitive-document", "secret", "private-test", "_created"))
    assert monitoring.destination(ENV)[0] == "https://influx-prod-1.grafana.net/api/v1/push/influx/write"
    assert not monitoring.destination({**ENV, "GRAFANA_METRICS_URL": ENV["GRAFANA_METRICS_URL"] + "@example.org"})
    assert not monitoring.destination({})


def test_export_failure_isolated(monkeypatch):
    sent = Event()

    def offline(url, **kwargs):
        assert not kwargs["follow_redirects"]
        assert b"budget_read_ok=0" in kwargs["content"]
        assert b"process_rss_bytes" in kwargs["content"]
        sent.set()
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(monitoring, "daily_totals", Mock(side_effect=RuntimeError))
    monkeypatch.setattr(httpx, "post", offline)
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("GRAFANA_PUSH_ENABLED", raising=False)
    with TestClient(main.app) as client:
        assert client.get("/health/live").status_code == 200
    assert not sent.is_set()
    monkeypatch.setenv("GRAFANA_PUSH_ENABLED", "1")
    with TestClient(main.app) as client:
        assert sent.wait(3)
        assert client.get("/health/live").status_code == 200


def test_provisioning_guardrails():
    for spec in grafana.RULES:
        rule = grafana.rule(*spec)
        assert rule["noDataState"] == "OK"
        assert rule["notification_settings"]["receiver"] == grafana.CONTACT
        assert "rag-api" in rule["data"][0]["model"]["expr"]

    def conflict(req):
        assert req.method == "GET"
        return httpx.Response(200, json={"title": "Unrelated folder"})

    with httpx.Client(base_url="https://test.invalid", transport=httpx.MockTransport(conflict)) as client:
        with pytest.raises(RuntimeError, match="Folder UID conflict"):
            grafana.install(client, "test@example.invalid")
