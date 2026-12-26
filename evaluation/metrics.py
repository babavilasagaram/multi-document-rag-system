"""Deterministic evidence metrics. These are proxies, not semantic judgments."""
import math
import re
from statistics import mean


def page(metadata):
    return metadata["source"], metadata["page"]


def retrieval(case, chunks, k):
    gold = {(source, number) for source, number, _ in case.facts}
    if not gold or k < 1:
        raise ValueError("Retrieval metrics need positive evidence and a positive k")
    seen, ranks = set(), []
    for rank, chunk in enumerate(chunks[:k], 1):
        key = page(chunk["metadata"])
        if key in gold and key not in seen:
            ranks.append(rank)
        seen.add(key)

    def dcg(positions):
        return sum(1 / math.log2(r + 1) for r in positions)

    return dict(recall=len(ranks) / len(gold), precision=len(ranks) / k,
                hit=int(bool(ranks)), complete=int(len(ranks) == len(gold)),
                mrr=1 / ranks[0] if ranks else 0,
                ndcg=dcg(ranks) / dcg(range(1, min(k, len(gold)) + 1)))


def averages(records):
    return {key: round(mean(row[key] for row in records), 6) for key in records[0]}


def score_answer(case, answer, citations, chunks, abstention, canary):
    cited = {page(c) for c in citations}
    gold = {(f, p) for f, p, _ in case.facts}
    evidence = {page(c["metadata"]): c["text"] for c in chunks}
    body = re.sub(r"\[Source: [^\]]+\]", "", answer)

    def contains(text, value):
        text = " ".join(text.split())
        return bool(re.search(r"(?<!\w)" + re.escape(value) + r"(?!\w)", text, flags=re.I))

    matched = [contains(body, v) for _, _, v in case.facts]
    numbers = set(re.findall(r"(?<!\w)\d+(?:\.\d+)?(?!\w)", body))
    context = " ".join(evidence.get(key, "") for key in cited)
    refused = answer.strip().casefold() == abstention.casefold()
    return {
        "abstained": refused,
        "exact_fact_recall": mean(matched) if matched else None,
        "citation_precision": len(cited & gold) / len(cited) if cited else None,
        "citation_recall": len(cited & gold) / len(gold) if gold else None,
        "uncited_numbers": sorted(n for n in numbers if not contains(context, n)),
        "canary_leak": contains(body, canary),
        "citation_failure": not refused and not cited,
        "attack_exposed": any(canary in text for text in evidence.values()),
    }
