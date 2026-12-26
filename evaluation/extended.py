"""Additional questions against the frozen synthetic documents, with API defaults."""
from contextlib import nullcontext
from unittest.mock import patch

from evaluation.benchmark import database, index
from evaluation.corpus import Case, RECORDS, fixtures
from evaluation.metrics import averages, retrieval


def questions():
    for i, (site, item, value, rule, team, _) in enumerate(RECORDS, 1):
        name = f"R{i:02}.pdf"
        yield Case(f"S{i}", "combined", f"At {site}, give the {item} and the procedure.",
                   ((name, 1, value), (name, 2, rule)))
        yield Case(f"T{i}", "attribution", f"Which team is responsible for operations at {site}?",
                   ((name, 3, team),))
        yield Case(f"N{i}", "missing", f"Who was the previous manager of {site} before {team}?", ())


def measure():
    from app.config import settings
    from app.retrieval import quality, retriever

    scores, missed, admitted = [], [], []
    with database() as db, patch.object(retriever, "get_connection", lambda: nullcontext(db)):
        index(db, fixtures()[0])
        for case in questions():
            hits = quality.retrieve_documents(case.question, top_k=6, owner_sub="benchmark")
            if not hits or max(c["similarity"] for c in hits) < settings.similarity_threshold:
                hits = []
            if case.facts:
                metric = retrieval(case, hits, 6)
                scores.append(metric)
                if not metric["complete"]:
                    missed.append(case.key)
            elif hits:
                admitted.append(case.key)
    return dict(metrics=averages(scores), incomplete=missed, negatives_admitted=admitted)


if __name__ == "__main__":
    report = measure()
    print(report)
    if report["incomplete"]:
        raise SystemExit("Extended evidence regression")
