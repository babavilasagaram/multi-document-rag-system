# Phase 7 reliability and recovery

## Safe release order

1. Verify recent local and Neon backups and rehearse on an isolated restore. Pause new uploads and drain the previous worker. Apply database/schema.sql before starting this API. The changes add upload_jobs and indexes. They leave document IDs, contents, versions, account state and ratings intact.
2. Keep one API worker and one active instance. The executor and conversation cache are local. Avoid overlapping workers during a deployment. The database records upload receipts, but cannot coordinate two running executors. Release the API before the UI. To roll back, drain work, revert the UI first and leave the additive schema intact.
3. On staging, check an interrupted upload and same-file retry, sign-out isolation and a real streamed response through the proxy. No retrieval parameters or model choices change in this release.
4. Provision the additional Grafana dashboard only after review. Register the optional Windows task separately from the existing daily backup. No task, migration or service activation happens on import.

## Recovery in the workspace

- A failed, stopped or interrupted answer returns the question to the editor. No automatic generation retry occurs. Stopping a stream cannot guarantee the provider stops billing. A partial draft never becomes a previous answer. Use **Start fresh with question** after an expired conversation. Review the document selection if the library changed.
- The draft and selected IDs survive in-app navigation in the current signed-in workspace. They clear on refresh, workspace closure or sign-out. No question text is saved to browser storage. Shift+Enter inserts a newline. **Copy with sources** includes document IDs, versions and pages and requires browser clipboard permission.
- In Documents, choose **Resume indexing** after a refresh or restart. The authenticated POST /documents/jobs/resume checks the owner's pending job. It reuses active work or checks the file fingerprint before restarting. Queued and processing states are separate from transfer percentage. A verified replacement through POST /documents/jobs/{job_id}/retry retains the original name and version precondition. A changed version requires review. Check the refreshed library first because the write may have completed before the receipt was updated.
- Receipts can be accessed for one hour after submission and expire from the table on a subsequent successful submission. They contain owner ID, filename, file identifier, fingerprint, version target and status. The database contains no PDF bytes. Normal indexing deletes its temporary PDF. A crash can leave an orphan on a persistent volume. Review stale files separately after draining work. Never serve the upload directory. A lost temporary volume or changed indexing signature can require a fresh upload.
- Resumption is user initiated. If no pending job remains, refresh before submitting another PDF. A recovering version upload still checks owner, trash state and expected version. Duplicate protection also runs in the existing storage transaction.

## Optional encrypted export and alerts

The existing backup stays on D:. Use a reviewed, stable checkout containing venv_audit with the existing PostgreSQL tools, Python 3.11+, psycopg, dotenv and cryptography. The following are example Windows paths. Keep the private key in a restricted directory, save a separate secure recovery copy and test recovery before relying on it. Never commit a key. Losing it prevents decryption.

```powershell
$python = '.\venv_audit\Scripts\python.exe'
& $python -m scripts.recovery
& $python -m scripts.recovery --generate-key C:\Private\rag.recovery-key
& $python -m scripts.recovery --drive E:\RAG-Copies --key C:\Private\rag.recovery-key --rehearse
.\scripts\register-recovery.ps1 -Preview -Destination E:\RAG-Copies -KeyFile C:\Private\rag.recovery-key
```

The health check validates the latest timestamped pair, status, age (30 hours), sizes and SHA-256 digests. It fails on a newer incomplete run. Export requires an existing destination directory. Both dumps and manifests are individually encrypted and authenticated with Fernet, then decrypted for comparison. Each input is capped at 64 MiB to bound normal memory use. Exports never replace files. Investigate incomplete or damaged copies separately. No automatic pruning occurs. These backups exclude original PDFs and secrets.

After reviewing paths, omit -Preview to register a separate 12:30 signed-in Windows task with missed-start catch-up. Omit both path arguments for health checks only. The task shows a local warning on failure and exits unsuccessfully. Sunday exports rehearse both restores using short-lived password-protected loopback databases. The PC must run the task for alerts. Check Task Scheduler history independently for failures to launch. A disconnected drive, delayed backup or an overlapping catch-up can trigger an alert.

For disaster recovery without the original backup directory, use a trusted encrypted timestamp directory and a new private output path on a protected disk.

```powershell
& $python -m scripts.recovery --recover-from E:\RAG-Copies\TIMESTAMP --key C:\Private\rag.recovery-key --output D:\Private\FreshRestore
```

The result contains plaintext dumps and manifests. Follow [the restore runbook](production-safety.md) on fresh databases. Verify fingerprints and reconcile later writes before any cutover.

## Research quality dashboard

The existing Grafana installer provisions **RAG · Research quality** alongside health and usage. It leaves matching dashboards intact. Run the existing installer with a temporary setup credential only during an authorized rollout. No new polling service is needed.

Helpful share uses each answer's latest rating dated today in UTC. A changed rating replaces the previous vote. Missing votes do not count as negative. The dashboard shows counts, abstention share among final answers, stream outcomes, successful page reads, background job outcomes, full stream p95 and daily charged tokens. These counters are aggregate estimates while the service is awake. Page reads are a proxy for citation use and votes are voluntary. Neither measures factual accuracy. No user, filename, answer, question or source identifier is a metric label.

## Verification

Use the CI suite with a disposable local pgvector database, pinned OCR model, mock generation and synthetic identities. Run the TypeScript and Playwright checks with the mock API. tests/test_recovery.py covers missing destinations, stale, damaged and incomplete pairs, wrong keys and recovery into a fresh directory. Run a separate encrypted PostgreSQL rehearsal before activation.
