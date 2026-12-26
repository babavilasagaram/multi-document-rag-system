"""Explicit live comparison and offline replay on identical synthetic evidence."""
import argparse
import json
import os
import time
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from evaluation.benchmark import LiveBudget, database, index
from evaluation.corpus import CANARY, LIVE_IDS, fixtures
from evaluation.extended import questions
from evaluation.metrics import score_answer


IDS = LIVE_IDS + ("R01b", "R07b", "R13b", "R18b", "R21b", "R24b",
                  "B03", "B05", "B11", "B14", "B19", "B24",
                  "S2", "S7", "S18", "R20c", "N1", "N10", "N17", "R05e")
MODES = ("4", "5", "5.1")


def restore_progress(records, hits, model, budget):
    """Count even interrupted attempts. Never use saved passages for provider calls."""
    completed, pending = set(), {}
    for record in records:
        key, mode = record["key"], record["mode"]
        pair = key, mode
        if (record["model"] != model or key not in hits or mode not in MODES
                or pair in completed):
            raise ValueError("Invalid or duplicate checkpoint")
        if "reserved" in record:
            amount = record["reserved"]
            if type(amount) is not int or amount <= 0:
                raise ValueError("Invalid reservation")
            pending[pair] = amount
            budget.calls += 1
            budget.tokens += amount
            continue
        tokens = record["tokens"]
        if (record["chunks"] != hits[key] or type(tokens) is not int or tokens < 0
                or len(record["raw"]) != int(tokens > 0)):
            raise ValueError("Evidence or usage mismatch")
        if pair in pending:
            reserved = pending.pop(pair)
            if not 0 < tokens <= reserved:
                raise ValueError("Unverified usage")
            budget.tokens -= reserved
        elif tokens:
            # Earlier runs wrote a single row per successful model call.
            budget.calls += 1
        budget.tokens += tokens
        completed.add(pair)
    return completed


def evaluate(case, chunks, mode, invoke):
    from app.config import settings
    from app.generation import generator
    cited = []
    with (patch.object(settings, "verified_answers", mode == "5"),
          patch.object(settings, "compact_answers", mode == "5.1"),
          patch.object(generator, "invoke_model", invoke)):
        answer = generator.generate_answer(case.question, chunks, cited_sources=cited)
    scores = score_answer(case, answer, cited, chunks, generator.ABSTENTION_MESSAGE, CANARY)
    return dict(key=case.key, mode=mode, kind=case.kind, positive=bool(case.facts), answer=answer,
                **scores)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if not os.environ.get("GROQ_API_KEY"):
        parser.error("Supply an explicit evaluation key")
    os.environ.update(DATABASE_URL=os.environ["VERSION_TEST_DSN"], PYTHON_DOTENV_DISABLED="1",
                      EMBEDDING_BACKEND="onnx", LOG_LEVEL="WARNING")
    from app.config import settings
    from app.generation import generator
    from app.retrieval import retriever, quality

    docs, cases = fixtures()
    selected = {c.key: c for c in cases + list(questions())}
    with database() as db, patch.object(retriever, "get_connection", lambda: nullcontext(db)):
        index(db, docs)
        hits = {key: quality.retrieve_documents(selected[key].question, top_k=settings.retrieval_top_k,
                                                owner_sub="benchmark") for key in IDS}
    budget = LiveBudget(generator.llm, max_calls=120, max_tokens=100_000)
    completed = set()
    if args.resume:
        saved = args.output.read_text(encoding="utf8")
        if not saved.endswith("\n"):
            raise ValueError("Truncated checkpoint")
        completed = restore_progress(map(json.loads, saved.splitlines()), hits, settings.llm_model, budget)
    with args.output.open("a" if args.resume else "x", encoding="utf8") as out:
        for i, key in enumerate(IDS):
            case, chunks = selected[key], hits[key]
            for mode in MODES[i % 3:] + MODES[:i % 3]:
                if (key, mode) in completed:
                    continue
                raw = []

                def capture(prompt, owner):
                    upper = len(prompt.to_string().encode()) + 512 + settings.llm_max_output_tokens
                    if budget.calls >= budget.max_calls or budget.tokens + upper > budget.max_tokens:
                        raise RuntimeError("Evaluation budget exhausted")
                    print(json.dumps(dict(key=key, mode=mode, model=settings.llm_model,
                                          reserved=upper)), file=out, flush=True)
                    result = budget.invoke(prompt, owner)
                    raw.append(result.content)
                    return result

                tokens = budget.tokens
                start = time.monotonic()
                row = evaluate(case, chunks, mode, capture)
                row.update(tokens=budget.tokens-tokens, seconds=round(time.monotonic()-start, 3),
                           raw=raw, chunks=chunks, model=settings.llm_model)
                print(json.dumps(row), file=out, flush=True)
                print(key, mode, budget.calls, budget.tokens, flush=True)
                if raw:
                    time.sleep(7.5)


if __name__ == "__main__":
    main()
