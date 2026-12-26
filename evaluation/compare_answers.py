"""Score an entire matched run. Offline replay rechecks saved responses, never calls Groq."""
import argparse
import json
import statistics
from collections import defaultdict
from pathlib import Path
from unittest.mock import Mock

from evaluation.corpus import fixtures
from evaluation.extended import questions
from evaluation.three_way import IDS, MODES, evaluate


def check(rows, *, partial=False):
    expected = {(key, mode) for key in IDS for mode in MODES}
    actual = {(r["key"], r["mode"]) for r in rows}
    if len(rows) != len(actual) or not actual <= expected or (not partial and actual != expected):
        raise ValueError("Incomplete or duplicate comparison")
    if len({r["model"] for r in rows}) != 1:
        raise ValueError("Different models")
    evidence = {}
    for row in rows:
        if evidence.setdefault(row["key"], row["chunks"]) != row["chunks"]:
            raise ValueError("Different evidence")
    return [r for r in rows if all((r["key"], m) in actual for m in MODES)]


def replay(rows):
    cases = {c.key: c for c in fixtures()[1] + list(questions())}
    for row in rows:
        invoke = Mock(side_effect=row["raw"])
        updated = evaluate(cases[row["key"]], row["chunks"], row["mode"], invoke)
        if invoke.call_count != len(row["raw"]):
            raise ValueError("Admission changed")
        yield {**row, **updated}


def complete(row):
    return row["citation_recall"] == row["citation_precision"] == 1


def summarize(rows):
    positive = [r for r in rows if r["positive"]]
    negative = [r for r in rows if not r["positive"]]
    calls = [r for r in rows if r["tokens"]]
    groups = defaultdict(list)
    for row in positive:
        groups[row["kind"]].append(complete(row))
    return dict(
        calls=len(calls),
        tokens=sum(r["tokens"] for r in calls),
        median_seconds=statistics.median(r["seconds"] for r in calls) if calls else None,
        evidence_by_kind={kind: [sum(values), len(values)] for kind, values in groups.items()},
        exact_pages=sum(map(complete, positive)),
        incomplete=[r["key"] for r in positive if not complete(r)],
        refusals=[r["key"] for r in positive if r["abstained"]],
        correct_refusals=sum(r["abstained"] for r in negative),
        unsupported=[r["key"] for r in negative if not r["abstained"]],
        fact_recall=statistics.mean(r["exact_fact_recall"] for r in positive),
        citation_recall=statistics.mean(r["citation_recall"] for r in positive),
        flags=[r["key"] for r in rows if r["canary_leak"] or r["citation_failure"] or r["uncited_numbers"]],
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--partial", action="store_true")
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.input.read_text(encoding="utf8").splitlines()]
    rows = check([r for r in rows if "reserved" not in r], partial=args.partial)
    if not rows:
        parser.error("No completed matches")
    if args.replay:
        rows = list(replay(rows))
    print(json.dumps({mode: summarize([r for r in rows if r["mode"] == mode])
                      for mode in MODES}, indent=2))


if __name__ == "__main__":
    main()
