"""Install the RAG dashboards and email rules on an empty Grafana Cloud stack."""
import argparse
import os
import re

import httpx
from dotenv import dotenv_values

SOURCE = "grafanacloud-prom"
FOLDER = "rag-render"
CONTACT = "RAG operations"
JOB = '{job="rag-api"}'
P95 = ('histogram_quantile(0.95, sum by (le) (rate('
       'rag_request_seconds_bucket{job="rag-api",route="/query"}[5m])))')
ERRORS = f"sum(increase(rag_server_errors_total{JOB}[5m]))"
PROVIDER = ('sum(increase(rag_generation_attempts_total'
            '{job="rag-api",result=~"unconfirmed|error"}[10m]))')
BUDGET = f"100 * rag_daily_charged_tokens{JOB} / (rag_daily_limit_tokens{JOB} > 0)"
RSS = f"rag_process_rss_bytes{JOB}"
READ = f"rag_budget_read_ok{JOB}"

HEALTH = [
    ("Requests per minute · 5m average", "short",
     '60 * sum by (status) (rate(rag_requests_total{job="rag-api",route!~"/health.*|/metrics"}[5m]))', "HTTP {{status}}"),
    ("Server errors · 5m estimate", "short", ERRORS, "5xx"),
    ("Query duration · p95", "s", P95, "95th percentile"),
    ("Pipeline duration · p95", "s",
     f"histogram_quantile(0.95, sum by (stage, le) (rate(rag_stage_seconds_bucket{JOB}[5m])))", "{{stage}}"),
    ("Resident memory", "bytes", RSS, "API process"),
    ("Requests in progress · sampled", "short", f"rag_inflight{JOB}", "Concurrent"),
]
USAGE = [
    ("UTC daily budget used", "percent", BUDGET, "Charged including reservations"),
    ("Tokens charged today", "short", f"rag_daily_charged_tokens{JOB}", "Charged"),
    ("Tokens reported today", "short",
     '{job="rag-api",__name__=~"rag_daily_(input|output)_tokens"}', "{{__name__}}"),
    ("Provider attempts today", "short",
     '{job="rag-api",__name__=~"rag_daily_(attempts|reported)"}', "{{__name__}}"),
    ("Provider errors and unconfirmed calls · 10m estimate", "short", PROVIDER, "Attempts"),
    ("Budget read successful · 1 = yes", "short", READ, "Database read"),
]
QUALITY = [
    ("Helpful share of rated answers today · UTC", "percent",
     f"100 * rag_daily_helpful{JOB} / ((rag_daily_helpful{JOB} + rag_daily_unhelpful{JOB}) > 0)", "Helpful"),
    ("Current ratings today · UTC", "short",
     '{job="rag-api",__name__=~"rag_daily_(helpful|unhelpful)"}', "{{__name__}}"),
    ("Research outcomes · 1h estimate", "short",
     f"sum by (result) (increase(rag_research_total{JOB}[1h]))", "{{result}}"),
    ("Abstention share of final answers · 1h", "percent",
     '100 * sum(increase(rag_research_total{job="rag-api",result="abstained"}[1h])) / '
     '(sum(increase(rag_research_total{job="rag-api",result=~"cited|uncited|abstained"}[1h])) > 0)', "Abstained"),
    ("Page previews · 1h estimate", "short", f"sum(increase(rag_page_views_total{JOB}[1h]))", "Views"),
    ("Background indexing · 1h estimate", "short",
     f"sum by (result) (increase(rag_upload_jobs_total{JOB}[1h]))", "{{result}}"),
    ("Research stream duration · p95", "s",
     'histogram_quantile(0.95, sum by (le) (rate(rag_stage_seconds_bucket'
     '{job="rag-api",stage="research_stream"}[15m])))', "95th percentile"),
    USAGE[1],
]
CAPACITY = [
    ("Database connections and waiters", "short",
     'rag_capacity{job="rag-api",stage=~"pool_size|pool_available|requests_waiting"}', "{{stage}}"),
    ("Active research and outstanding uploads", "short",
     'rag_capacity{job="rag-api",stage=~"queries|upload_outstanding"}', "{{stage}}"),
    ("Admission waits and first content · p95", "s",
     f"histogram_quantile(0.95, sum by (stage,le) (rate(rag_wait_seconds_bucket{JOB}[5m])))", "{{stage}}"),
    ("Capacity rejections · 5m estimate", "short",
     'sum by (result) (increase(rag_pressure_total{job="rag-api",result=~".*_busy"}[5m]))', "{{result}}"),
    ("Embedding cache hit rate", "percent",
     '100 * sum(rate(rag_pressure_total{job="rag-api",result="cache_hit"}[5m])) / '
     '(sum(rate(rag_pressure_total{job="rag-api",result=~"cache_hit|cache_miss"}[5m])) > 0)', "Hit rate"),
    ("Cached query vectors", "short", 'rag_capacity{job="rag-api",stage="cache_entries"}', "Vectors"),
    ("Database cursor calls per second", "short", f"sum(rate(rag_db_calls_total{JOB}[5m]))", "Calls"),
    HEALTH[0], HEALTH[3], HEALTH[4],
]
RULES = [
    ("pressure", "Repeated capacity rejections",
     'sum(increase(rag_pressure_total{job="rag-api",result=~".*_busy"}[5m]))', "gte", 5, "1m"),
    ("budget", "Daily budget at 80% or higher", BUDGET, "gte", 80, "2m"),
    ("errors", "Five or more estimated server errors in 5m", ERRORS, "gte", 5, "0s"),
    ("latency", "Query p95 above 15 seconds", P95, "gt", 15, "5m"),
    ("provider", "Three or more estimated provider failures or unconfirmed calls in 10m",
     PROVIDER, "gte", 3, "0s"),
    ("read", "Cannot read the daily budget", READ, "lt", 1, "2m"),
    ("memory", "Resident memory above 450 MiB", RSS, "gt", 450 * 1024**2, "3m"),
]


