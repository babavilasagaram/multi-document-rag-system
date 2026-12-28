# Multi-Document RAG System

See [Phase 8 capacity experiments](phase-8.md) for local benchmarks, rollout flags and overload behavior.

See [Phase 7 reliability and recovery](phase-7.md) for interrupted uploads, backup drills, aggregate quality metrics and rollout steps.

See [Phase 6 research workspace](phase-6.md) for conversation memory, scoped search, PDF previews, streaming, feedback and rollout instructions.

See the [production safety runbook](production-safety.md) for CI, backup verification, workspace migration, rollback and upload limits. Apply the schema update before running this branch against an existing database.

A full-stack, multi-document Retrieval-Augmented Generation (RAG) application built using **Python, FastAPI, LangChain, PostgreSQL, pgvector, Groq, React and TypeScript**.

The application allows users to upload PDF documents, retrieve relevant information from multiple documents, and generate context-grounded answers with source references through a web interface.

The project explores the complete RAG workflow: PDF processing, document chunking, embedding generation, vector storage, semantic retrieval, query expansion, Reciprocal Rank Fusion (RRF), grounded answer generation and citation validation.

Rather than focusing only on building a working RAG pipeline, this project also investigates how retrieval strategies and generation prompts affect answer quality.

---

## 1. Project Overview

The system retrieves information from multiple PDF documents and generates answers grounded in the retrieved content.

It consists of two main components:

- **Backend:** Handles document ingestion, embeddings, vector storage, retrieval, LLM generation and API requests.
- **Frontend:** Provides a web interface for uploading documents, viewing available documents and asking questions.

### Key Features

**Backend and RAG**

- Multi-document PDF ingestion.
- PDF text extraction using PyMuPDF.
- Wide-page PDF handling using separate left/right extraction.
- Recursive text chunking with configurable overlap.
- Direct ONNX Runtime embeddings with a PyTorch fallback.
- PostgreSQL vector storage with pgvector.
- SHA-256-based document version identification.
- Extraction-version-aware re-ingestion.
- Idempotent document ingestion.
- Single-query semantic retrieval.
- Multi-query retrieval.
- Reciprocal Rank Fusion (RRF).
- LLM-based answer generation using Groq.
- Numbered source citations with page references.
- Citation reference validation.
- Retrieval and generation evaluation experiments.

**Frontend**

- React-based user interface.
- PDF document upload.
- Upload progress tracking.
- Display of available documents.
- Question-and-answer interface.
- Display of generated answers and source references.
- Backend health-check integration.
- API error handling.

---

## 2. System Architecture

The application consists of three main workflows.

### A. Document Ingestion

PDF Documents → Text Extraction → Chunking → Embedding Generation → PostgreSQL / pgvector

The ingestion pipeline:

1. Loads PDF documents using PyMuPDF.
2. Extracts text page by page while preserving source and page metadata.
3. Recognizes image-based English pages, ruled tables and two-column text.
4. Splits text at headings and topic changes before applying size limits.
5. Generates 384-dimensional embeddings.
6. Stores document information, chunks and embeddings in PostgreSQL.

**Chunking configuration**

| Parameter            | Value                          |
| -------------------- | ------------------------------ |
| Chunk size           | 800 characters                 |
| Chunk overlap        | 150 characters                 |
| Chunking method      | Heading and semantic boundaries with recursive fallback |
| Embedding model      | all-MiniLM-L6-v2               |
| Embedding dimensions | 384                            |

### B. Question Answering

User Question → Query Embedding → Vector Retrieval → Context Preparation → LLM Generation → Citation Validation → Final Answer

The question-answering pipeline:

1. Converts the user's question into an embedding.
2. Retrieves relevant document chunks using vector similarity.
3. Optionally adds PostgreSQL full-text matches for the same owner.
4. Reranks by query coverage and filters duplicate evidence.
5. Checks for missing evidence before passing context to the language model.
6. Generates an answer using the supplied document context.
7. Validates citation references and formats source information.

### C. Frontend and Backend Communication

The React frontend communicates with the FastAPI backend through HTTP API requests.

The frontend supports the following operations:

| Operation                    | API endpoint        | Method |
| ---------------------------- | ------------------- | ------ |
| Backend health check         | `/health`           | GET    |
| Process liveness              | `/health/live`      | GET    |
| Database and embedding readiness | `/health/ready`   | GET    |
| Retrieve available documents | `/documents`        | GET    |
| Upload a PDF document        | `/documents/upload` | POST   |
| List version history         | `/documents/{id}/versions` | GET |
| Add a revision               | `/documents/{id}/versions?expected_version=1` | POST |
| Ask a question               | `/query`            | POST   |

