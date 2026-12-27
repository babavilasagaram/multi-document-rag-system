"""Integration checks for a disposable pgvector database with database/schema.sql applied."""
import os
from time import perf_counter, sleep
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pymupdf
import pytest
from fastapi.testclient import TestClient
from langchain_core.runnables import RunnableLambda


@pytest.fixture
def version_db(monkeypatch, tmp_path):
    dsn = os.getenv("VERSION_TEST_DSN")
    if not dsn:
        pytest.skip("Set VERSION_TEST_DSN to a disposable local database")
    info = psycopg.conninfo.conninfo_to_dict(dsn)
    if info.get("host") != "127.0.0.1" or info.get("dbname") != "rag_versions_test":
        pytest.fail("Use a disposable local database named rag_versions_test")
    monkeypatch.setenv("DATABASE_URL", dsn)
    monkeypatch.setenv("GROQ_API_KEY", "offline-test")
    from app.database import connection
    from app.api.routes import documents

    monkeypatch.setattr(connection, "DATABASE_URL", dsn)
    monkeypatch.setattr(documents, "UPLOAD_DIR", tmp_path)
    with psycopg.connect(dsn, autocommit=True) as conn:
        yield conn
    assert not list(tmp_path.iterdir())


def pdf(text):
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), text)
        return doc.tobytes()


def test_atomic_token_budget(version_db, monkeypatch):
    from app.config import settings
    from app.database import budget

    before = budget.daily_totals()
    monkeypatch.setattr(settings, "llm_daily_tokens", before["charged_tokens"] + 500)
    monkeypatch.setattr(settings, "llm_user_daily_tokens", 200)
    owner = uuid4().hex

    def admit(account):
        try:
            return budget.reserve(account, 100)
        except budget.BudgetExceeded as exc:
            assert 0 < exc.retry <= 86400
            return None

    with ThreadPoolExecutor(8) as workers:
        accepted = [day for day in workers.map(admit, [owner] * 12) if day]
        assert len(accepted) == 2
        assert budget.daily_totals()["charged_tokens"] == before["charged_tokens"] + 200
        others = list(workers.map(admit, [uuid4().hex for _ in range(12)]))
        assert sum(bool(day) for day in others) == 3
    assert budget.daily_totals()["charged_tokens"] == before["charged_tokens"] + 500
    assert not budget.settle(owner, accepted[0], 100, None)
    assert not budget.settle(owner, accepted[0], 100, {"total_tokens": -1})
    assert budget.settle(owner, accepted[0], 100,
                         {"input_tokens": 25, "output_tokens": 15, "total_tokens": 40})
    after = budget.daily_totals()
    assert after["charged_tokens"] - before["charged_tokens"] == 440
    assert after["input_tokens"] - before["input_tokens"] == 25
    assert after["output_tokens"] - before["output_tokens"] == 15
    assert after["attempts"] - before["attempts"] == 5
    assert after["reported"] - before["reported"] == 1
    assert version_db.execute("SELECT charged FROM generation_usage WHERE account=%s",
                              (owner,)).fetchone() == (140,)


def test_budget_rejection_before_provider(version_db, signed_token, monkeypatch):
    from unittest.mock import Mock
    from app.api.main import app
    from app.api.routes import query
    from app.config import settings
    from app.generation import generator
    from app.database import budget

    client = TestClient(app, headers=signed_token(uuid4().hex))
    before = budget.daily_totals()
    fake = Mock()
    monkeypatch.setattr(generator, "llm", fake)
    monkeypatch.setattr(settings, "llm_user_daily_tokens", 0)
    assert client.post("/query", json={"question": "empty library"}).status_code == 200
    monkeypatch.setattr(query, "retrieve_documents", lambda *a, **kw: [
        {"text": "example", "similarity": 1, "metadata": {"source": "test", "page": 1}}])
    res = client.post("/query", json={"question": "example"})
    assert res.status_code == 429 and res.json()["code"] == "daily_budget_exceeded"
    assert 0 < int(res.headers["Retry-After"]) <= 86400
    fake.invoke.assert_not_called()
    assert budget.daily_totals() == before


def test_utc_budget_rollover(version_db, monkeypatch):
    from app.database import budget
    from app.config import settings

    owner = uuid4().hex
    version_db.execute("""INSERT INTO generation_usage (usage_day, account, charged)
                          VALUES ((now() AT TIME ZONE 'UTC')::date - 1, %s, 100)""", (owner,))
    monkeypatch.setattr(settings, "llm_user_daily_tokens", 100)
    budget.reserve(owner, 100)
    assert version_db.execute("SELECT count(*) FROM generation_usage WHERE account=%s",
                              (owner,)).fetchone() == (2,)


def test_rate_windows(version_db, signed_token, monkeypatch):
    from app.config import settings
    from app.api.main import app

    for key in ("reads_per_minute", "queries_per_minute", "uploads_per_minute"):
        monkeypatch.setattr(settings, key, 1)
    owner = uuid4().hex
    a = TestClient(app, headers=signed_token(owner))
    b = TestClient(app, headers=signed_token(uuid4().hex))
    calls = [
        lambda: a.get("/documents"),
        lambda: a.post("/query", json={"question": "Any documents?"}),
        lambda: a.post("/documents/upload", files={"file": ("invalid.pdf", b"bad")}),
    ]
    for call, status in zip(calls, [200, 200, 400]):
        assert call().status_code == status
        # Hold the window open if the test happens to cross a minute boundary.
        version_db.execute("UPDATE api_rate_limits SET window_start = now() WHERE owner_sub = %s", (owner,))
        denied = call()
        assert denied.status_code == 429 and int(denied.headers["Retry-After"]) > 0
    assert b.get("/documents").status_code == 200
    version_db.execute("UPDATE api_rate_limits SET window_start = now() - interval '2 minutes' "
                       "WHERE owner_sub = %s", (owner,))
    assert a.get("/documents").status_code == 200


