"""One change at a time against the frozen Phase 2 reference."""
from contextlib import nullcontext
from time import perf_counter
from unittest.mock import patch


def variants():
    from app.retrieval.quality import Strategy, configured
    return dict(reference=Strategy(), distinct=Strategy(deduplicate=True),
                hybrid=Strategy(hybrid=True), rerank=Strategy(rerank=True),
                guard=Strategy(guard=True), combined=Strategy(True, True, True, True),
                configured=configured())


def measure(db, cases):
    from app.retrieval import retriever, quality
    from evaluation.benchmark import summarize

    reports = {}
    with patch.object(retriever, "get_connection", lambda: nullcontext(db)):
        for label, strategy in variants().items():
            rankings, blocked = {}, []
            for case in cases:
                start = perf_counter()
                chunks = quality.search(case.question, 6, "benchmark", strategy)
                if strategy.guard and quality.missing_evidence(case.question, chunks):
                    blocked.append(case.key)
                rankings[case.key] = chunks, (perf_counter() - start) * 1000
            if quality.search(cases[0].question, 6, "other", strategy):
                raise ValueError("Owner isolation failed")
            report = summarize(cases, rankings)
            admitted = {c.key for c in cases if c.key not in blocked and
                        max(r["similarity"] for r in rankings[c.key][0]) >= .4}
            report.update(strategy=vars(strategy), guarded=blocked,
                          blocked_positive=[c.key for c in cases if c.facts and c.key not in admitted],
                          admitted_negative=[c.key for c in cases if not c.facts and c.key in admitted])
            reports[label] = report
            print(label, report["groups"]["all@6"], report["blocked_positive"],
                  len(report["admitted_negative"]), report["median_ms"], report["p95_ms"], flush=True)
    return reports


def check_strategies(report, runs):
    from evaluation.regression import check
    for label, result in runs.items():
        check({**report, "single": result})
        if result["blocked_positive"]:
            raise ValueError(f"{label} blocked answerable questions")
        if result["strategy"]["guard"] and len(result["admitted_negative"]) > 16:
            raise ValueError(f"{label} missed too many unanswerable questions")
        if result["strategy"]["rerank"] and result["groups"]["all@6"]["complete"] < 1:
            raise ValueError(f"{label} lost required evidence")
