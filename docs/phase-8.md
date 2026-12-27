# Phase 8 performance and scalability

## Deployment boundaries

Use the Phase 7 schema. No new production index or migration is required. Keep a single API worker because upload scheduling and conversation state are process-local. No hosted cache, additional service, paid tier or provider call is needed for these experiments. The ONNX model, batch size, rankings and prompts are unchanged.

| Setting | Initial value | Purpose |
| --- | ---: | --- |
| DB_POOL_SIZE | 2 | Start a bounded psycopg pool during FastAPI lifespan. Set 0 for direct connections. |
| DB_POOL_WAIT_SECONDS | 2 | Wait limit for a pool checkout. Up to 16 callers can wait. |
| QUERY_CACHE_SIZE | 0 | Opt in to an in-process LRU of query vectors. Maximum 1,024 entries. |
| QUERY_CACHE_SECONDS | 120 | Lifetime from insertion. Expired entries cannot be reused. |
| BULK_COPY | false | Use PostgreSQL COPY for writes of 32 or more chunks inside the existing transaction. |
| QUERY_SLOTS | 8 | Shared limit for regular and streamed research, including provider time. |
| OWNER_SLOTS | 3 | Maximum simultaneous research requests for one identity. |
| EMBEDDING_SLOTS | 2 | Concurrent search embedding computations, with a two-second wait. Uploads retain the existing serialized PDF worker. |
| ADMISSION_RSS_MIB | 0 | Optional process RSS threshold for new research and uploads. Disabled until measured on the deployment host. |

Connection checkout checks liveness and applies transaction-local statement timeouts. Prepared statement caching is disabled in pooled mode. Success commits and exceptions roll back. The application uses explicit owner predicates on every private read. The pool starts empty and retires idle connections. It is independent of the provider's pool. Check total upstream connection limits and measure over the actual network before rollout.

The vector cache uses digests of the account ID and exact question. It stores neither text nor passages. Treat vectors as sensitive. Expiry is checked on lookup and memory is released on eviction or restart. Search still checks ownership, visibility, version and document selection against PostgreSQL on every call. No generated answers, source rows or conversation data are shared through this cache. A model change requires a restart.

GET /documents accepts optional limit (1–100) and offset (0–1000000), sorted by update time then document ID. The default still returns the complete library. The total covers the selected view including any rows outside the page. Concurrent writes can change counts between reads. Chunk totals use an indexed per-version count so there is no derived counter to backfill or keep synchronized.

A busy query or exhausted admission budget returns 503 before starting research with Retry-After. Existing quota denials remain separate. An error after streaming starts uses the existing error frame. Do not automatically replay paid generations. Admission limits are per process, not a distributed quota. RSS excludes child processes such as the PDF parser.

## Observability and rollout

The existing Grafana installer adds a capacity dashboard and an alert for repeated capacity rejections. Review before activating. Track connection checkout, concurrent research, queue waits, cache hits, throughput, SQL cursor calls, model work and RSS. A batch counts as one cursor call. First content measures from stream iteration to the first draft or final frame, excluding status frames, client network and proxy buffering. All exported dimensions are fixed and contain no account or query data.

Before deploying, run staging with the same network topology and Linux memory limit as production. Verify slow clients, disconnects, pooled transaction cleanup and mixed PDF load. Enable one optimization at a time. If errors, memory or tail latency regress, restore the initial flag values and restart after draining work. To revert all admission controls, roll back to Phase 7. No stored documents or versions need rewriting.

## Phase 7 comparison

Windows loopback PostgreSQL, real ONNX query embeddings, FastAPI TestClient, eight signed synthetic accounts with one small PDF each, alternating library and query requests, 150 ms between requests, one repeated question, mocked provider, approximately 31 seconds per run. Latencies combine the two endpoints. Peak RSS is sampled from the Python process. No Render network, cold starts or Groq latency are represented.

| Configuration | Requests/s | p50 ms | p95 ms | p99 ms | Peak MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Phase 7 run 1 | 14.36 | 444 | 586 | 667 | 292.6 |
| Phase 7 run 2 | 14.46 | 388 | 616 | 673 | 292.6 |
| Phase 8 direct | 11.12 | 677 | 763 | 874 | 293.1 |
| Pool 2 | 33.55 | 72 | 153 | 232 | 290.5 |
| Pool 4 | 31.05 | 87 | 188 | 338 | 291.3 |
| Pool 8 | 32.12 | 86 | 159 | 224 | 291.3 |
| Pool 4 and cache 128 | 32.26 | 87 | 151 | 215 | 290.9 |
| Pool 2 after admission fix | 35.96 | 55 | 132 | 194 | 299.9 |