The frontend API client uses `VITE_API_BASE_URL` to configure the backend address.

---

## 3. Document Ingestion and Versioning

Each library entry has a permanent `document_id`. Each revision has its own
filename, version number, content hash, indexing timestamp and chunks.
The hash combines the PDF's SHA-256 with the extraction version.

- A normal upload of an already indexed PDF returns the active match. Different
  content with the same filename creates a separate document.
- Select **New version** on the intended document to replace its searchable
  contents. The API expects the current version and a multipart `file`.
  A stale revision or content already active on another document returns 409.
- A replacement commits the new chunks and active version together. Search and
  citations use only current revisions. The history button lists prior versions.
  Indexed text, metadata and vectors are retained. Temporary uploaded PDFs
  are removed after processing, so this is not an archive of the original files.
- For an older UUID-only upload, use **New version** with the identical PDF
  and correct filename. A matching version hash lets the app repair the
  display name without replacing chunks. Filenames absent from legacy records
  cannot be inferred reliably. The migration never merges documents.
- Direct directory ingestion still identifies files by normalized source path.
  Changes to that path's contents create a new revision.

The API currently assumes a trusted shared workspace. Restrict access before
enabling document replacement for untrusted users.

**Current extraction version:** `v2`

The [Phase 4 ingestion benchmark](../evaluation/INGESTION.md) covers layout handling, OCR, chunking, upload timing, deployment and rollback. Existing document versions remain untouched.

---

## 4. Retrieval Strategies

