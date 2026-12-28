# RAG Workspace

Ask questions across PDFs, follow up in the same conversation, and open the page behind an answer. Choose one paper, a subset of your library, or every active document.

**[Open the live demo](https://multi-document-rag-system-puce.vercel.app)** · [Run locally](#run-locally) · [Technical guide](docs/guide.md) · [Evaluation](evaluation/README.md)

![A scoped question about an orchard with a clickable citation and a source panel](docs/research.png)

## Try it in two minutes

1. Sign in with Google. The free API may take a moment to wake up.
2. Open **Documents** and upload a non-sensitive PDF, such as [Attention Is All You Need](https://arxiv.org/pdf/1706.03762). Wait for indexing to finish.
3. In **AI Research**, select that paper and ask “How many layers does the encoder have, and what are its two sub-layers?”
4. Follow up with “How does the decoder differ from it?” Open a citation and compare the answer with the indexed passage.

**Privacy.** The demo removes the temporary PDF after indexing. Extracted text, embeddings, filenames and versions remain in the database. Groq receives the question, relevant passages and recent conversation context for generation. Trash and account closure are reversible. Neither permanently erases stored data.

<details>
<summary>View the document library and upload notice</summary>

![Document library showing the upload notice and a versioned PDF](docs/library.png)

Both screenshots use fictional data from the browser test. You can explore the interface here without signing in.

</details>

## How an answer is built

```mermaid
flowchart LR
    A[React + TypeScript] -->|Google ID token| B[FastAPI]
    B -->|Upload| C[PDF extraction and OCR]
    C --> D[Chunking and ONNX embeddings]
    D --> E[(PostgreSQL + pgvector)]
    B -->|Question| F[Owner and document scoped retrieval]
    F <--> E
    F -->|Ranked passages| G[Groq]
    G --> H[Citation validation]
    H -->|Stream and sources| A
```

- **Document identity.** Re-uploading identical content avoids redundant indexing. New versions preserve earlier revisions. Searches use the active, visible version for the signed-in owner.
- **Evidence.** The system can decline questions with weak retrieval results. A valid citation points to a retrieved page, but a reader still needs to check whether the passage supports the claim.
- **Deployment.** Vercel serves the UI. A single Render worker runs the API with ONNX embeddings and a two-connection database pool. Neon stores the index. The full local installation also supports a PyTorch fallback.
- **Operations.** Daily token budgets, bounded concurrency and aggregate Grafana metrics help keep the demo within its hosting limits.

## What I measured

| Check | Result | Scope |
| --- | --- | --- |
| [Connection pooling](docs/phase-8.md) | 14.46 → 35.96 requests/s and 616 → 132 ms p95 | One Phase 7 run versus the final Phase 8 repeat. Short local runs with eight synthetic accounts, mixed library and query traffic, and a mocked model. |
| [Answer evaluation](evaluation/HOLDOUT.md) | 9/9 versus 7/9 correct in the published initial comparison | Same evidence for each prompt pair. Six fictional PDFs, nine reviewed questions and live Groq. |
| Production smoke test | Three cited answers and two page previews | One public paper, one initial question and two follow-ups. The cited pages were checked manually. |

These small tests answer different questions. Local throughput does not predict hosted capacity, and the smoke test does not measure accuracy across arbitrary PDFs. OCR works best on clear English scans. Complex tables, diagrams and handwriting can lose detail.

## Run locally

Use Python 3.11, Node.js 24, pnpm, an empty PostgreSQL database with pgvector available, a Groq key and a Google OAuth web client. Authorize `http://localhost:5173` as a JavaScript origin. See the [setup guide](docs/guide.md#8-installation-and-configuration) for Windows commands and configuration.

From the repository root, create and activate a virtual environment, then run the following in a POSIX shell. Use a new database for this walkthrough.

```bash
python -m pip install -r requirements-onnx.txt
python -m app.ingestion.ocr_data
createdb rag_demo
psql -v ON_ERROR_STOP=1 -d rag_demo -f database/schema.sql
cp -n .env.example .env
```

Set `DATABASE_URL` for that same database, `GROQ_API_KEY`, `GOOGLE_CLIENT_ID` and `EMBEDDING_BACKEND=onnx` in the ignored `.env`. Keep secrets out of frontend variables. The first model download needs network access.

```bash
python -m uvicorn app.api.main:app --port 8000
```

In a second terminal, run `pnpm install --frozen-lockfile` and `pnpm dev`, then open [localhost:5173](http://localhost:5173).

## Tests and engineering notes

The [safety workflow](.github/workflows/safety.yml) runs browser tests, secret and dependency checks, a migration rehearsal, API tests, retrieval evaluation and an ONNX image build. Use a disposable local database for integration tests. Never point the test suite at your library.

- [OCR and table evaluation](evaluation/INGESTION.md)
- [Streaming, follow-ups and source previews](docs/phase-6.md)
- [Interrupted uploads and backup recovery](docs/phase-7.md)
- [Load tests and deployment limits](docs/phase-8.md)
- [Backup, migration and rollback guide](docs/production-safety.md)