The direct connection result regressed on this machine. Two pooled connections are the staging choice because they had the highest throughput in the sweep with the smallest connection budget. The final repeat followed a burst test in the same process. The short runs do not establish a statistically optimal pool size. The cache was tested under unusually favorable repetition and stays off. For 256 synthetic chunks per transaction, three writes per mode averaged 228 ms with executemany and 197 ms with COPY. Retain COPY as an option until tested against the target database and proxy.

An initial five-minute workspace soak with four connections and cache size 128 completed 10,601 requests at 35.16 requests/s, p95 372 ms. RSS started at 297.7 MiB, peaked at 301.4 and ended at 301.3. This workload has a simulated 100 ms provider delay and includes page, rating, scope and account assertions. It is too short to rule out slow leaks.

The first burst test exposed 118 requests rejected at pool checkout. The revised guard reserves a research slot after identity verification and before database access. A repeat with a 250 ms synthetic provider accepted every request at bursts of one and five. At 10, 20, 30, 50 and 100 simultaneous requests, eight succeeded per burst and the excess returned intentional HTTP 503 with Retry-After. The stricter check rejects database failures disguised as backpressure. Health checks succeeded after each burst. This is an overload test, not a concurrency guarantee for paying traffic.

## Filtered vector experiment

The fixed settings were IVFFlat with floor(sqrt(n)) lists and 12 probes, and HNSW with m=12, ef_construction=48 and ef_search=100. The same query vectors and filters were used for all three modes at each size. Exact search is the reference and remains the only deployed search path in this change.

| Chunks | Exact p95 ms | IVFFlat p95 ms | IVFFlat recall@6 | HNSW p95 ms | HNSW recall@6 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1,000 | 1.99 | 1.63 | 100% | 1.57 | 100% |
| 10,000 | 31.64 | 8.11 | 26.67% | 40.95 | 38.33% |
| 50,000 | 131.69 | 19.09 | 10.00% | 65.27 | 14.17% |
| 100,000 | 262.08 | 23.81 | 12.50% | 72.45 | 10.83% |

At 1,000 rows PostgreSQL picked a sequential scan for the sampled plans even with the indexes present. At 100,000 rows HNSW exceeded the eight-minute build timeout with 96 MiB of maintenance memory. Retrying with 384 MiB took 96.7 seconds and the index occupied 195.3 MiB. IVFFlat built in 9.8 seconds and used 157.7 MiB on that retry. One HNSW query returned fewer than six matches at each of 50,000 and 100,000 rows. Neither index met the proposed 99% recall target at scale. Reject both configurations.

These are random vectors, without the clustering of natural language, and only 20 probes per size. Some builds overlapped unrelated local tests. Timings and approximate recall vary across builds. Benchmark representative embeddings and the actual reranked application query plan before reconsidering these indexes.

## Reproduction

Use the CI environment with an isolated loopback PostgreSQL database named rag_versions_test, pgvector, the Phase 7 schema, pinned local embedding and OCR files, synthetic credentials and dummy Groq configuration. Disable Grafana push and dotenv loading. All load tests insert fixture rows, so discard the test database afterwards. Never set a live DSN.

- For the Phase 7 baseline run tests/test_versions.py::test_sustained_load from b467d7e with RAG_SOAK_SECONDS=30. Run the same test at the new revision.
- Set RAG_CAPACITY=1 and RAG_SOAK_SECONDS=30 for test_pool_sweep, test_burst and test_copy_and_pages. Use pytest -s for timings. The sweep varies only the pool and cache. The last workload intentionally repeats identical questions per user. Its hit rate is optimistic.
- Set RAG_WORKSPACE_SECONDS to 1–3600 to run test_workspace_soak. Eight users exercise scoped streams, follow-ups, citations, page previews, ratings, trash and restore. The provider is mocked. Rate limits are raised only in the test process.
- Run python -m experiments.vector_scale in a separate window of time. It uses temporary tables with deterministic random 384-dimensional vectors, 20 queries per size, half filtered by tenant and half by tenant plus document. Exact top-six IDs are the reference. The experiment reports the first query plan, latency, recall, short results, build duration and index size. It measures filtered nearest-neighbor behavior and does not measure end-to-end answer quality.
