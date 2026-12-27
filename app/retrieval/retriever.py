
from collections import OrderedDict
from hashlib import sha256
from threading import Lock
from time import monotonic

from app.capacity import embedding_slot
from app.config import settings
from app.observability import pressure, capacity
from app.database.connection import get_connection
from app.embeddings.embedder import embed_query


_cache = OrderedDict()
_lock = Lock()


def query_vector(query, owner):
    # Only embeddings are cached. Every search still reads current owner and version filters.
    limit = settings.query_cache_size
    if not limit or not owner:
        with embedding_slot():
            return embed_query(query)
    key = (sha256(owner.encode()).digest(), sha256(query.encode()).digest())
    with _lock:
        item = _cache.pop(key, None)
        if item and item[0] > monotonic():
            _cache[key] = item
            pressure.labels("cache_hit").inc()
            return item[1]
    pressure.labels("cache_miss").inc()
    with embedding_slot():
        vector = tuple(embed_query(query))
    with _lock:
        _cache[key] = monotonic() + settings.query_cache_seconds, vector
        while len(_cache) > limit:
            _cache.popitem(last=False)
        capacity.labels("cache_entries").set(len(_cache))
    return vector


def retrieve_documents(query, top_k=3, *, owner_sub=None):

    query_embedding = query_vector(query, owner_sub)
    vector = "[" + ",".join(map(str, query_embedding)) + "]"

    with get_connection() as conn:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                id,
                content,
                metadata || jsonb_build_object('source', original_filename,
                    'document_id', document_id, 'version', version),
                1 - (embedding <=> %s::vector) AS similarity
                FROM active_document_chunks a
                WHERE EXISTS (SELECT 1 FROM documents d WHERE d.document_id = a.document_id
                              AND d.owner_sub IS NOT DISTINCT FROM %s)
                ORDER BY embedding <=> %s::vector, id
                LIMIT %s;
                """,
                (vector, owner_sub, vector, top_k)
            )

            results = cursor.fetchall()

    return [
        {
            "id": row[0],
            "text": row[1],
            "metadata": row[2],
            "similarity": float(row[3])
        }
        for row in results
    ]




def retrieve_multi_query(
    queries,
    top_k_per_query=5,
    final_k=10,
    rrf_k=60, *, owner_sub=None
):
    # Basic input validation
    if not queries:
        raise ValueError("At least one query is required.")

    if top_k_per_query <= 0 or final_k <= 0:
        raise ValueError("top_k_per_query and final_k must be positive.")

    if rrf_k <= 0:
        raise ValueError("rrf_k must be positive.")

    # Remove duplicate queries while preserving order
    unique_queries = list(dict.fromkeys(
        query.strip() for query in queries if query.strip()
    ))

    if not unique_queries:
        raise ValueError("No valid queries provided.")

    fused_chunks = {}

    for query in unique_queries:

        results = retrieve_documents(
            query,
            top_k=top_k_per_query, owner_sub=owner_sub
        )

        for rank, chunk in enumerate(results, start=1):

            # Use database ID as unique chunk identity
            key = chunk["id"]

            if key not in fused_chunks:
                fused_chunks[key] = {
                    **chunk,
                    "rrf_score": 0.0,
                    "best_rank": rank
                }

            fused_chunks[key]["rrf_score"] += (
                1 / (rrf_k + rank)
            )

            fused_chunks[key]["best_rank"] = min(
                fused_chunks[key]["best_rank"],
                rank
            )

            fused_chunks[key]["similarity"] = max(
                fused_chunks[key]["similarity"],
                chunk["similarity"]
            )

    ranked_chunks = sorted(
        fused_chunks.values(),
        key=lambda x: (
            -x["rrf_score"],
            x["best_rank"],
            -x["similarity"],
            x["id"]
        )
    )

    return ranked_chunks[:final_k]
