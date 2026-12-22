"""Offline CPU comparison. Run with venv_onnx/Scripts/python.exe from the repo.

Uses the app venv for the baseline and this interpreter for ONNX.
Requires the cached MiniLM model (including onnx/model.onnx), the local
chunk export and the retrieval evaluation questions. No database access.
"""
import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
MODEL = "sentence-transformers/all-MiniLM-L6-v2"


def worker(mode, output):
    import psutil

    proc = psutil.Process()
    with (ROOT / "data/chunks_export.csv").open(encoding="utf-8-sig", newline="") as f:
        chunks = [r["content"] for r in csv.DictReader(f)]
    dataset = json.loads((ROOT / "data/evaluation_dataset_expansion_v1.json").read_text("utf-8"))
    queries = [q["query"] for q in dataset["queries"]]
    print(f"{mode}: {len(queries)} queries, {len(chunks)} chunks", flush=True)
    start = perf_counter()
    if mode == "app":
        sys.path.insert(0, str(ROOT))
        os.environ["EMBEDDING_BACKEND"] = "torch"
        from app.embeddings.embedder import model
        encode = model.embed_documents
        query = model.embed_query
    elif mode.startswith("direct-"):
        sys.path.insert(0, str(ROOT))
        from app.embeddings.onnx_backend import direct_onnx
        encode = direct_onnx(int(mode.split("-")[1]))
        query = lambda text: encode([text])[0]
    else:
        from huggingface_hub import snapshot_download
        from sentence_transformers import SentenceTransformer
        kwargs = {"provider": "CPUExecutionProvider", "file_name": "onnx/model.onnx"}
        local = snapshot_download(MODEL, local_files_only=True)
        model = SentenceTransformer(local, backend=mode, device="cpu", local_files_only=True,
                                    model_kwargs=kwargs if mode == "onnx" else {})

        def encode(texts):
            return model.encode([x.replace("\n", " ") for x in texts],
                                normalize_embeddings=True).tolist()

        query = lambda text: encode([text])[0]
    load = perf_counter() - start
    rss = proc.memory_info().rss
    import numpy as np
    query(queries[0])
    times, vectors = [], []
    for text in queries:
        start = perf_counter()
        vectors.append(query(text))
        times.append((perf_counter() - start) * 1000)
    start = perf_counter()
    docs = encode(chunks)
    elapsed = perf_counter() - start
    info = proc.memory_info()
    print(f"{mode}: load {load:.2f}s, loaded {rss/2**20:.1f} MiB, "
          f"warm median query {np.median(times):.1f} ms, documents {elapsed:.2f}s, "
          f"end {info.rss/2**20:.1f} MiB, peak {info.peak_wset/2**20:.1f} MiB, "
          f"torch imported: {'torch' in sys.modules}", flush=True)
    np.savez(output, q=vectors, d=docs)


def main():
    import numpy as np

    def ranking(q, d):
        return np.argsort(-(q @ d.T), axis=1, kind="stable")[:, :5]

    with tempfile.TemporaryDirectory() as tmp:
        for mode in ("app", "direct-32", "direct-8", "direct-4", "torch", "onnx"):
            python = ROOT / "venv/Scripts/python.exe" if mode == "app" else sys.executable
            path = Path(tmp) / (mode + ".npz")
            subprocess.run([str(python), "-B", __file__, mode, str(path)], check=True, cwd=ROOT)
            with np.load(path) as result:
                q, d = result["q"], result["d"]
            both = np.vstack([q, d])
            np.testing.assert_allclose(np.linalg.norm(both, axis=1), 1, atol=1e-5)
            if mode == "app":
                baseline, corpus, expected = both, d, ranking(q, d)
                continue
            cosine = np.sum(baseline * both, axis=1) / (
                np.linalg.norm(baseline, axis=1) * np.linalg.norm(both, axis=1))
            print(f"Minimum cosine {cosine.min():.10f}, max difference "
                  f"{np.abs(baseline-both).max():.9f}", flush=True)
            for label, docs in (("app vectors", corpus), ("rebuilt", d)):
                actual = ranking(q, docs)
                exact = np.all(actual == expected, axis=1).sum()
                overlap = sum(len(set(a) & set(b)) for a, b in zip(actual, expected))
                print(f"{label}: identical rankings {exact}/{len(q)}, "
                      f"overlap {overlap}/{expected.size}", flush=True)


if __name__ == "__main__":
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                      HF_HUB_DISABLE_TELEMETRY="1", PYTHONDONTWRITEBYTECODE="1")
    if len(sys.argv) == 1:
        main()
    else:
        worker(*sys.argv[1:])