The API uses one query. Its [Phase 3 defaults and benchmarks](../evaluation/README.md#phase-3-retrieval) cover duplicate filtering, optional full-text search, reranking and early abstention. Multi-query fusion remains available for experiments.

### Single-Query Retrieval

The user's question is converted into an embedding, and PostgreSQL retrieves the most similar document chunks.

The vector search uses pgvector's cosine-distance operator:

`<=>`

Similarity is calculated as:

`Similarity = 1 - Cosine Distance`

### Multi-Query Retrieval

Instead of relying on a single formulation of a question, the system accepts multiple query variations.

Each query independently retrieves relevant chunks. Their results are then combined using Reciprocal Rank Fusion.

### Reciprocal Rank Fusion (RRF)

RRF combines rankings from multiple retrieval results without requiring their similarity scores to be directly comparable.

[
RRF(d)=\sum\_{r \in R}\frac{1}{k+rank_r(d)}
]

Where:

- (d) is a document chunk.
- (R) represents the retrieval rankings.
- (rank_r(d)) is the position of the chunk in a ranking.
- (k) is a configurable constant, defaulting to 60.

The final results are ranked using their fused scores.

---

## 5. Answer Generation and Citation Validation

The generation component uses:

- Groq-hosted `openai/gpt-oss-120b`.
- LangChain prompt templates.
- Context-grounded answer generation.
- Configurable prompt templates.
- Explicit abstention instructions.

The model receives retrieved document chunks with numbered source references.

The prompt instructs the model to:

- Answer using the provided context.
- Avoid inventing facts or references.
- Abstain when the context does not contain the answer.
- Use the supplied source references.

### Citation Validation

The citation validator checks generated references before formatting them.

It supports citation formats such as:

- `[1]`
- `【1】`
- `【1†L1-L4】`

Valid references are converted into source and page information.

**Important limitation:** Citation validation checks reference presence and validity. It does not independently prove that a cited passage semantically supports the generated claim. Invalid or missing citations produce an error response; automatic regeneration is not implemented.

---

## 6. Technology Stack

### Backend

| Technology            | Purpose                            |
| --------------------- | ---------------------------------- |
| Python                | Main programming language          |
| FastAPI               | Backend API                        |
| LangChain             | LLM prompt and generation pipeline |
| ONNX Runtime          | Default CPU embedding inference    |
| Sentence Transformers | PyTorch fallback                   |
| all-MiniLM-L6-v2      | Embedding model                    |
| Groq                  | LLM inference                      |
| PostgreSQL            | Persistent storage                 |
| pgvector              | Vector similarity search           |
| PyMuPDF               | PDF text extraction                |
| pytest                | Automated testing                  |

### Frontend

| Technology     | Purpose                                |
| -------------- | -------------------------------------- |
| React 19       | User interface                         |
| TypeScript     | Type-safe frontend development         |
| Vite 8         | Frontend development and build tooling |
| Tailwind CSS 4 | Styling                                |
| lucide-react   | Icons                                  |
| pnpm           | Package management                     |

---

## 7. Project Structure

```text
multi-document-rag-system/
│
├── app/                       # Backend application
│   ├── api/                   # FastAPI application and routes
│   ├── database/              # Database connection and vector store
│   ├── embeddings/            # Embedding generation
│   ├── generation/            # LLM answer generation
│   ├── ingestion/             # PDF loading and chunking
│   └── retrieval/             # Semantic and multi-query retrieval
│
├── database/                  # Database schema
│
├── data/                      # Evaluation data and results
│
├── evaluation/                # RAG evaluation scripts and results
│
├── experiments/               # Experimental workflows
│
├── scripts/                   # Utility scripts
│
├── tests/                     # Automated and experimental tests
│
├── src/                       # React frontend source
├── public/                    # Static frontend assets
│
├── index.html                 # Frontend HTML entry point
├── package.json               # Frontend dependencies and scripts
├── pnpm-lock.yaml             # Frontend dependency lockfile
├── vite.config.ts             # Vite configuration
├── tsconfig.json              # TypeScript configuration
│
├── .env.example               # Environment variable template
├── .gitignore
├── requirements.txt           # Default backend with PyTorch fallback
├── requirements-onnx.txt      # ONNX-only runtime
├── requirements-test.txt      # Test and benchmark tools
└── README.md
```

---

## 8. Installation and Configuration

### Prerequisites

- CPython 3.11 (tested on 3.11.9).
- Node.js compatible with the installed Vite version.
- pnpm.
- PostgreSQL.
- pgvector extension.
- Groq API key.
- Google OAuth web client ID with your frontend origin authorized.

### Clone the Repository

```bash
git clone https://github.com/babavilasagaram/multi-document-rag-system.git

cd multi-document-rag-system
```

### A. Backend Setup

**Create a virtual environment**

```bash
python -m venv venv
```

Activate it on Windows PowerShell:

```powershell
.\venv\Scripts\Activate.ps1
```

**Install backend dependencies**

Use the default profile to keep automatic PyTorch fallback. On Linux
x86-64 with CPython 3.11 this selects a hash-pinned CPU wheel from
PyTorch for glibc 2.28 or newer, avoiding the CUDA dependencies.

```bash
python -m pip install -r requirements.txt
python -m pip check
python -m app.ingestion.ocr_data
```

For a smaller deployment without PyTorch, use a separate fresh environment,
install only `requirements-onnx.txt` and set `EMBEDDING_BACKEND=onnx`.
Installing this file over an existing environment leaves PyTorch installed.
To restore fallback support, install `requirements.txt` and set the mode to
`auto`. Keep test tools out of the production install.

**Configure environment variables**

Create a `.env` file in the project root using `.env.example` as a reference.

```env
DATABASE_URL=postgresql://localhost:5432/rag_db

GROQ_API_KEY=your_groq_api_key
GOOGLE_CLIENT_ID=your-web-client-id.apps.googleusercontent.com
```

Never commit your actual `.env` file or API keys.

### Google Sign-In and document ownership

Create a [Google OAuth web client](https://developers.google.com/identity/gsi/web/guides/get-google-api-clientid).
Authorize the exact JavaScript origins used by the UI, including the development
port and the HTTPS deployment origin. Match them in `CORS_ORIGINS`. Set only
the public web client ID on the backend. No Google client secret is required.
Use HTTPS outside localhost. Restrict access in Google Cloud before opening
the service to users who can consume your Groq quota.

The browser obtains the client ID from `GET /auth/config`, uses Google's
button and checks the ID token via `GET /auth/me`. Every document and query
request requires `Authorization: Bearer <Google ID token>`. The API checks
the signature, issuer, audience and expiry before using the Google subject
as owner. Sign-out clears the in-memory credential and workspace. Refreshing
requires sign-in again. An issued token remains usable until expiry.

All document operations use the owner's scope, including duplicate checks,
version changes, retrieval before ranking and citations. Foreign document IDs
return 404. Direct database access is privileged. Offline Python tools default
to unassigned rows only. Pass `owner_sub` explicitly to `ingest_pdf` and
`retrieve_documents` for an owned corpus. Keep database credentials private.

#### Upgrade an existing versioned installation

1. Verify backups and restore them to disposable databases first. Obtain the
   designated owner's **Google account ID** from Settings after signing in
   to a separate staging instance with the same Google client.
2. Stop all old application instances and writers. Older builds lack ownership
   filters and must never serve a database containing multiple accounts.
3. From the project root run the dry run below, confirm counts, then apply.
   Enter the verified numeric ID when prompted. Repeat separately for
   `NEON_DATABASE_URL` only after checking the local upgrade.

```powershell
python -m scripts.assign_owner --database DATABASE_URL
python -m scripts.assign_owner --database DATABASE_URL --apply
```

The transaction adds the owner column and index and assigns unowned documents.
It refuses mixed owners and checks document, revision and chunk counts.
Before committing, it compares binary SHA-256 fingerprints of every original
column in primary-key order, excluding only the new document owner. This
requires two full reads over the database connection while writes and reads
are locked. Schedule downtime and use a direct PostgreSQL connection.
Compare restored and migrated data before reopening traffic. Never grant legacy
documents to the first user who signs in. New installations use `database/schema.sql`.

### Deployment settings and probes

#### Account limits

Apply the `CREATE TABLE IF NOT EXISTS api_rate_limits` statement from
`database/schema.sql` to existing versioned, owner-aware databases before
starting this release. New databases get it during schema initialization.
Readiness checks that the table exists. The API needs SELECT, INSERT and
UPDATE privileges on it. No stored document needs to be rewritten.

| Setting | Default | Counts |
| --- | ---: | --- |
| READS_PER_MINUTE | 120 | Document lists and version histories |
| QUERIES_PER_MINUTE | 15 | Questions |
| UPLOADS_PER_MINUTE | 10 | New PDF and replacement requests |
| MAX_DOCUMENTS_PER_USER | 50 | Stored document identities |
| MAX_UPLOADS_PER_DAY | 25 | Saved revisions, including first uploads, in the previous 24 hours |

The first three settings use fixed PostgreSQL clock minutes. Each account
has at most one row per operation, shared by all workers. A duplicate consumes
an upload attempt but no storage quota. A full library can still accept new
versions. Existing content stays readable if limits are reduced. Temporary
limits return 429 with `Retry-After`, and the document cap returns 403.
These limits apply after authentication. Use hosting or proxy controls for
anonymous traffic and request body limits.

#### Hosted API and frontend

Use a separate Google web client for the exact HTTPS frontend origin. Set
the backend's `GOOGLE_CLIENT_ID` to that client and `CORS_ORIGINS` to a JSON
array containing that origin. Keep the database URL and Groq key exclusively
in the API service's secret settings. Set `VITE_API_BASE_URL` to the HTTPS
API origin before building the frontend. Never put credentials in Vite variables.

For a native Python service with the CPU fallback, build with
`python -m pip install -r requirements.txt && python -m pip check && python -m app.ingestion.ocr_data && python -c "from app.embeddings.onnx_backend import cache_model; cache_model()"`.
Use a writable `HF_HOME` inside the build output so weights persist at runtime.
Start one worker with `python -m uvicorn app.api.main:app --host 0.0.0.0 --port "$PORT" --no-access-log`.
Verify readiness and a protected request before promoting a frontend release.

#### Generation budgets and monitoring

Before starting this release on an existing database, back up and verify a
restore. Run just the additive `CREATE TABLE IF NOT EXISTS generation_usage`
statement from `database/schema.sql`. The API needs SELECT, INSERT and UPDATE
on this table. Do not reset counters during a deploy. Old releases can ignore
the table during rollback.

The API reserves generation capacity in PostgreSQL after retrieval passes the
similarity threshold. Limits apply across workers and reset at 00:00 UTC.

| Setting | Default | Purpose |
| --- | ---: | --- |
| `LLM_DAILY_TOKENS` | 1,000,000 | All accounts combined |
| `LLM_USER_DAILY_TOKENS` | 100,000 | Per verified account |
| `LLM_MAX_OUTPUT_TOKENS` | 2,048 | Per model response, including reasoning where applicable |

Set either daily limit to zero to stop new API generations. Listing, history
and uploads still work. An over-budget request returns 429 with the code
`daily_budget_exceeded` and a `Retry-After` header. No provider call is made
for an empty library or retrieval below the threshold.

The estimate for the configured model is formatted prompt bytes plus 512 for
chat framing plus the output cap. The remaining budget must cover this
reservation. Successful calls reconcile to reported token usage, including
any excess. Verify this estimate when changing models. Errors, missing usage
and interrupted settlements retain the reservation until the UTC reset.
The ledger stores one row per Google subject and day plus a shared total.
It contains no prompts, documents or generated text. Direct offline experiments
without an owner and other uses of the provider key are outside this API budget.
Set provider-side spending limits separately for financial protection.

For the hosted API, store a unique random `METRICS_TOKEN` (at least 32
characters) in the backend and your private local `.env`. Never prefix it
with `VITE_`. Run `python -m scripts.monitor` for a read-only snapshot.
The command exits 2 when daily usage reaches 80% or the global budget is zero.
The protected `GET /metrics` endpoint requires a bearer token and returns
404 when disabled. Request counters, latency histograms, stage timings,
in-flight requests and RSS are per worker and reset at restart. Daily budget
gauges read the shared ledger. Avoid summing those gauges across replicas.

The API logs budget warnings and denials, unconfirmed usage and settlement
failures.

#### Grafana Cloud history and email

For a single API worker on Render, use [Grafana Cloud's HTTP metrics
endpoint](https://grafana.com/blog/how-to-use-http-apis-to-send-metrics-and-logs-to-grafana-cloud/).
This is independent of the protected scrape endpoint. While the process runs,
a background task sends aggregates approximately once a minute, including
one read of the global UTC budget. No database migration is needed.

1. Create a stack-scoped access policy with only `metrics:write`. In Render,
   set `GRAFANA_METRICS_URL` to the Prometheus remote write URL ending in
   `/api/prom/push`, `GRAFANA_METRICS_USER` to the numeric metrics instance ID
   and `GRAFANA_METRICS_TOKEN` to the policy token. Set `GRAFANA_PUSH_ENABLED=1`
   in the service environment and redeploy. The app derives the Grafana
   Influx write URL and ignores local dotenv files for this opt-in.
2. For initial setup only, put `GRAFANA_URL` (stack HTTPS origin) and a short-lived
   `GRAFANA_SERVICE_TOKEN` with dashboard and alert provisioning permissions
   in the local ignored `.env`. Run
   `python -m scripts.grafana --email you@example.org` from the project root.
   The script creates missing resources under **RAG on Render** using
   `grafanacloud-prom`. It leaves existing dashboards, rules and global
   notification policies alone. Check for drift manually on subsequent runs.
   Remove the setup token after verification.
3. Open **API health** and **Groq usage**. Verify recent samples for
   `rag_process_rss_bytes{job="rag-api"}` and `rag_budget_read_ok` equal to 1
   for the budget check. Rate charts need two samples and query charts
   require actual query traffic. Use the **RAG operations** contact point
   test and verify delivery. Check the six rules under **Render API**.

Email thresholds include 80% daily spend for two minutes, five estimated
5xx responses in five minutes, query p95 above 15 seconds for five minutes,
three estimated failed or unconfirmed attempts in ten minutes, failed budget
reads for two minutes and RSS above 450 MiB for three minutes.
Counters are sampled, so short bursts across restarts can be missed.
Silence is treated as normal for sleeping instances. This cannot detect
a complete outage or stopped exporter. Inspect Render logs for
`metrics_push_misconfigured`, `metrics_push_failed` or `metrics_budget_unavailable`.
To stop exporting, set `GRAFANA_PUSH_ENABLED=0` and redeploy.

#### Alternative continuous scraping

For continuous availability checks, configure a separate
Prometheus server with [the scrape configuration](../monitoring/prometheus.yml),
mount the token outside the repo and configure Alertmanager destinations.
[Alert rules](../monitoring/alerts.yml) cover scrape failures, API errors, slow
queries, usage reconciliation and budget pressure. Continuous scraping
can prevent an idle service from sleeping and consume hosting hours.

#### Configuration and probes

Install the updated backend requirements before restarting. Process variables
override the project-root `.env`. See `.env.example` for the defaults. Use a
JSON list of exact origins for `CORS_ORIGINS`. For a deployment on Neon,
put the Neon DSN in the host's `DATABASE_URL` secret. `NEON_DATABASE_URL`
is for explicit maintenance operations such as comparison and ownership migration.

Keep the existing `/health` for frontend compatibility. Configure the host's
process check at `/health/live` and traffic readiness at `/health/ready`.
Readiness checks for a configured client ID, the ownership column and the active
document view, then embeds a short string locally. It does not test Google sign-in.
It returns 503 on failure and never contacts Groq. Allow time for model loading
at startup. Set the probe timeout above the database connection timeout.

The default database connection timeout is 5 seconds per host and the
transaction-local statement timeout is 30 seconds per statement. Groq uses
an explicit retry for connection failures and server errors, with one retry and a 30-second
per-attempt timeout by default. These are not end-to-end deadlines. The API
does not automatically replay uploads or database writes.

Application logs use JSON with a request ID, route template, status and
durations. The ID is returned as `X-Request-ID`. Error bodies retain
`detail` and add `code` and `request_id`. Disable separate access logs
that record raw URLs when deploying, for example on a POSIX host:

```bash
python -m uvicorn app.api.main:app --host 0.0.0.0 --port "$PORT" --no-access-log
```

Keep the default chunk size and overlap to preserve the current ingestion
hash. A different configuration changes the hash for future ingestions.
Use **New version** to re-index an existing document intentionally.

### Embedding configuration

The default `EMBEDDING_BACKEND=auto` loads direct CPU ONNX at startup and
falls back to PyTorch if initialization fails. Set `onnx` to fail fast
on memory-limited hosts, or `torch` to force the fallback. Both paths
use the same MiniLM revision and `EMBEDDING_BATCH_SIZE=4` by default.
Restart the backend after changing settings. The first run requires
Hugging Face access unless the pinned model files are already cached.
The default install loads PyTorch only when selected or needed at startup.
Inference errors after startup propagate. For offline use, cache the model
files for each enabled runtime before setting `HF_HUB_OFFLINE=1`.

### B. Database Setup

The project requires PostgreSQL with the pgvector extension.

1. Create a PostgreSQL database.
2. Ensure pgvector is installed.
3. For an existing database, take a verified backup and stop old API and
   ingestion processes. Old writers can delete historical chunks and old
   readers will search all versions. Run the upgrade before starting this
   branch. Use a maintenance window for the index and foreign-key changes.
4. Run the same transactional schema for a fresh database or an upgrade.

```bash
psql -v ON_ERROR_STOP=1 -U postgres -d rag_db -f database/schema.sql
```

The schema defines:

- `documents`: document source information and content hashes.
- `document_versions`: original filenames and hashes for each revision.
- `document_chunks`: text, metadata and 384-dimensional embeddings for all revisions.
- `active_document_chunks`: current revisions for search and retrieval benchmarks.

Existing documents and chunks become version 1 with unchanged IDs. Compare
document and chunk counts before and after the first upgrade and verify that
the active view contains all initial chunks. The script can be rerun.
If reverting after new revisions were added, keep the upgraded database
intact and restore the backup separately before switching application versions.

### C. Frontend Setup

The frontend is located in the repository root.

**Install frontend dependencies**

```bash
pnpm install
```

**Configure the backend API URL**

The frontend reads the backend address from `VITE_API_BASE_URL`.

For local development, the frontend defaults to:

```text
http://127.0.0.1:8000
```

To override it, create a `.env.local` file in the project root:

```env
VITE_API_BASE_URL=http://127.0.0.1:8000
```

For deployment, replace this value with the deployed backend URL.

### Private Linux staging with Docker Compose

Run from the repository root in PowerShell with Docker Desktop in Linux mode
and a working `GROQ_API_KEY` in the ignored `.env` file. The API listens on
`127.0.0.1:18080`. Compose uses its own temporary pgvector database and
ignores your local and Neon database URLs. Stopping the database discards
all staging data. Use synthetic documents only.

The default build includes ONNX and the CPU PyTorch fallback. For an
ONNX-only run, set `$env:STAGE_PROFILE = 'onnx'` before starting the stack.
The first startup needs network access to download model weights.

```powershell
$env:STAGE_PASSWORD = [guid]::NewGuid().ToString('N')
docker compose -p rag-smoke -f compose.staging.yaml up --build -d --wait --wait-timeout 240
Get-Content -Raw scripts/smoke_staging.py | docker compose -p rag-smoke -f compose.staging.yaml exec -T api python -
```

The smoke test requires an empty database. It checks health and anonymous
rejection over HTTP. A separate in-process test client uses an ephemeral
signing key for authenticated requests. The running API never accepts that
key. Configure a real Google client ID to test browser sign-in separately.
The test checks empty retrieval,
duplicate uploads, version history and stale updates. It sends a synthetic
question and passage to Groq and checks the answer against version 2, page 1.
To try the UI, build it with `VITE_API_BASE_URL=http://127.0.0.1:18080` and
preview it at `http://127.0.0.1:4173`.

Run this in the same shell after testing, including after a failed run.

```powershell
docker compose -p rag-smoke -f compose.staging.yaml down
Remove-Item Env:STAGE_PASSWORD
```

---

## 9. Supplying PDF Documents

The original PDF documents used during development are intentionally not included in this GitHub repository.

Users must provide their own PDF documents before running the ingestion pipeline.

1. Create the `data/` directory if it does not already exist.
2. Place your PDF documents inside it.
3. Run the ingestion pipeline on the supplied documents.

Example:

```text
data/
├── example_document_1.pdf
├── example_document_2.pdf
└── example_document_3.pdf
```

The project does not automatically download or provide the original development PDFs.

**Important:** Do not commit private, copyrighted or sensitive documents to your own public repository unless you have permission to share them. Keep actual source documents out of Git unless redistribution is permitted.

---

## 10. Running the Application

The backend and frontend run as separate development processes.

### A. Start the Backend

Activate the Python virtual environment and run:

```bash
uvicorn app.api.main:app --reload
```

The backend should be available at:

```text
http://127.0.0.1:8000
```

FastAPI documentation:

```text
http://127.0.0.1:8000/docs
```

### B. Start the Frontend

Open a separate terminal in the project root:

```bash
pnpm dev
```

Vite will display the local development URL, typically:

```text
http://localhost:5173
```

Open that URL in your browser.

### C. Build the Frontend

To generate a production frontend build:

```bash
pnpm build
```

To preview the production build locally:

```bash
pnpm preview
```

---

## 11. Running the RAG Pipeline Directly

### Ingest a Single PDF

```python
from app.ingestion.pipeline import ingest_pdf

result = ingest_pdf("data/example_document.pdf")
print(result)
```

### Ingest a Directory

```python
from app.ingestion.pipeline import ingest_directory

results = ingest_directory("data")
print(results)
```

Unchanged document versions are skipped automatically.

### Run Retrieval

```python
from app.retrieval.retriever import retrieve_documents

results = retrieve_documents(
    "What is the Transformer architecture?",
    top_k=5
)
```

### Run Multi-Query Retrieval

```python
from app.retrieval.retriever import retrieve_multi_query

queries = [
    "What is positional encoding?",
    "Why does the Transformer need positional information?"
]

results = retrieve_multi_query(
    queries,
    top_k_per_query=5,
    final_k=10
)
```

---

## 12. Evaluation and Experimental Results

See the [Phase 2 and 3 benchmarks](../evaluation/README.md) for page-level retrieval results, reviewed synthetic answers, CI regression checks and limitations of the historical chunk labels below.

An important part of this project is evaluating retrieval and generation rather than assuming that a working pipeline produces reliable answers.

### A. Retrieval Evaluation

A manually judged dataset containing 20 questions about the original Transformer paper was used to compare retrieval approaches.

**Historical retrieval results**

| Strategy          |  Recall\@5 | Precision\@5 |     MRR\@5 |    nDCG\@5 |
| ----------------- | ---------: | -----------: | ---------: | ---------: |
| Baseline          |     60.39% |       55.00% |     90.00% |     68.77% |
| Candidate Pooling |     64.27% |       58.00% | **94.17%** |     72.35% |
| RRF               | **65.11%** |   **59.00%** |     91.00% | **73.76%** |

**Observations**

- RRF achieved the highest Recall\@5, Precision\@5 and nDCG\@5.
- Candidate Pooling achieved the highest MRR\@5.
- Multi-query approaches improved retrieval coverage over the baseline in this experiment.

**Evaluation limitations**

- The dataset contains only 20 questions.
- All questions focus on one research paper.
- Relevance judgments were manually created using a pooled candidate set and are not exhaustive.
- The comparison does not isolate the effect of fusion from query expansion.

These results represent a historical experiment, not current retrieval performance after PDF extraction v2. Re-ingestion generated new chunk IDs, so the earlier relevance judgments cannot be used directly against the updated database without remapping and re-evaluation.

### B. Generation Evaluation

A manually reviewed evaluation set contained:

- 16 questions.
- 12 answerable questions.
- 4 unanswerable questions.

**Historical manual quality review**

| Metric                 |            Score |
| ---------------------- | ---------------: |
| Overall quality        | 123/128 (96.09%) |
| Answerable questions   |            91/96 |
| Unanswerable questions |            32/32 |

The review considered:

- Factual correctness.
- Semantic faithfulness.
- Completeness.
- Citation accuracy.

The unanswerable questions were correctly handled in all four reviewed cases.

**Important:** These are manually assigned scores on a small curated evaluation set. They are not automated measures of general answer accuracy or proof of production reliability. The generation evaluation also predates the PDF extraction v2 update.

The original generation evaluation dataset is not included in the tracked repository files. The reported historical results are retained for project documentation, but the experiment is not fully reproducible from the repository alone.

### C. Prompt Experiments

Additional experiments investigated:

- Full prompt comparisons.
- Completeness-focused instructions.
- Context ordering.
- Context additions.
- Generalization of prompt changes.

The experiments showed that adding more instructions does not necessarily improve answer quality. Some prompt changes improved individual responses, while others reduced the aggregate manual quality score.

No experimental prompt modification was adopted into the production generator solely on the basis of an isolated improvement.

---

## 13. Testing

After installing either backend profile, add the test dependencies and run
the targeted suite in the same environment.

```bash
python -m pip install -r requirements-test.txt
python -m pip check
python -m pytest -v tests/test_auth.py tests/test_api.py tests/test_embedding_backend.py tests/test_chunker.py tests/test_citation_validation.py tests/test_backend.py tests/test_monitoring.py
```

The ONNX-only profile skips the real PyTorch
fallback check. Coverage includes the following.

- API responses, upload checks and query handling.
- Backend selection, real fallback inference and batch boundaries.
- PDF extraction through embedding using a temporary generated document.
- Chunk generation.
- Metadata preservation.
- Chunk-size constraints.
- Citation formatting.
- Invalid citation rejection.
- Missing citation rejection.

Other scripts under `tests/` are used for manual checks, integration workflows, retrieval experiments and generation experiments.

Some other test modules run ingestion or external requests on import.
Use the explicit list above to avoid collecting those scripts.

For database integration tests, provision a disposable local pgvector database
named `rag_versions_test`, apply `database/schema.sql`, and set
`VERSION_TEST_DSN` to its connection string with host `127.0.0.1`.
Run `python -m pytest -q tests/test_versions.py`. Set `RAG_LOAD_TEST=1` and
add `-s` to run the optional 160-request mixed load test across eight signed
test identities. It uses real embeddings, pgvector, and a local replacement
for generation. Its latency excludes Groq and the public network.
For a sustained run, set `RAG_SOAK_SECONDS=300` and run
`python -m pytest -q -s tests/test_versions.py::test_sustained_load`.
Eight workers alternate between reads and queries with synthetic libraries.
The test checks isolation, accounts for every simulated generation and prints
latency percentiles, throughput and process memory. It raises limits in the
test process only. The default suite tests enforcement separately.
These tests write revisions
and leave their records in the disposable database.

### Backend benchmarks

Use the default profile with the test dependencies for these Windows
benchmarks. Run each command from the repository root in a fresh process.

```powershell
python -m experiments.backend_memory auto
python -m experiments.backend_memory torch
python -m experiments.compare_database local
python -m experiments.compare_database neon
```

The memory test runs a loopback Uvicorn server and client in one process.
It requires local PostgreSQL and the two PDFs named in the script.
It performs five queries and two temporary uploads with real extraction,
chunking and embedding. Groq responses, duplicate lookup and storage are
simulated. Peak working set includes the test client.

The comparison uses a read-only transaction and the 20 canonical questions
in `data/evaluation_dataset_expansion_v1.json`. The local target uses
`DATABASE_URL` on localhost. The Neon target requires a separate
`NEON_DATABASE_URL` in your private `.env`. Only IDs and similarity scores
are retrieved for ranking comparisons. Matching ranks measure backend
equivalence, not answer quality.

---

## 14. Current Limitations

- OCR targets clear English scans. It may miss handwriting, other languages and mixed pages with substantial selectable text.
- Complex PDF layouts, tables, charts and diagrams may not be extracted accurately.
- Wide-page extraction improves reading order for tested two-page spreads but is not a universal layout parser.
- Citation validation does not establish semantic entailment between claims and cited passages.
- The original retrieval dataset centers on one paper. The newer fictional PDF suites cover more cases but remain small.
- CI checks the browser workflow, API, migrations, ownership and synthetic retrieval. The heavy load scenarios are opt-in.
- Clean installs were verified on Windows x86-64 with cached weights and in
  local Linux Docker staging with first-time model downloads.
- Production-scale performance, concurrency and reliability have not been established.
- A live smoke test verified Google sign-in, a scoped question, two follow-ups and citations. The larger throughput tests used a simulated provider.

---

## 15. Project Objective

The objective is to understand and implement a practical full-stack multi-document RAG system while developing the ability to evaluate its individual components.

The project emphasizes:

- Reliable document ingestion.
- Retrieval quality and ranking.
- Context-grounded answer generation.
- Citation correctness.
- Frontend and backend integration.
- Reproducible experiments.
- Evidence-based engineering decisions.

The focus is not simply to make a RAG application work, but to understand where it succeeds, where it fails and how its performance can be measured and improved.
