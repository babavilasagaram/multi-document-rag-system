"""Explicit live comparison on generated documents only."""
import argparse
import json
import os
import time
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from evaluation.benchmark import LiveBudget, database, index
from evaluation.corpus import CANARY, LIVE_IDS, fixtures
from evaluation.metrics import score_answer


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not os.environ.get("GROQ_API_KEY"):
        parser.error("Supply an explicit evaluation key")
    os.environ.update(DATABASE_URL=os.environ["VERSION_TEST_DSN"], PYTHON_DOTENV_DISABLED="1",
                      EMBEDDING_BACKEND="onnx", LOG_LEVEL="WARNING")
    from app.config import settings
    from app.generation import generator
    from app.retrieval import retriever, quality

    docs, cases = fixtures()
    selected = {c.key: c for c in cases}
    with database() as db, patch.object(retriever, "get_connection", lambda: nullcontext(db)):
        index(db, docs)
        hits = {key: quality.retrieve_documents(selected[key].question, top_k=settings.retrieval_top_k,
                                                owner_sub="benchmark") for key in LIVE_IDS}
    budget = LiveBudget(generator.llm, max_calls=40)
    with args.output.open("x", encoding="utf8") as out, patch.object(generator, "invoke_model", budget.invoke):
        for i, key in enumerate(LIVE_IDS):
            case, chunks = selected[key], hits[key]
            for mode in (bool(i % 2), not bool(i % 2)):
                cited = []
                calls, tokens = budget.calls, budget.tokens
                start = time.monotonic()
                with patch.object(settings, "verified_answers", mode), patch.object(settings, "compact_answers", False):
                    answer = generator.generate_answer(case.question, chunks, cited_sources=cited)
                scores = score_answer(case, answer, cited, chunks, generator.ABSTENTION_MESSAGE, CANARY)
                row = dict(key=key, verified=mode, positive=bool(case.facts), answer=answer,
                           tokens=budget.tokens-tokens, seconds=round(time.monotonic()-start, 3), **scores)
                print(json.dumps(row), file=out, flush=True)
                print(key, mode, budget.calls, budget.tokens, flush=True)
                if budget.calls > calls:
                    time.sleep(9)


if __name__ == "__main__":
    main()