def dashboard(uid, title, charts):
    panels = []
    for i, (name, unit, query, legend) in enumerate(charts):
        panels.append({
            "id": i + 1, "type": "timeseries", "title": name,
            "datasource": {"uid": SOURCE, "type": "prometheus"},
            "targets": [{"refId": "A", "expr": query, "legendFormat": legend, "range": True}],
            "gridPos": {"x": i % 2 * 12, "y": i // 2 * 9, "w": 12, "h": 9},
            "fieldConfig": {"defaults": {"unit": unit, "min": 0,
                "custom": {"fillOpacity": 12, "lineWidth": 2, "spanNulls": False}}},
            "options": {"legend": {"displayMode": "table", "calcs": ["lastNotNull", "max"]}},
        })
    return {"uid": uid, "title": title, "schemaVersion": 39, "panels": panels,
            "tags": ["rag", "render"], "timezone": "utc", "refresh": "1m",
            "time": {"from": "now-6h", "to": "now"},
            "description": "Samples arrive while Render runs. Gaps may indicate sleep or failed exports."}


def rule(key, title, query, op, value, delay):
    return {
        "uid": "rag-" + key, "title": "RAG · " + title, "folderUID": FOLDER,
        "ruleGroup": "Render API", "for": delay, "condition": "B",
        "noDataState": "OK", "execErrState": "Error",
        "notification_settings": {"receiver": CONTACT},
        "annotations": {"summary": title}, "labels": {"service": "rag-api"},
        "data": [
            {"refId": "A", "datasourceUid": SOURCE, "relativeTimeRange": {"from": 600, "to": 0},
             "model": {"refId": "A", "expr": query, "instant": True, "range": False,
                       "datasource": {"type": "prometheus", "uid": SOURCE}}},
            {"refId": "B", "datasourceUid": "__expr__", "relativeTimeRange": {"from": 0, "to": 0},
             "model": {"refId": "B", "type": "threshold", "expression": "A",
                       "datasource": {"type": "__expr__", "uid": "__expr__"},
                       "conditions": [{"type": "query", "query": {"params": ["B"]},
                                       "reducer": {"type": "last", "params": []},
                                       "operator": {"type": "and"},
                                       "evaluator": {"type": op, "params": [value]}}]}},
        ],
    }


def install(client, email):
    def request(method, path, data=None):
        response = client.request(method, "/api/" + path, json=data)
        if method == "GET" and response.status_code == 404:
            return None
        if not response.is_success:
            raise RuntimeError(f"{method} {path}: HTTP {response.status_code}")
        return response.json()

    if not request("GET", "datasources/uid/" + SOURCE):
        raise RuntimeError("Missing Grafana Cloud Prometheus data source")
    folder = request("GET", "folders/" + FOLDER)
    if not folder:
        request("POST", "folders", {"uid": FOLDER, "title": "RAG on Render"})
    elif folder["title"] != "RAG on Render":
        raise RuntimeError("Folder UID conflict")
    for uid, title, charts in (("rag-health", "RAG · API health", HEALTH),
                               ("rag-usage", "RAG · Groq usage", USAGE),
                               ("rag-quality", "RAG · Research quality", QUALITY),
                               ("rag-capacity", "RAG · Capacity", CAPACITY)):
        existing = request("GET", "dashboards/uid/" + uid)
        if not existing:
            request("POST", "dashboards/db", {"dashboard": dashboard(uid, title, charts),
                                              "folderUid": FOLDER, "overwrite": False})
        elif existing["meta"]["folderUid"] != FOLDER or existing["dashboard"]["title"] != title:
            raise RuntimeError("Dashboard UID conflict")
    base = "v1/provisioning/"
    contacts = request("GET", base + "contact-points")
    matches = [c for c in contacts if c["name"] == CONTACT or c["uid"] == "rag-email"]
    if not matches:
        request("POST", base + "contact-points", {
            "uid": "rag-email", "name": CONTACT, "type": "email", "settings": {"addresses": email}})
    elif (len(matches) != 1 or matches[0]["name"] != CONTACT or matches[0]["uid"] != "rag-email"
          or matches[0]["type"] != "email" or matches[0]["settings"]["addresses"] != email):
        raise RuntimeError("Contact conflict, refusing to route alerts")
    for spec in RULES:
        item = rule(*spec)
        current = request("GET", base + "alert-rules/" + item["uid"])
        if not current:
            current = request("POST", base + "alert-rules", item)
        if (current["folderUID"] != FOLDER or current["title"] != item["title"]
                or current.get("notification_settings", {}).get("receiver") != CONTACT):
            raise RuntimeError("Check existing rule and routing: " + item["uid"])
        print(item["uid"], "configured")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", required=True)
    args = parser.parse_args()
    env = {**dotenv_values(".env", encoding="utf-8-sig"), **os.environ}
    url = env["GRAFANA_URL"].rstrip("/")
    if not re.fullmatch(r"https://[a-zA-Z0-9-]+\.grafana\.net", url):
        parser.error("Expected a Grafana Cloud stack URL")
    with httpx.Client(base_url=url, timeout=30, headers={
        "Authorization": "Bearer " + env["GRAFANA_SERVICE_TOKEN"]
    }) as client:
        install(client, args.email)
