"""Read the hosted API's aggregate operational counters. No document requests."""
import os
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv
from prometheus_client.parser import text_string_to_metric_families

ORIGIN = "https://rag-workspace-api-bv.onrender.com"


def summarize(text):
    values = {}
    counts = {"requests": 0, "server_errors": 0, "limited": 0}
    for family in text_string_to_metric_families(text):
        for sample in family.samples:
            if sample.name == "rag_requests_total":
                code = sample.labels["status"]
                counts["requests"] += int(sample.value)
                if code.startswith("5"):
                    counts["server_errors"] += int(sample.value)
                if code == "429":
                    counts["limited"] += int(sample.value)
            elif sample.name.startswith("rag_daily_") or sample.name == "rag_process_rss_bytes":
                values[sample.name] = int(sample.value)
    limit = values["rag_daily_limit_tokens"]
    charged = values["rag_daily_charged_tokens"]
    attempts = values["rag_daily_attempts"]
    print(f"UTC day: {charged:,} / {limit:,} tokens charged, "
          f"{max(0, limit - charged):,} available")
    print(f"Provider: {values['rag_daily_input_tokens']:,} input, "
          f"{values['rag_daily_output_tokens']:,} output, "
          f"{attempts - values['rag_daily_reported']} unconfirmed or in flight")
    print(f"Worker: {values['rag_process_rss_bytes'] / 1024**2:.1f} MiB RSS, "
          f"{counts['requests']} requests, {counts['server_errors']} server errors, "
          f"{counts['limited']} rate or budget rejections since startup")
    if charged >= limit * .8:
        print("Warning: daily budget at or above 80%, or generation disabled.")
        return 2
    return 0


def main():
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", encoding="utf-8-sig")
    token = os.getenv("METRICS_TOKEN", "")
    if len(token) < 32:
        sys.exit("Set METRICS_TOKEN in your private environment.")
    with httpx.Client(base_url=ORIGIN, timeout=120, follow_redirects=False) as api:
        ready = api.get("/health/ready")
        ready.raise_for_status()
        if ready.json()["status"] != "ready":
            sys.exit("API is not ready.")
        response = api.get("/metrics", headers={"Authorization": f"Bearer {token}"})
        response.raise_for_status()
        return summarize(response.text)


if __name__ == "__main__":
    sys.exit(main())
