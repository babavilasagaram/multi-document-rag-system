"""Local Phase 3 vs Phase 4 ingestion and retrieval. No provider calls."""
import argparse
from contextlib import nullcontext
import json
import os
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

import pymupdf

from evaluation.benchmark import database, insert_chunks, temporary_tables


def fixtures(path):
    cases = []
    with pymupdf.open() as doc:
        for i, name in enumerate(("Orchid", "Bamboo", "Cedar", "Birch")):
            value = str(32 + i)
            page = doc.new_page()
            page.insert_text((40, 90), f"{name} ferry carries {value} bikes.", fontsize=24)
            pixels = page.get_pixmap(matrix=pymupdf.Matrix(2, 2))
            doc.delete_page(-1)
            page = doc.new_page()
            page.insert_image(page.rect, pixmap=pixels)
            cases.append(("scan", f"How many bikes fit on {name} ferry?", [name, value, "bikes"]))

            page = doc.new_page()
            for x in (40, 180, 320):
                page.draw_line((x, 60), (x, 150))
            for y in (60, 90, 120, 150):
                page.draw_line((40, y), (320, y))
            for row, cells in enumerate([("Station", "Batteries"), (name, value), ("Other", "100")]):
                for col, cell in enumerate(cells):
                    page.insert_text((50 + col * 140, 80 + row * 30), cell, fontsize=12)
            cases.append(("table", f"How many batteries at {name} station?", [name, value, "Batteries"]))

            page = doc.new_page()
            for x, label in [(35, "North"), (320, "South")]:
                page.insert_text((x, 80), f"{name} {label} office", fontsize=12)
                page.insert_text((x, 102), f"Dispatch at {value} minutes.", fontsize=12)
            cases.append(("columns", f"When is dispatch for {name} North office?", [name, "North", value]))

            page = doc.new_page()
            page.insert_text((35, 50), f"{name} storage", fontsize=20)
            page.insert_textbox((35, 75, 540, 510), "Supplies are checked every week. " * 34 +
                                f"The freezer holds {value} crates.", fontsize=11)
            page.insert_text((35, 550), "Visitor rules", fontsize=20)
            page.insert_text((35, 580), "Visitors must register at reception.", fontsize=11)
            cases.append(("heading", f"How many crates fit in {name} storage?", [name, value, "crates"]))

            page = doc.new_page()
            page.insert_textbox((35, 60, 540, 750), "Engineers inspect railway tracks for damage. " * 12 +
                                f"{name} bakery sells {value} rolls. " + "Wheat flour makes bread. " * 19, fontsize=11)
            cases.append(("topic", f"How many rolls does {name} bakery sell?", [name, value, "rolls"]))

            page = doc.new_page(width=850, height=550)
            page.insert_text((355, 80), f"{name} solar output is {value} watts.", fontsize=16)
            cases.append(("wide", f"What is {name} solar output?", [name, value, "watts"]))
        doc.save(path, deflate=True)
    return [(group, q, path.name, [i], terms) for i, (group, q, terms) in enumerate(cases, 1)]


def measure(db, paths, cases, structured):
    from app.config import settings
    from app.ingestion.loader import extract_isolated
    from app.ingestion.chunker import chunk_documents
    from app.retrieval import quality, retriever

    temporary_tables(db)
    chunks = []
    start = perf_counter()
    for i, path in enumerate(paths, 1):
        docs = extract_isolated(path, settings.model_copy(update={"structured_ingestion": structured}))
        db.execute("INSERT INTO pg_temp.documents VALUES (%s,'benchmark',%s)", (i, path.name))
        for c in chunk_documents(docs, structured=structured):
            c["metadata"]["document_id"] = i
            chunks.append(c)
    parse = perf_counter() - start
    insert_chunks(db, chunks)
    total = perf_counter() - start
    recall, evidence, structure = [], [], {}
    with patch.object(retriever, "get_connection", lambda: nullcontext(db)):
        for kind, question, source, pages, terms in cases:
            hits = quality.retrieve_documents(question, 6, owner_sub="benchmark")
            found = {h["metadata"]["page"] for h in hits if h["metadata"]["source"] == source}
            recall.append(len(set(pages) & found) / len(set(pages)))
            if not terms:
                continue
            def supports(c):
                return c["metadata"]["page"] in pages and all(t in c["text"] for t in terms)
            evidence.append(int(any(supports(c) for c in hits)))
            relevant = [c for c in chunks if supports(c)]
            def intact(c):
                text = " ".join(c["text"].split())
                if kind == "columns":
                    return "North office Dispatch" in text
                if kind == "table":
                    return f"{terms[0]} | Batteries: {terms[1]}" in text
                if kind == "topic":
                    return "railway" not in text
                if kind == "heading":
                    return "Visitor rules" not in text
                if kind == "wide":
                    return f"{terms[0]} solar output is {terms[1]} watts" in text
                return True
            structure.setdefault(kind, []).append(int(any(intact(c) for c in relevant)))
    db.rollback()
    return dict(chunks=len(chunks), parse_seconds=round(parse, 3), indexed_seconds=round(total, 3),
                questions=len(cases), page_recall=mean(recall), evidence_hits=sum(evidence) if evidence else None,
                intact={k: sum(v) for k, v in structure.items()})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private", action="store_true")
    args = parser.parse_args()
    os.environ.update(DATABASE_URL=os.environ["VERSION_TEST_DSN"], PYTHON_DOTENV_DISABLED="1",
                      EMBEDDING_BACKEND="onnx", LOG_LEVEL="WARNING")
    from app.embeddings.embedder import embed_query
    embed_query("warmup")
    with TemporaryDirectory() as folder, database() as db:
        paths = [Path(folder) / "fixtures.pdf"]
        cases = fixtures(paths[0])
        if args.private:
            data = Path("data")
            labels = json.loads((data / "generation_evaluation_dataset.json").read_text(encoding="utf-8-sig"))
            cases = [("private", q["question"], q["expected_source"], q["expected_pages"], [])
                     for q in labels["questions"] if q["expected_pages"]]
            paths = [data / f for f in sorted({c[2] for c in cases})]
            if any(p.resolve().parent != data.resolve() for p in paths):
                raise ValueError("Unexpected source path")
        scores = {}
        for enabled in (False, True):
            scores[enabled] = measure(db, paths, cases, enabled)
            print("structured", enabled, json.dumps(scores[enabled]), flush=True)
        if scores[True]["page_recall"] < scores[False]["page_recall"]:
            raise ValueError("Page recall regression")
        if not args.private and (min(scores[True]["intact"].values()) < 4 or
                                 scores[True]["evidence_hits"] < scores[False]["evidence_hits"]):
            raise ValueError("Structured evidence regression")


if __name__ == "__main__":
    main()