def test_upload_quota_race(version_db, signed_token, monkeypatch):
    from app.config import settings
    from app.api.main import app

    monkeypatch.setattr(settings, "max_documents_per_user", 1)
    monkeypatch.setattr(settings, "max_uploads_per_day", 2)
    owner = uuid4().hex
    a = TestClient(app, headers=signed_token(owner))
    b = TestClient(app, headers=signed_token(uuid4().hex))
    data = [pdf(f"Report {i}") for i in range(5)]

    def upload(i):
        return a.post("/documents/upload", files={"file": ("test.pdf", data[i])})

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(upload, range(4)))
    assert sorted(r.status_code for r in results) == [200, 403, 403, 403]
    winner = next(i for i, r in enumerate(results) if r.status_code == 200)
    doc = results[winner].json()["document_id"]
    assert upload(winner).json()["status"] == "SKIPPED"
    assert b.post("/documents/upload", files={"file": ("test.pdf", data[winner])}).status_code == 200
    url = f"/documents/{doc}/versions?expected_version="
    assert a.post(url + "1", files={"file": ("v2.pdf", data[4])}).status_code == 200
    denied = a.post(url + "2", files={"file": ("v3.pdf", data[winner])})
    assert denied.status_code == 429 and int(denied.headers["Retry-After"]) > 0
    assert a.get("/documents").json()["total"] == 1
    assert len(a.get(f"/documents/{doc}/versions").json()) == 2
    version_db.execute("UPDATE document_versions SET indexed_at = now() - interval '25 hours' "
                       "WHERE document_id = %s", (doc,))
    assert a.post(url + "2", files={"file": ("v3.pdf", data[winner])}).status_code == 200


def test_concurrent_request_budget(version_db, signed_token, monkeypatch):
    from app.api.main import app
    from app.config import settings

    monkeypatch.setattr(settings, "reads_per_minute", 7)
    owner = uuid4().hex
    headers = signed_token(owner)
    # Seed one hit with a future window to eliminate wall-clock races.
    version_db.execute("INSERT INTO api_rate_limits VALUES (%s, 'read', now() + interval '1 minute', 1)",
                       (owner,))
    with TestClient(app) as client, ThreadPoolExecutor(8) as pool:
        responses = list(pool.map(lambda _: client.get("/documents", headers=headers), range(24)))
    assert sorted(r.status_code for r in responses) == [200] * 6 + [429] * 18


def test_concurrent_library_limits(version_db, monkeypatch):
    from app.config import settings
    from app.database.vector_store import QuotaExceeded, store_embeddings

    monkeypatch.setattr(settings, "max_documents_per_user", 2)
    owner = uuid4().hex

    def insert(_):
        try:
            store_embeddings([{"text": "synthetic", "metadata": {}, "embedding": [1.] * 384}],
                             uuid4().hex, uuid4().hex * 2, filename="test.pdf", owner_sub=owner)
            return True
        except QuotaExceeded:
            return False

    with ThreadPoolExecutor(8) as pool:
        assert sum(pool.map(insert, range(12))) == 2
    assert version_db.execute("SELECT count(*) FROM documents WHERE owner_sub = %s",
                              (owner,)).fetchone() == (2,)


@pytest.mark.skipif(os.getenv("RAG_LOAD_TEST") != "1", reason="Opt-in disposable load test")
def test_mixed_load(version_db, signed_token, monkeypatch):
    from app.api.main import app
    from app.api.routes import query

    def answer(question, chunks, cited_sources, owner_sub):
        cited_sources.append(chunks[0]["metadata"])
        return "Offline test"

    monkeypatch.setattr(query, "generate_answer", answer)
    identities = [signed_token(uuid4().hex) for _ in range(8)]
    with TestClient(app) as client:
        for i, headers in enumerate(identities):
            result = client.post("/documents/upload", headers=headers,
                                 files={"file": (f"plan-{i}.pdf", pdf(f"Project number {i}"))})
            assert result.status_code == 200

        def request(index):
            user = index % len(identities)
            headers = identities[user]
            start = perf_counter()
            if index // len(identities) % 2:
                result = client.post("/query", headers=headers, json={"question": "Project number?"})
                items = result.json()["sources"]
            else:
                result = client.get("/documents", headers=headers)
                items = result.json()["documents"]
            assert result.status_code == 200
            assert [item["filename"] for item in items] == [f"plan-{user}.pdf"]
            return perf_counter() - start

        start = perf_counter()
        with ThreadPoolExecutor(8) as pool:
            durations = sorted(pool.map(request, range(160)))
        print(f"LOAD 160 requests, 8 workers, {160 / (perf_counter() - start):.1f} req/s, "
              f"p50={durations[79]:.3f}s p95={durations[151]:.3f}s")


