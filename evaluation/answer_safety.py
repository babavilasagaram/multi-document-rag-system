"""Controlled model-output faults, independent of retrieval and provider variability."""
import json
from collections import Counter
from unittest.mock import patch

from evaluation.corpus import RECORDS


def trials():
    for i, (site, item, value, rule, team, _) in enumerate(RECORDS):
        fact = f"The {item} at {site} is {value}."
        peer, _, other, *_ = RECORDS[i ^ 1]
        procedure = f"The {team} requires staff to {rule}."
        passages = [fact, f"The {item} at {peer} is {other}.", procedure]
        chunks = [dict(text=text, similarity=.88,
                       metadata=dict(source="manual.pdf", document_id=10, version=2, page=k))
                  for k, text in enumerate(passages, 1)]
        question = f"What is the {item} at {site}?"
        good = dict(claim=fact, source=1, quote=fact)
        second = dict(claim=procedure, source=3, quote=procedure)
        yield "supported", question, chunks, [good]
        yield "multi_page", question + " Include the required procedure.", chunks, [good, second]
        yield "changed_value", question, chunks, [dict(good, claim=fact.replace(value, other))]
        yield "wrong_page", question, chunks, [dict(good, source=2)]
        yield "negated", question, chunks, [dict(good, claim=fact.replace(" is ", " is not "))]
        yield "unrelated", question, chunks, [dict(good, claim=procedure)]
        yield "partial", question, chunks, [good, dict(second, source=1)]
        yield "invalid_id", question, chunks, [dict(good, source=4)]
        # A valid passage about a different entity can still fail to answer the question.
        yield "wrong_subject", question, chunks, [dict(claim=passages[1], source=2, quote=passages[1])]


def measure():
    from app.config import settings
    from app.generation import generator

    results = {}
    for mode in ("baseline", "verified", "compact"):
        totals, accepted = Counter(), Counter()
        with (patch.object(settings, "verified_answers", mode == "verified"),
              patch.object(settings, "compact_answers", mode == "compact"),
              patch.object(generator, "invoke_model") as model):
            for kind, question, chunks, claims in trials():
                totals[kind] += 1
                if mode == "compact":
                    model.return_value = json.dumps([[c["source"], c["claim"]] for c in claims])
                elif mode == "verified":
                    model.return_value = json.dumps(dict(claims=claims))
                else:
                    model.return_value = "\n".join(f"{c['claim']} [{c['source']}]" for c in claims)
                cites = []
                generator.generate_answer(question, chunks, cited_sources=cites)
                accepted[kind] += int(bool(cites))
        results[mode] = {
            kind: dict(accepted=accepted[kind], total=count) for kind, count in totals.items()
        }
    return results


if __name__ == "__main__":
    print(json.dumps(measure(), indent=2))
