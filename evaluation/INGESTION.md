# Phase 4 PDF ingestion

## Setup and rollout

Install the usual ONNX or full Python environment. Run `python -m app.ingestion.ocr_data` from the repository root during setup and on every native Render build. Both Docker targets already do this. The installer verifies the SHA-256 digest of the pinned [English tessdata_fast model](https://github.com/tesseract-ocr/tessdata_fast/tree/87416418657359cb625c412a48b6e1d6d41c29bd) and writes it to .cache/tessdata. PyMuPDF runs OCR locally. Parsing never downloads a model or sends PDFs to an external OCR service.

Deploy the API first, then the frontend. Use a single API process for the in-memory job queue. The production service needs the updated build command in the [deployment guide](../docs/guide.md#hosted-api-and-frontend) before activating Phase 4. Run the scan fixture in the target environment. A missing model fails the scan upload. The parser keeps its original 45-second timeout and Linux address-space limit. The API still limits uploads to 20 MB, 500 pages, one million extracted characters and 1,500 chunks by default.

Set STRUCTURED_INGESTION=false and restart to use Phase 3 extraction and recursive splitting for future imports. Existing PDFs retain their duplicate identity. The parser version is recorded on newly indexed chunks. Identical uploads are skipped, so this release does not retroactively improve existing documents. A changed file uploaded as a version goes through the normal atomic version check. There is no migration or bulk reindex.

## How the pipeline works

- Pages with fewer than 40 selectable characters and a dominant image covering at least 45% of the page use English OCR. Rasterization is capped at 180 DPI, 2,600 pixels per side and four million pixels. MAX_OCR_PAGES defaults to 12. Exceeding the limit fails the upload as a whole. An ordinary text page keeps its original page number.
- Ruled tables with a usable first row repeat header labels alongside cells. The detector skips pages without enough grid lines. Borderless and merged tables, image-only tables, charts and handwriting need manual verification. The parser assumes the first row contains column names.
- Text lines with overlapping vertical ranges on opposite sides of the page are read down each column. Full-width lines break the page into bands. This heuristic can miss asymmetric layouts.
- Large type relative to the page median starts a section. Short headings accompany continuation chunks. For long prose, adjacent sentence embeddings from the existing MiniLM backend identify topic changes below 0.30 cosine similarity. The budget is 320 sentence embeddings per document. Long units, exhausted budgets and tables use the recursive size splitter. Overlap applies within sections only.

## Background uploads

The web client requests `Prefer: respond-async` on the existing upload and version endpoints. Immediate duplicates can return 200. Accepted jobs return 202 with a random job_id. Poll `GET /documents/jobs/{job_id}` using the same Google identity. Jobs progress from queued to processing and then complete with a result or failed with a code and safe detail. Other users receive 404. Omitting the header retains synchronous behavior.

One worker processes queued imports. The service admits at most four unfinished jobs and one per account. Authentication, rate limits, ownership checks, upload bounds and transactional version checks still apply. Result entries expire after 15 minutes or earlier under the 256-entry cap. The frontend stops polling after ten minutes. Synchronous requests and queued imports share the parser lock.

Jobs are process-local. A restart can interrupt work and lose job status. Refresh the library before retrying. Uncommitted work cannot replace the current version. The worker removes staged files on success or handled failure. Abrupt process termination can leave an orphaned file on persistent local disks. Inspect staging after a crash before restarting. A durable shared queue would be needed for multiple replicas.

## Reproduce

Set VERSION_TEST_DSN for a disposable local pgvector database as described in the [evaluation guide](README.md). Install the test requirements and cache MiniLM and English OCR data.

```sh
python -m evaluation.ingestion
python -m evaluation.benchmark --strategies --gate --output .cache/phase4-check
python -m pytest -q -s tests/test_versions.py -k background
```

The optional `python -m evaluation.ingestion --private` reads the four local evaluation PDFs and their labels. Both modes index temporary tables and roll back. No Groq calls are involved. The private comparison reprocesses those four files under each pipeline with the Phase 3 retrieval defaults. It does not reproduce every document in the live library.

## Observations

| Measurement | Phase 3 | Phase 4 |
| --- | ---: | ---: |
| Synthetic page hits in top six | 20/24 | 24/24 |
| Synthetic hits containing all requested terms together | 16/24 | 24/24 |
| Synthetic chunks | 36 | 40 |
| Web upload response on the same compressed fixture | 1.02 s (complete) | 0.18 s (queued) |
| Observed completion including polling | 1.02 s | 2.75 s |
| Historical mean expected page recall at six | 95.83% | 95.83% |
| Historical chunks | 696 | 804 |
| Four historical PDFs through temporary indexing | 11.4 s | 23.3 s |

An isolated local Windows ONNX API run with the compressed fixture sampled 273.4 MiB before upload, 412.2 MiB peak including Python parser descendants and 301.6 MiB after completion. The sum of process resident sets can double-count shared pages. Measure Linux container memory and concurrent query load before deploying on a constrained host.

Each of four fictional names occurs in six page types. The benchmark checks scan text, labeled table rows, column order, heading retention, topic separation and intact full-width lines. These are controlled formatting and retrieval checks. They do not establish general OCR accuracy or answer quality. The private evaluation has only 12 answerable cases. Timings are single local observations with a warm model, excluding remote database latency. Expect additional embedding work and storage for structured imports.