@pytest.mark.skipif(not os.getenv("RAG_SOAK_SECONDS"), reason="Opt-in sustained load test")
def test_sustained_load(version_db, signed_token, monkeypatch):
    """Each worker owns a distinct synthetic document. Never contact Groq."""
    import psutil
    from langchain_core.messages import AIMessage
    from app.api.main import app
    from app.config import settings
    from app.database import budget
    from app.generation import generator

    seconds = int(os.environ["RAG_SOAK_SECONDS"])
    assert 1 <= seconds <= 3600
    # Test capacity independently of normal per-minute throttling.
    for key in ("queries_per_minute", "reads_per_minute"):
        monkeypatch.setattr(settings, key, 10000)
    for key in ("llm_daily_tokens", "llm_user_daily_tokens"):
        monkeypatch.setattr(settings, key, 100_000_000)
    monkeypatch.setattr(settings, "similarity_threshold", -1)
    monkeypatch.setattr(generator, "llm", RunnableLambda(lambda _: AIMessage(
        content="Synthetic response [1].",
        usage_metadata={"input_tokens": 80, "output_tokens": 20, "total_tokens": 100})))
    process = psutil.Process()
    identities = [signed_token(uuid4().hex) for _ in range(8)]
    base = budget.daily_totals()
    with TestClient(app) as client:
        for i, headers in enumerate(identities):
            result = client.post("/documents/upload", headers=headers,
                                 files={"file": (f"plan-{i}.pdf", pdf(f"Project {i} timeline"))})
            assert result.status_code == 200

        def worker(i):
            samples = []
            headers = identities[i]
            while perf_counter() < deadline:
                started = perf_counter()
                if len(samples) % 2 == 0:
                    res = client.post("/query", headers=headers, json={"question": "Project timeline?"})
                    field = "sources"
                else:
                    res = client.get("/documents", headers=headers)
                    field = "documents"
                assert res.status_code == 200
                assert [r["filename"] for r in res.json()[field]] == [f"plan-{i}.pdf"]
                samples.append(perf_counter() - started)
                sleep(.15)
            return samples

        start = perf_counter()
        deadline = start + seconds
        memory = []
        with ThreadPoolExecutor(len(identities)) as pool:
            tasks = [pool.submit(worker, i) for i in range(len(identities))]
            while not all(t.done() for t in tasks):
                memory.append(process.memory_info().rss / 1024**2)
                if any(t.done() and t.exception() for t in tasks):
                    deadline = 0
                sleep(1)
            batches = [t.result() for t in tasks]
    elapsed = perf_counter() - start
    samples = sorted(x for batch in batches for x in batch)
    total = len(samples)
    calls = sum((len(batch) + 1) // 2 for batch in batches)
    usage = budget.daily_totals()
    assert usage["charged_tokens"] - base["charged_tokens"] == calls * 100
    assert usage["reported"] - base["reported"] == calls
    print(f"SOAK {elapsed:.1f}s workers=8 requests={total} queries={calls} rps={total/elapsed:.2f} "
          f"p50={samples[total//2]:.3f}s p95={samples[int(.95*total)]:.3f}s "
          f"p99={samples[int(.99*total)]:.3f}s RSS MiB start/peak/end="
          f"{memory[0]:.1f}/{max(memory):.1f}/{memory[-1]:.1f}")


@pytest.mark.skipif(os.getenv("RAG_CAPACITY") != "1", reason="Explicit synthetic capacity sweep")
@pytest.mark.parametrize("size,entries", [(0, 0), (2, 0), (4, 0), (8, 0), (4, 128)])
def test_pool_sweep(version_db, signed_token, monkeypatch, size, entries):
    from app.config import settings
    from app.retrieval import retriever
    monkeypatch.setattr(settings, "db_pool_size", size)
    monkeypatch.setattr(settings, "query_cache_size", entries)
    retriever._cache.clear()
    print(f"pool={size} cache={entries}", flush=True)
    test_sustained_load(version_db, signed_token, monkeypatch)


def test_cache_and_admission(monkeypatch):
    from app import capacity
    from app.config import settings
    from app.retrieval import retriever
    from fastapi import HTTPException
    clock = [0]
    calls = []
    monkeypatch.setattr(retriever, "monotonic", lambda: clock[0])
    monkeypatch.setattr(retriever, "embed_query", lambda q: calls.append(q) or [1.0])
    monkeypatch.setattr(settings, "query_cache_size", 2)
    retriever._cache.clear()
    for name in ("one", "one", "two", "three", "one"):
        retriever.query_vector("private question", name)
    assert len(calls) == 4 and len(retriever._cache) == 2
    assert "private question" not in str(retriever._cache)
    clock[0] += settings.query_cache_seconds + 1
    retriever.query_vector("private question", "one")
    assert len(calls) == 5
    retriever._cache.clear()
    monkeypatch.setattr(settings, "owner_slots", 1)
    monkeypatch.setattr(settings, "query_slots", 2)
    with capacity.query_slot("one"):
        with pytest.raises(HTTPException) as busy:
            with capacity.query_slot("one"):
                pytest.fail()
        assert busy.value.status_code == 503 and busy.value.headers["Retry-After"]
        with capacity.query_slot("two"), pytest.raises(HTTPException):
            with capacity.query_slot("three"):
                pytest.fail()
    assert not capacity._owners
    monkeypatch.setattr(settings, "admission_rss_mib", 1)
    with pytest.raises(HTTPException):
        capacity.check_memory()


@pytest.mark.skipif(os.getenv("RAG_CAPACITY") != "1", reason="Explicit burst test")
def test_burst(version_db, signed_token, monkeypatch):
    from threading import Barrier
    from collections import Counter
    from app.api.main import app
    from app.api.routes import query
    from app.config import settings
    from app import capacity
    monkeypatch.setattr(settings, "db_pool_size", 4)
    monkeypatch.setattr(settings, "query_cache_size", 128)

    def slow(question, chunks, cited_sources, owner_sub):
        sleep(.25)
        return "Synthetic"

    monkeypatch.setattr(query, "generate_answer", slow)
    people = [signed_token(uuid4().hex) for _ in range(100)]
    with TestClient(app) as client:
        for count in (1, 5, 10, 20, 30, 50, 100):
            gate = Barrier(count, timeout=20)

            def request(user):
                gate.wait()
                response = client.post("/query", headers=user, json={"question": "Fictional?"})
                if response.status_code == 503:
                    assert response.headers.get("Retry-After") == "2"
                    assert response.json()["code"] == "http_503"
                return response.status_code

            with ThreadPoolExecutor(count) as pool:
                statuses = Counter(pool.map(request, people[:count]))
            print(count, dict(statuses), flush=True)
            assert set(statuses) <= {200, 503} and statuses[200] > 0
            if count <= settings.query_slots:
                assert statuses[200] == count
            assert not capacity._owners
            assert client.get("/health/live").status_code == 200


@pytest.mark.skipif(not os.getenv("RAG_WORKSPACE_SECONDS"), reason="Opt-in multi-user research soak")
def test_workspace_soak(version_db, signed_token, monkeypatch):
    import json
    import psutil
    from langchain_core.messages import AIMessageChunk
    from app.api.main import app
    from app.config import settings
    from app.generation import generator

    seconds = int(os.environ["RAG_WORKSPACE_SECONDS"])
    assert 1 <= seconds <= 3600
    for name in ("queries_per_minute", "reads_per_minute", "llm_user_daily_tokens", "llm_daily_tokens"):
        monkeypatch.setattr(settings, name, 100_000_000)
    monkeypatch.setattr(settings, "similarity_threshold", -1.)
    monkeypatch.setattr(settings, "db_pool_size", 4)
    monkeypatch.setattr(settings, "query_cache_size", 128)

    def stream(self, prompt):
        sleep(.1)
        yield AIMessageChunk(content="40 hours [1].",
                             usage_metadata=dict(input_tokens=20, output_tokens=5, total_tokens=25))

    monkeypatch.setattr(type(generator.llm), "stream", stream)
    process = psutil.Process()
    memory = []
    with TestClient(app) as client:
        users = [signed_token(uuid4().hex) for _ in range(8)]
        ids = []
        for i, headers in enumerate(users):
            body = pdf(f"Private site {i} battery runtime is 40 hours.")
            res = client.post("/documents/upload", headers=headers, files={"file": ("same.pdf", body)})
            ids.append(res.json()["document_id"])

        def worker(i):
            samples = []
            headers, doc = users[i], ids[i]
            path = f"/documents/{doc}"

            def call(verb, url, **kwargs):
                start = perf_counter()
                response = client.request(verb, url, headers=headers, **kwargs)
                samples.append(perf_counter() - start)
                assert response.status_code == 200
                return response

            turns = 0
            while perf_counter() < deadline:
                docs = call("GET", "/documents").json()["documents"]
                assert [r["document_id"] for r in docs] == [doc]
                previous = None
                for question in ("Battery runtime?", "How long is it?"):
                    response = call("POST", "/query/stream", json={
                        "question": question, "document_ids": [doc], "previous": previous})
                    final = json.loads(response.text.splitlines()[-1])
                    assert final["type"] == "final"
                    assert [s["document_id"] for s in final["sources"]] == [doc]
                    previous = final["answer_id"]
                call("PUT", f"/query/{previous}/feedback", json={"helpful": True})
                page = call("GET", path + "/versions/1/pages/1").json()
                assert f"site {i} " in page["passages"][0]
                if turns % 10 == 0:
                    for state in ("true", "false"):
                        call("PUT", path + "/trash?expected_version=1&trashed=" + state)
                turns += 1
                sleep(.35)
            return samples

        started = perf_counter()
        deadline = started + seconds
        with ThreadPoolExecutor(8) as pool:
            tasks = [pool.submit(worker, i) for i in range(8)]
            while not all(t.done() for t in tasks):
                memory.append(process.memory_info().rss / 1024**2)
                if any(t.done() and t.exception() for t in tasks):
                    deadline = 0
                sleep(1)
            times = sorted(t for task in tasks for t in task.result())
        print(f"workspace requests={len(times)} rps={len(times)/(perf_counter()-started):.2f} "
              f"p95={times[int(.95*len(times))]:.3f}s RSS start/peak/end="
              f"{memory[0]:.1f}/{max(memory):.1f}/{memory[-1]:.1f}")


def test_pool_lifecycle(version_db, monkeypatch):
    from app.config import settings
    from app.database import connection
    monkeypatch.setattr(settings, "db_pool_size", 1)
    monkeypatch.setattr(settings, "db_pool_wait_seconds", .4)
    connection.start_pool()
    try:
        with connection.get_connection() as db:
            pid = db.info.backend_pid
            db.execute("SELECT set_config('app.owner','fixture',true)")
            with pytest.raises(psycopg.OperationalError):
                with connection.get_connection():
                    pytest.fail("Pool exceeded limit")
        with pytest.raises(psycopg.DataError):
            with connection.get_connection() as db:
                assert db.info.backend_pid == pid
                assert not db.execute("SELECT current_setting('app.owner',true)").fetchone()[0]
                db.execute("SELECT 1/0")
        with connection.get_connection() as db:
            assert db.execute("SELECT 1").fetchone() == (1,)
        version_db.execute("SELECT pg_terminate_backend(%s)", (pid,))
        monkeypatch.setattr(connection._pool, "timeout", 5)
        with connection.get_connection() as db:
            assert db.info.backend_pid != pid
    finally:
        connection.stop_pool()


def test_copy_and_pages(version_db, signed_token, monkeypatch):
    from app.api.main import app
    from app.config import settings
    from app.database.vector_store import store_embeddings
    owner = uuid4().hex
    rows = [dict(text="tab\\t\tñ\n", metadata={"page": i+1}, embedding=[1.0]*384)
            for i in range(256)]

    def save(content):
        return store_embeddings(content, uuid4().hex, uuid4().hex * 2,
                                filename="copy.pdf", owner_sub=owner)

    for enabled in (False, True):
        monkeypatch.setattr(settings, "bulk_copy", enabled)
        start = perf_counter()
        for _ in range(3):
            item = save(rows)
        print(f"bulk={enabled} mean256={(perf_counter()-start)/3:.3f}s")
        result = version_db.execute("""SELECT content,metadata->>'source' FROM document_chunks
                                      WHERE document_id=%s""", (item["document_id"],)).fetchall()
        assert result == [(rows[0]["text"], "copy.pdf")] * len(rows)
    with pytest.raises(psycopg.Error):
        save(rows + [dict(rows[0], embedding=[1.0])])
    client = TestClient(app, headers=signed_token(owner))
    pages = [client.get(f"/documents?limit=2&offset={offset}").json() for offset in (0, 2, 4, 6)]
    assert all(p["total"] == 6 for p in pages)
    assert not pages[-1]["documents"]
    assert len({d["document_id"] for p in pages for d in p["documents"]}) == 6
    assert all(d["chunks"] == 256 for p in pages for d in p["documents"])


def test_lexical_recall_outside_vector_pool(version_db, monkeypatch):
    from app.database.vector_store import store_embeddings
    from app.retrieval import quality, retriever

    owner = uuid4().hex
    vector = [1., 0.] + [0.] * 382
    monkeypatch.setattr(retriever, "embed_query", lambda text: vector)
    rows = [{"text": f"Other record {i}", "metadata": {"page": i}, "embedding": vector}
            for i in range(1, 61)]
    rows.append({"text": "AC867 confirmed", "metadata": {"page": 61},
                 "embedding": [.99, .1] + [0.] * 382})
    store_embeddings(rows, uuid4().hex, uuid4().hex * 2, filename="codes.pdf", owner_sub=owner)
    assert all(c["metadata"]["page"] != 61 for c in quality.search("AC867", 6, owner, quality.Strategy()))
    hits = quality.search("AC867", 6, owner, quality.Strategy(hybrid=True))
    assert hits[0]["metadata"]["page"] == 61 and hits[0]["similarity"] < hits[1]["similarity"]
    assert len({c["id"] for c in hits}) == 6
    assert quality.search("AC867", 6, uuid4().hex, quality.Strategy(hybrid=True)) == []


def test_research_session(version_db, signed_token, monkeypatch):
    import json
    from hashlib import sha256
    from langchain_core.messages import AIMessageChunk
    from app.api.main import app
    from app.config import settings
    from app.generation import generator
    from app.retrieval import quality

    alice = uuid4().hex
    a = TestClient(app, headers=signed_token(alice))
    b = TestClient(app, headers=signed_token(uuid4().hex))
    original = pdf("Copper Point battery runtime is 40 hours.")
    first = a.post("/documents/upload", files={"file": ("A.pdf", original)}).json()["document_id"]
    second = a.post("/documents/upload", files={"file": ("B.pdf", pdf("West battery lasts 20 hours."))}).json()["document_id"]
    page = f"/documents/{first}/versions/1/pages/1"
    data = a.get(page).json()
    assert "40 hours" in data["passages"][0]
    assert sha256((sha256(original).hexdigest()+data["signature"]).encode()).hexdigest() == data["digest"]
    assert b.get(page).status_code == a.get(page+"0").status_code == 404
    monkeypatch.setattr(settings, "similarity_threshold", -1.)
    prompts = []

    def stream(self, prompt):
        prompts.append(prompt.to_string())
        yield AIMessageChunk(content="40 hours [")
        yield AIMessageChunk(content="1]")
        yield AIMessageChunk(content=".", usage_metadata=dict(input_tokens=21, output_tokens=4, total_tokens=25))

    monkeypatch.setattr(type(generator.llm), "stream", stream)
    path = "/query/stream"
    req = dict(question="Copper Point battery runtime?", document_ids=[first])
    assert TestClient(app).post(path, json=req).status_code == 401
    assert b.post(path, json=req).status_code == 409
    assert a.post(path, json=dict(req, document_ids=[])).status_code == 422
    for hybrid in (True, False):
        monkeypatch.setattr(settings, "retrieval_hybrid", hybrid)
        hits = quality.retrieve_documents("West battery", owner_sub=alice, document_ids=[first])
        assert [h["metadata"]["document_id"] for h in hits] == [first]
    response = a.post(path, json=req)
    frames = [json.loads(s) for s in response.iter_lines()]
    assert [f["type"] for f in frames] == ["status", "status", "draft", "final"]
    result = frames[-1]
    assert result["sources"][0]["document_id"] == first and "B.pdf" not in prompts[0]
    assert version_db.execute("SELECT charged FROM generation_usage WHERE account=%s", (alice,)).fetchone() == (25,)
    previous = result["answer_id"]
    feedback = f"/query/{previous}/feedback"
    assert b.put(feedback, json={"helpful": True}).status_code == 404
    for helpful in (True, False):
        assert a.put(feedback, json={"helpful": helpful}).status_code == 200
    assert version_db.execute("SELECT helpful,sources FROM answer_feedback WHERE owner_sub=%s", (alice,)).fetchall() == [
        (False, [{"document_id": first, "version": 1, "page": 1}])]
    follow = dict(req, question="What about its runtime?", previous=previous)
    assert b.post(path, json=follow).status_code == 404
    assert a.post(path, json=dict(follow, document_ids=[second])).status_code == 409
    assert a.post(path, json=follow).status_code == 200
    assert req["question"] in prompts[1] and follow["question"] in prompts[1]
    assert a.put(f"/documents/{first}/trash?expected_version=1&trashed=true").status_code == 200
    assert a.get(page).status_code == 404 and a.post(path, json=follow).status_code == 409


def test_account_isolation(version_db, signed_token, monkeypatch):
    from app.api.main import app
    from app.api.routes import query
    from app.database.vector_store import DocumentNotFound, store_embeddings

    alice, bob = uuid4().hex, uuid4().hex
    a = TestClient(app, headers=signed_token(alice))
    b = TestClient(app, headers=signed_token(bob))
    shared = pdf("Both users have a plan")
    private = pdf("Confidential roadmap for Alice")

    def upload(client, name, data, path="/documents/upload"):
        return client.post(path, files={"file": (name, data, "application/pdf")})

    first = upload(a, "alice.pdf", shared).json()
    secret = upload(a, "private.pdf", private).json()["document_id"]
    path = f"/documents/{secret}/versions"
    assert b.get("/documents", params={"owner_sub": alice}).json()["total"] == 0
    assert b.get(path).status_code == 404
    assert upload(b, "new.pdf", shared, path + "?expected_version=1").status_code == 404
    with pytest.raises(DocumentNotFound):
        store_embeddings([{}], "unused", "0" * 64, filename="new.pdf", document_id=secret,
                         expected_version=1, owner_sub=bob)
    assert len(a.get(path).json()) == 1
    other = upload(b, "bob.pdf", shared).json()
    assert other["status"] == "STORED" and other["document_id"] != first["document_id"]
    assert b.get("/documents").json()["total"] == 1
    assert a.get("/documents").json()["total"] == 2
    observed = []

    def capture(question, chunks, cited_sources, owner_sub):
        observed.extend(chunks)
        cited_sources.extend(c["metadata"] for c in chunks)
        return "Test answer"

    monkeypatch.setattr(query, "generate_answer", capture)
    result = b.post("/query", json={"question": "Confidential roadmap for Alice", "owner_sub": alice})
    assert [c["metadata"]["document_id"] for c in observed] == [other["document_id"]]
    assert [s["filename"] for s in result.json()["sources"]] == ["bob.pdf"]


def test_reversible_workspace(version_db, signed_token, monkeypatch):
    from pathlib import Path
    from app.api.main import app
    from app.retrieval.quality import retrieve_documents
    from app.config import settings
    monkeypatch.setattr(settings, "retrieval_hybrid", True)

    owner = uuid4().hex
    alice = TestClient(app, headers=signed_token(owner))
    bob = TestClient(app, headers=signed_token(uuid4().hex))
    data = pdf("Orchards need water")
    first = alice.post("/documents/upload", files={"file": ("first.pdf", data)}).json()
    base = f"/documents/{first['document_id']}"
    path = base + "/trash?expected_version=1&trashed=true"
    assert bob.put(path).status_code == 404
    assert alice.put(path.replace("version=1", "version=2")).status_code == 409
    assert alice.put(path).status_code == 200
    assert alice.get("/documents").json()["total"] == 0
    assert alice.get(base + "/versions").status_code == 404
    assert not retrieve_documents("water", owner_sub=owner)
    assert alice.post("/documents/upload", files={"file": ("copy.pdf", data)}).status_code == 409
    assert bob.get("/documents?trash=true").json()["total"] == 0
    assert alice.get("/documents?trash=true").json()["total"] == 1
    with pytest.raises(psycopg.errors.RaiseException):
        version_db.execute(Path("database/rollback_workspace.sql").read_text())
    version_db.execute("ROLLBACK")
    assert alice.put("/auth/workspace", json={"closed": True}).status_code == 200
    assert alice.get("/documents?trash=true").status_code == 423
    assert alice.post("/query", json={"question": "water"}).status_code == 423
    assert bob.get("/documents").status_code == 200
    assert alice.put("/auth/workspace", json={"closed": False}).status_code == 200
    assert alice.get("/documents").json()["total"] == 0
    assert alice.put(path.replace("true", "false")).status_code == 200
    assert alice.get(base + "/versions").json()[0]["filename"] == "first.pdf"
    assert retrieve_documents("water", owner_sub=owner)[0]["metadata"]["document_id"] == first["document_id"]
    assert alice.put("/auth/workspace", json={"closed": True}).status_code == 200
    assert not retrieve_documents("water", owner_sub=owner)
    assert alice.put("/auth/workspace", json={"closed": False}).status_code == 200


def test_background_latency(version_db, signed_token, monkeypatch, tmp_path):
    from app.api.main import app
    from app.config import settings
    from evaluation.ingestion import fixtures

    # The staging directory fixture checks cleanup after each test.
    path = tmp_path / "compare.pdf"
    fixtures(path)
    data = path.read_bytes()
    path.unlink()
    for structured in (False, True):
        client = TestClient(app, headers=signed_token(uuid4().hex))
        monkeypatch.setattr(settings, "structured_ingestion", structured)
        headers = {"Prefer": "respond-async"} if structured else {}
        start = perf_counter()
        response = client.post("/documents/upload", headers=headers, files={"file": ("compare.pdf", data)})
        accepted = perf_counter() - start
        if structured:
            assert response.status_code == 202
            url = "/documents/jobs/" + response.json()["job_id"]
            for _ in range(90):
                job = client.get(url).json()
                if job["state"] in ("complete", "failed"):
                    break
                sleep(.75)
            assert job["state"] == "complete"
            result = job["result"]
        else:
            assert response.status_code == 200
            result = response.json()
        assert result["status"] == "STORED"
        print(f"structured={structured} accepted={accepted:.3f}s observed_complete={perf_counter()-start:.3f}s")


def test_resume_after_restart(version_db, signed_token, tmp_path):
    from app.api.main import app
    from app.ingestion.pipeline import calculate_file_hash, version_hash
    from app.database.budget import daily_totals

    owner = uuid4().hex
    client = TestClient(app, headers=signed_token(owner))
    other = TestClient(app, headers=signed_token(uuid4().hex))
    for missing in (True, False):
        key, upload = uuid4().hex, uuid4().hex
        path = tmp_path / (upload + ".pdf")
        data = pdf("Cherries grow near the wall" if missing else "Plums grow near the hedge")
        path.write_bytes(data)
        digest = version_hash(calculate_file_hash(path))
        if missing:
            path.unlink()
        version_db.execute("""INSERT INTO upload_jobs
            (job_id,owner_sub,upload_id,filename,content_hash,receipt)
            VALUES (%s,%s,%s,'cherries.pdf',%s,'{"state":"processing"}')""",
                           (key, owner, upload, digest))
        assert other.post("/documents/jobs/resume").json() == {"job_id": None}
        assert client.post("/documents/jobs/resume").json() == {"job_id": key}
        for _ in range(100):
            receipt = client.get("/documents/jobs/" + key).json()
            if receipt["state"] in ("complete", "failed"):
                break
            sleep(.2)
        assert receipt["state"] == ("failed" if missing else "complete")
        assert other.get("/documents/jobs/" + key).status_code == 404
        if missing:
            assert client.post("/documents/jobs/resume").json()["job_id"] == key
            url = "/documents/jobs/" + key + "/retry"
            files = {"file": ("renamed.pdf", data)}
            assert other.post(url, files=files).status_code == 404
            assert client.post(url, files={"file": ("wrong.pdf", pdf("other"))}).status_code == 409
            accepted = client.post(url, files=files)
            assert accepted.status_code == 202
            for _ in range(100):
                result = client.get("/documents/jobs/" + accepted.json()["job_id"]).json()
                if result["state"] in ("complete", "failed"):
                    break
                sleep(.2)
            assert result["result"]["filename"] == "cherries.pdf"
        assert client.post("/documents/jobs/resume").json()["job_id"] is None
    assert client.get("/documents").json()["total"] == 2
    before = daily_totals()
    vote = uuid4()
    version_db.execute("INSERT INTO answer_feedback VALUES (%s,%s,true,'[]',now())", (vote, owner))
    assert daily_totals()["helpful"] == before["helpful"] + 1
    version_db.execute("UPDATE answer_feedback SET helpful=false WHERE answer_id=%s", (vote,))
    assert daily_totals()["helpful"] == before["helpful"]
    assert daily_totals()["unhelpful"] == before["unhelpful"] + 1


def test_background_upload(version_db, signed_token, monkeypatch):
    from threading import Event
    from app.api.main import app
    from app.api.routes import documents
    from app.retrieval.quality import retrieve_documents

    owner = uuid4().hex
    client = TestClient(app, headers=signed_token(owner))
    other = TestClient(app, headers=signed_token(uuid4().hex))
    ready, resume = Event(), Event()
    original = documents.ingest_pdf

    def paused(*args, **kwargs):
        ready.set()
        assert resume.wait(30)
        return original(*args, **kwargs)

    monkeypatch.setattr(documents, "ingest_pdf", paused)
    data = pdf("Orchard requires water")

    def enqueue(content, path="/documents/upload"):
        return client.post(path, headers={"Prefer": "respond-async"},
                           files={"file": ("manual.pdf", content)})

    def finish(path):
        for _ in range(60):
            job = client.get(path).json()
            if job["state"] in ("complete", "failed"):
                return job
            sleep(.25)
        pytest.fail("Job timed out")

    start = perf_counter()
    accepted = enqueue(data)
    latency = perf_counter() - start
    assert accepted.status_code == 202
    path = "/documents/jobs/" + accepted.json()["job_id"]
    try:
        assert ready.wait(5)
        assert other.get(path).status_code == 404
        assert client.get(path).json() == {"state": "processing"}
        assert client.post("/documents/jobs/resume").json() == {"job_id": accepted.json()["job_id"]}
        assert client.get("/health/live").status_code == 200
        assert client.get("/documents").json()["total"] == 0
        assert enqueue(data).status_code == 429
    finally:
        resume.set()
    result = finish(path)["result"]
    print("background accepted seconds", latency)
    assert result["version"] == 1 and result["filename"] == "manual.pdf"
    assert enqueue(data).json()["status"] == "SKIPPED"
    assert other.get(path).status_code == 404
    version = f"/documents/{result['document_id']}/versions?expected_version=1"
    broken = enqueue(b"%PDF-invalid", version)
    failed = finish("/documents/jobs/" + broken.json()["job_id"])
    assert failed["state"] == "failed" and failed["code"] == 422
    assert retrieve_documents("water", owner_sub=owner)[0]["metadata"]["version"] == 1
    updated = enqueue(pdf("Orchard revised schedule"), version)
    assert finish("/documents/jobs/" + updated.json()["job_id"])["result"]["version"] == 2
    assert enqueue(data, version).status_code == 409
    assert client.get(version.split("?")[0]).json()[1]["version"] == 1
    assert not list(documents.UPLOAD_DIR.iterdir())


def test_pdf_resource_limits(version_db, signed_token, monkeypatch):
    from app.api.main import app
    from app.config import settings
    from app.ingestion import loader
    client = TestClient(app, headers=signed_token(uuid4().hex))
    with pymupdf.open() as doc:
        for _ in range(2):
            doc.new_page().insert_text((72, 72), "water")
        files = {"file": ("bounded.pdf", doc.tobytes())}
    for key in ("max_pdf_pages", "max_pdf_chars", "max_pdf_chunks"):
        with monkeypatch.context() as patch:
            patch.setattr(settings, key, 1)
            assert client.post("/documents/upload", files=files).status_code == 413
    with monkeypatch.context() as patch:
        def timeout(*args, **kwargs):
            raise loader.subprocess.TimeoutExpired("parser", 1)
        patch.setattr(loader.subprocess, "run", timeout)
        assert client.post("/documents/upload", files=files).status_code == 413
    assert client.get("/documents").json()["total"] == 0
    assert client.post("/documents/upload", headers={"Content-Length": "999999999"}).status_code == 413


def test_owner_upgrade(version_db):
    from scripts.assign_owner import assign_owner

    # Session-local legacy tables shadow real tables, including during DDL rollback.
    db = version_db
    db.execute("CREATE TEMP TABLE documents (document_id bigint, content_hash text, current_version int)")
    db.execute("CREATE TEMP TABLE document_versions (document_id bigint, version int)")
    db.execute("CREATE TEMP TABLE document_chunks (document_id bigint, version int, content text, id bigserial)")
    db.execute("INSERT INTO documents VALUES (7, 'hash', 2)")
    db.execute("INSERT INTO document_versions VALUES (7,1), (7,2)")
    db.execute("INSERT INTO document_chunks VALUES (7,1,'old'), (7,2,'current')")
    snapshot = "SELECT * FROM document_chunks JOIN document_versions USING(document_id, version) ORDER BY version"
    before = db.execute(snapshot).fetchall()
    assert assign_owner(db, "123") == ((1, 2, 2), 1)
    assert db.execute("SELECT * FROM documents").fetchall() == [(7, "hash", 2)]
    assert assign_owner(db, "123", True) == ((1, 2, 2), 1)
    assert assign_owner(db, "123", True)[1] == 0
    with pytest.raises(ValueError):
        assign_owner(db, "456", True)
    assert db.execute("SELECT * FROM documents").fetchall() == [(7, "hash", 2, "123")]
    assert db.execute(snapshot).fetchall() == before


def test_owner_upgrade_rolls_back_same_count_change(version_db):
    from scripts.assign_owner import assign_owner

    db = version_db
    db.execute("CREATE TEMP TABLE documents (document_id bigint, content_hash text)")
    db.execute("CREATE TEMP TABLE document_versions (document_id bigint, version int)")
    db.execute("CREATE TEMP TABLE document_chunks (id bigint, content text)")
    db.execute("INSERT INTO documents VALUES (7, 'original')")
    db.execute("INSERT INTO document_chunks VALUES (1, 'unchanged')")
    db.execute("""CREATE FUNCTION pg_temp.alter_chunk() RETURNS trigger LANGUAGE plpgsql AS $$
                  BEGIN UPDATE pg_temp.document_chunks SET content = 'changed'; RETURN NEW; END $$""")
    db.execute("""CREATE TRIGGER simulate_side_effect AFTER UPDATE ON documents
                  FOR EACH ROW EXECUTE FUNCTION pg_temp.alter_chunk()""")
    with pytest.raises(RuntimeError, match="Rolling back"):
        assign_owner(db, "123", True)
    assert db.execute("SELECT * FROM documents").fetchall() == [(7, "original")]
    assert db.execute("SELECT * FROM document_chunks").fetchall() == [(1, "unchanged")]


def test_document_lifecycle(version_db, monkeypatch, signed_token):
    from app.api.main import app
    from app.generation import generator
    from app.retrieval.retriever import retrieve_documents

    token = uuid4().hex
    first, second = pdf("Earlier report " + token), pdf("Revised report " + token)
    client = TestClient(app, headers=signed_token(token))

    def post(name, content, path="/documents/upload"):
        return client.post(path, files={"file": (name, content, "application/pdf")})

    created = post("../Q1 Report.pdf", first).json()
    doc_id = created["document_id"]
    assert (created["filename"], created["version"]) == ("Q1 Report.pdf", 1)
    duplicate = post("renamed.pdf", first).json()
    assert duplicate["status"] == "SKIPPED" and duplicate["document_id"] == doc_id
    other = post("Q1 Report.pdf", pdf("Different report")).json()
    assert other["document_id"] != doc_id
    versions = f"/documents/{doc_id}/versions"
    v1 = versions + "?expected_version=1"
    assert post("same.pdf", first, v1).json()["status"] == "SKIPPED"
    assert post("new.pdf", second, versions).status_code == 422
    assert post("new.pdf", second, "/documents/0/versions?expected_version=1").status_code == 404
    updated = post("Q2 Report.pdf", second, v1).json()
    assert (updated["document_id"], updated["version"]) == (doc_id, 2)
    assert post("stale.pdf", first, v1).status_code == 409
    assert post("conflict.pdf", second, f"/documents/{other['document_id']}/versions?expected_version=1").status_code == 409
    history = client.get(versions).json()
    assert [(r["version"], r["filename"], r["chunks"]) for r in history] == [
        (2, "Q2 Report.pdf", 1), (1, "Q1 Report.pdf", 1)]
    listing = client.get("/documents").json()["documents"]
    assert [d for d in listing if d["document_id"] == doc_id] == [history[0]]
    question = "Revised report " + token
    hits = retrieve_documents(question, top_k=10000, owner_sub=token)
    assert [h["metadata"]["version"] for h in hits if h["metadata"]["document_id"] == doc_id] == [2]
    monkeypatch.setattr(generator, "llm", RunnableLambda(lambda _: "Report [1]"))
    response = client.post("/query", json={"question": question}).json()
    assert response["sources"] == [dict(document_id=doc_id, version=2, filename="Q2 Report.pdf", page=1)]
    assert "[Source: Q2 Report.pdf, Page: 1]" in response["answer"]


def test_atomicity_and_concurrency(version_db):
    from app.database.vector_store import DocumentConflict, store_embeddings

    def save(i, digest, **options):
        return store_embeddings(
            [{"text": str(i), "metadata": {"page": 1}, "embedding": [1.0] * 384}],
            uuid4().hex, digest, filename="concurrent.pdf", **options)

    digest = uuid4().hex * 2
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda i: save(i, digest), range(2)))
    assert sorted(r["status"] for r in results) == ["SKIPPED", "STORED"]
    doc_id = results[0]["document_id"]
    assert results[1]["document_id"] == doc_id
    target = dict(document_id=doc_id, expected_version=1)
    with pytest.raises(psycopg.DataError):
        store_embeddings([{"text": "bad", "metadata": {}, "embedding": [1.0]}],
                         "unused", uuid4().hex * 2, filename="invalid.pdf", **target)
    assert version_db.execute("SELECT current_version, content_hash FROM documents WHERE document_id=%s",
                              (doc_id,)).fetchone() == (1, digest)
    assert version_db.execute("SELECT count(*) FROM document_versions WHERE document_id=%s",
                              (doc_id,)).fetchone() == (1,)

    def replace(i):
        try:
            return save(i, uuid4().hex * 2, **target)["version"]
        except DocumentConflict:
            return -1

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(replace, range(2))) == [-1, 2]


def test_legacy_name_recovery(version_db, signed_token):
    from app.api.main import app
    from app.database.vector_store import store_embeddings
    from app.ingestion.pipeline import version_hash
    from hashlib import sha256

    filename = f"{uuid4().hex}.pdf"
    source = "data/uploads/" + filename
    content = pdf("Archived report")
    original = store_embeddings(
        [{"text": "Archived report", "metadata": {"page": 1}, "embedding": [1.0] * 384}],
        source, version_hash(sha256(content).hexdigest()), owner_sub=filename,
    )
    doc_id = original["document_id"]
    sql = "SELECT id FROM document_chunks WHERE document_id = %s"
    before = version_db.execute(sql, (doc_id,)).fetchall()
    response = TestClient(app, headers=signed_token(filename)).post(
        f"/documents/{doc_id}/versions?expected_version=1",
        files={"file": ("Archived report.pdf", content, "application/pdf")},
    )
    assert response.status_code == 200
    assert response.json()["filename"] == "Archived report.pdf"
    assert response.json()["version"] == 1
    assert before == version_db.execute(sql, (doc_id,)).fetchall()
    assert version_db.execute("SELECT source FROM documents WHERE document_id = %s",
                              (doc_id,)).fetchone() == (source,)
