"""Run once per authorization with a new output file, using synthetic PDFs only."""
import argparse
import json
import os
from contextlib import nullcontext
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import patch

import httpx

from evaluation.benchmark import database, index, LiveBudget
from evaluation.holdout import DOCS, CASES
from evaluation.three_way import evaluate


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--start-at", choices=[c.key for c in CASES], default=CASES[0].key)
    args = parser.parse_args()
    if not os.environ.get("GROQ_API_KEY"):
        parser.error("Explicit Groq key required")
    os.environ.update(PYTHON_DOTENV_DISABLED="1", DATABASE_URL=os.environ["VERSION_TEST_DSN"],
                      EMBEDDING_BACKEND="onnx", LOG_LEVEL="WARNING")
    from app.generation import generator
    from app.retrieval import quality, retriever
    from app.config import settings

    with database() as db, patch.object(retriever, "get_connection", lambda: nullcontext(db)):
        index(db, DOCS)
        hits = {c.key: quality.retrieve_documents(c.question, settings.retrieval_top_k,
                                                  owner_sub="benchmark") for c in CASES}
    remaining = None

    def record_limit(response):
        nonlocal remaining
        value = response.headers.get("x-ratelimit-remaining-requests")
        remaining = int(value) if value and value.isdigit() else None

    with httpx.Client(event_hooks={"response": [record_limit]}) as client, args.output.open("x") as out:
        model = generator.ChatGroq(model=settings.llm_model, api_key=os.environ["GROQ_API_KEY"],
                                   temperature=settings.llm_temperature, max_retries=0, http_client=client,
                                   max_tokens=settings.llm_max_output_tokens, timeout=settings.llm_timeout_seconds)
        budget = LiveBudget(model, max_calls=32, max_tokens=80_000)
        for i, case in enumerate(CASES):
            if case.key < args.start_at:
                continue
            # Reserve at least three daily requests for the interactive test.
            if remaining is not None and remaining < 5:
                print("Stopping before next pair to preserve interactive quota", flush=True)
                break
            # The historical 5.1 selector runs the current compact verifier (5.2).
            for mode in (("4", "5.1") if i % 2 == 0 else ("5.1", "4")):
                start = monotonic()
                before = budget.tokens
                row = evaluate(case, hits[case.key], mode, budget.invoke)
                row.update(mode="4" if mode == "4" else "5.2", seconds=round(monotonic()-start, 3),
                           tokens=budget.tokens-before, model=settings.llm_model,
                           evidence=[(h["metadata"]["source"], h["metadata"]["page"]) for h in hits[case.key]])
                print(json.dumps(row), file=out, flush=True)
                print(case.key, row["mode"], budget.calls, budget.tokens, remaining, flush=True)
                if row["tokens"]:
                    sleep(8)


if __name__ == "__main__":
    main()
