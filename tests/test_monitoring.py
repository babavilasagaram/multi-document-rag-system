from unittest.mock import Mock

import groq
import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from prometheus_client.parser import text_string_to_metric_families
from pydantic import SecretStr

from app.api import main, monitoring
from app.config import settings
from app.database import budget
from app.generation import generator


def test_metrics_authorization_and_privacy(monkeypatch):
    client = TestClient(main.app)
    totals = Mock(return_value={"charged_tokens": 123})
    monkeypatch.setattr(monitoring, "daily_totals", totals)
    monkeypatch.setattr(settings, "metrics_token", None)
    assert client.get("/metrics").status_code == 404
    token = "private-monitoring-secret" * 2
    monkeypatch.setattr(settings, "metrics_token", SecretStr(token))
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"Authorization": "Bearer bad"}).status_code == 401
    totals.assert_not_called()
    client.get("/private-path-value?question=private-message")
    res = client.get("/metrics", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200 and res.headers["cache-control"] == "no-store"
    assert all(s not in res.text for s in (token, "private-path-value", "private-message"))
    assert "rag_daily_charged_tokens 123.0" in res.text
    assert "rag_process_rss_bytes" in res.text and "rag_request_seconds_bucket" in res.text
    assert list(text_string_to_metric_families(res.text))


def test_every_retry_needs_budget(monkeypatch):
    monkeypatch.setattr(settings, "llm_max_retries", 1)
    monkeypatch.setattr(generator, "sleep", lambda _: None)
    reserve = Mock(side_effect=["today", budget.BudgetExceeded(20)])
    monkeypatch.setattr(budget, "reserve", reserve)
    llm = Mock()
    llm.invoke.side_effect = groq.APITimeoutError(request=httpx.Request("POST", "https://example.invalid"))
    monkeypatch.setattr(generator, "llm", llm)
    rendered = generator.prompt.invoke({"context": "test", "question": "sample"})
    with pytest.raises(budget.BudgetExceeded):
        generator.invoke_model(rendered, "123")
    assert llm.invoke.call_count == 1 and reserve.call_count == 2
    assert reserve.call_args.args[1] > settings.llm_max_output_tokens


def test_settlement_failure_never_repeats_generation(monkeypatch):
    monkeypatch.setattr(budget, "reserve", Mock(return_value="today"))
    monkeypatch.setattr(budget, "settle", Mock(side_effect=psycopg.OperationalError("offline")))
    llm = Mock()
    llm.invoke.return_value = AIMessage(content="answer")
    monkeypatch.setattr(generator, "llm", llm)
    rendered = generator.prompt.invoke({"context": "test", "question": "sample"})
    assert generator.invoke_model(rendered, "123").content == "answer"
    llm.invoke.assert_called_once()
