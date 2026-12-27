"""Synthetic pgvector microbenchmark. No application index or table is changed."""
import json
import math
import os
import random
from statistics import mean, median
from time import perf_counter

import psycopg
from psycopg.conninfo import conninfo_to_dict


def measure(db, inputs, exact, mode, size):
    timings, recalls, shortages = [], [], 0
    for i, (vector, narrow) in enumerate(inputs):
        sql = ("SELECT id, tenant, doc FROM pg_temp.scale8 WHERE tenant=1 "
               + ("AND doc=1 " if narrow else "")
               + "ORDER BY embedding <=> %s::vector LIMIT 6")
        if i == 0:
            plan = db.execute("EXPLAIN " + sql, (vector,)).fetchall()
            scan = next(line.strip().split(" on ")[0] for line, in plan if "Scan" in line)
        start = perf_counter()
        rows = db.execute(sql, (vector,)).fetchall()
        timings.append((perf_counter() - start) * 1000)
        assert all(t == 1 and (not narrow or d == 1) for _, t, d in rows)
        ids = {r[0] for r in rows}
        if mode == "exact":
            assert len(ids) == 6
            exact.append(ids)
        recalls.append(len(exact[i] & ids) / 6)
        shortages += len(ids) < 6
    print(json.dumps(dict(chunks=size, mode=mode, scan=scan, p50_ms=round(median(timings), 2),
                          p95_ms=round(sorted(timings)[math.ceil(.95*len(inputs))-1], 2),
                          recall=round(mean(recalls), 4), short=shortages)), flush=True)


def run(db, size):
    rng = random.Random(83)
    inputs = [(str([round(rng.uniform(-1, 1), 5) for _ in range(384)]), i % 2)
              for i in range(20)]
    db.execute("SET LOCAL max_parallel_maintenance_workers=0")
    if size >= 100000:
        db.execute("SET LOCAL maintenance_work_mem='384MB'")
    else:
        db.execute("SET LOCAL maintenance_work_mem='96MB'")
    db.execute("SET LOCAL statement_timeout='8min'")
    db.execute("SELECT setseed(.83)")
    db.execute("CREATE TEMP TABLE scale8(id int, tenant int, doc int, embedding vector(384)) ON COMMIT DROP")
    db.execute("""INSERT INTO pg_temp.scale8
        SELECT i, mod(i,2), mod(i,10), ARRAY(SELECT random()*2-1 FROM generate_series(1,384) WHERE i>0)::vector
        FROM generate_series(1,%s) i""", (size,))
    db.execute("ANALYZE pg_temp.scale8")
    exact = []
    measure(db, inputs, exact, "exact", size)
    for method, options in (("ivfflat", f"lists={math.isqrt(size)}"), ("hnsw", "m=12,ef_construction=48")):
        start = perf_counter()
        db.execute(f"CREATE INDEX scale8_idx ON pg_temp.scale8 USING {method} "
                   f"(embedding vector_cosine_ops) WITH ({options})")
        sec = perf_counter()-start
        mb = db.execute("SELECT pg_relation_size('pg_temp.scale8_idx')/1048576.0").fetchone()[0]
        print(f"{method} build={sec:.1f}s index={mb:.1f} MiB", flush=True)
        db.execute("SET LOCAL hnsw.ef_search=100")
        db.execute("SET LOCAL ivfflat.probes=12")
        measure(db, inputs, exact, method, size)
        db.execute("DROP INDEX pg_temp.scale8_idx")


def main():
    cfg = conninfo_to_dict(os.environ["VERSION_TEST_DSN"])
    if (cfg.get("host") != "127.0.0.1" or cfg.get("dbname") != "rag_versions_test" or
            set(cfg) - {"host", "dbname", "port", "user", "password"}):
        raise ValueError("Use an isolated loopback rag_versions_test")
    for size in (1000, 10000, 50000, 100000):
        with psycopg.connect(**cfg, prepare_threshold=None) as db:
            run(db, size)


if __name__ == "__main__":
    main()
