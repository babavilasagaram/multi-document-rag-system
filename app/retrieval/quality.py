"""Bounded, owner-scoped candidate selection. Keep cosine separate from ranking features."""
import re
from collections import defaultdict
from dataclasses import dataclass

from app.retrieval import retriever


@dataclass(frozen=True)
class Strategy:
    deduplicate: bool = False
    hybrid: bool = False
    rerank: bool = False
    guard: bool = False


STOP = set("a an the and at by of for in is it its on to from give do what how who which with are was be that this or both".split())


def terms(text):
    return [w for w in re.findall(r"\w+", text.casefold()) if w not in STOP and len(w) <= 64]


# Both branches share the same snapshot, current-version view and ownership check.
# The lexical branch searches beyond the vector shortlist. No schema change required.
SCOPED = """
WITH scoped AS NOT MATERIALIZED (
    SELECT a.id, a.content, a.metadata || jsonb_build_object(
           'source', a.original_filename, 'document_id', a.document_id, 'version', a.version) AS meta,
           1 - (a.embedding <=> %(vector)s::vector) AS cosine, d.content_hash
    FROM active_document_chunks a JOIN documents d ON d.document_id = a.document_id
    WHERE d.owner_sub IS NOT DISTINCT FROM %(owner)s
      AND (%(documents)s::bigint[] IS NULL OR a.document_id = ANY(%(documents)s::bigint[]))
)
(SELECT *, 0::real AS lexical FROM scoped ORDER BY cosine DESC, id LIMIT %(pool)s)
"""
LEXICAL = """
UNION ALL
(SELECT s.*, ts_rank(to_tsvector('english', s.content), q, 32) AS lexical
 FROM scoped s CROSS JOIN websearch_to_tsquery('english', %(words)s) q
 WHERE to_tsvector('english', s.content) @@ q
 ORDER BY lexical DESC, id LIMIT %(pool)s)
"""


def candidates(question, top_k, owner, hybrid, document_ids=None):
    vector = retriever.query_vector(question, owner)
    words = list(dict.fromkeys(terms(question)))[:32] if hybrid else []
    params = dict(vector="[" + ",".join(map(str, vector)) + "]", owner=owner,
                  words=" OR ".join(words), pool=max(60, top_k))
    params["documents"] = document_ids
    with retriever.get_connection() as db:
        rows = db.execute(SCOPED + (LEXICAL if words else ""), params).fetchall()
    found = {}
    for key, text, meta, cosine, digest, lexical in rows:
        if key not in found or lexical > found[key]["lexical"]:
            found[key] = dict(id=key, text=text, metadata=meta, similarity=float(cosine),
                              digest=digest, lexical=float(lexical))
    return list(found.values())


def select(question, rows, top_k, strategy):
    # Reward query terms covered together across chunks of one active version.
    wanted = set(terms(question)[:32])
    matched, coverage = {}, defaultdict(set)
    if strategy.rerank and wanted:
        for row in rows:
            m = row["metadata"]
            doc = (m["document_id"], m["version"])
            hits = wanted.intersection(terms(row["text"]))
            coverage[doc].update(hits)
            matched[row["id"]] = doc, hits

    # Long passages can score highly merely by repeating common terms.
    # Give lexical ranking more influence for codes and numbers.
    lexical_cap = .10 if any(any(c.isdigit() for c in w) for w in wanted) else .015

    def score(row):
        value = row["similarity"]
        if strategy.hybrid:
            value += lexical_cap * min(1, 8 * row["lexical"])
        if matched:
            doc, hits = matched[row["id"]]
            if hits:
                value += (.08 * len(hits) + .12 * len(coverage[doc])) / len(wanted)
        return -value, -row["similarity"], row["id"]

    seen, chosen = set(), []
    for row in sorted(rows, key=score):
        identity = row["digest"], row["metadata"]["page"], row["text"]
        if strategy.deduplicate and identity in seen:
            continue
        seen.add(identity)
        chosen.append({k: row[k] for k in ("id", "text", "metadata", "similarity")})
        if len(chosen) == top_k:
            break
    return chosen


# Require evidence of the requested type for weak, explicit price/date lookups.
# Avoid a blanket lexical match requirement on paraphrased or multilingual queries.
PRICE = re.compile(r"\b(price|cost|fee|rent|fare|tuition|salary|salaries|revenue)\b", re.I)
MONEY = re.compile(r"[$€£¥₹]|\b(usd|eur|inr|gbp|dollars?|rupees?|euros?|pounds?|free|complimentary|"
                   r"waived|no charge|charges?|paid|pay|income|wages?|rates?|amount|tariff)\b", re.I)
DATE = re.compile(r"\b(date|year)\b", re.I)
CALENDAR = re.compile(r"\b\d{4}\b|\d[./-]\d|\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\b|"
                      r"\b(today|tomorrow|yesterday|week|month|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", re.I)


def missing_evidence(question, chunks):
    if not chunks or max(c["similarity"] for c in chunks) >= .65:
        return False
    if not re.match(r"^what (is|was|are|were)\b", question.strip(), re.I):
        return False
    if re.search(r"\b(and|or)\b|[,;]|\?.*\w", question, re.I):
        return False
    context = " ".join(c["text"] for c in chunks)
    if re.search(PRICE.pattern + r"\s+(of|at|for)\b", question, re.I):
        return not (PRICE.search(context) or MONEY.search(context))
    if re.search(DATE.pattern + r"\s+(of|at|for)\b", question, re.I):
        return not (DATE.search(context) or CALENDAR.search(context))
    return False


def search(question, top_k, owner_sub, strategy):
    if not (strategy.deduplicate or strategy.hybrid or strategy.rerank):
        return retriever.retrieve_documents(question, top_k, owner_sub=owner_sub)
    return select(question, candidates(question, top_k, owner_sub, strategy.hybrid), top_k, strategy)


def configured():
    from app.config import settings
    return Strategy(settings.retrieval_deduplicate, settings.retrieval_hybrid,
                    settings.retrieval_rerank, settings.retrieval_guard)


def retrieve_documents(query, top_k=6, *, owner_sub=None, document_ids=None):
    strategy = configured()
    if document_ids is None:
        chunks = search(query, top_k, owner_sub, strategy)
    else:
        pool = candidates(query, top_k, owner_sub, strategy.hybrid, document_ids)
        chunks = select(query, pool, top_k, strategy)
    return [] if strategy.guard and missing_evidence(query, chunks) else chunks
