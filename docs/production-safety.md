# Production safety runbook

## Release checks

The GitHub workflow runs on pull requests, pushes to main and feature/direct-onnx, and manual runs. It uses disposable PostgreSQL with pgvector, simulated Google identity and Groq, and real pinned ONNX weights. The browser test mocks Google and the API. The workflow stages the API on loopback, checks readiness and authentication and builds the ONNX Docker target. It has read-only repository access and no production credentials. Production promotion remains manual. Never point VERSION_TEST_DSN at an application database.

Run `pnpm install --frozen-lockfile --ignore-scripts`, `pnpm exec tsc --noEmit`, `pnpm build`, `pnpm exec playwright install chromium` and `pnpm exec playwright test` locally. For an installed Chrome, set PLAYWRIGHT_CHANNEL to chrome. Use the explicit backend test list in the workflow. Some historical experiment scripts require external services or private datasets.

## Daily backups

On Windows install PostgreSQL 18 with pgvector, Python 3.11 and an isolated venv_audit environment containing psycopg[binary] and python-dotenv. Set DATABASE_URL to local PostgreSQL and NEON_DATABASE_URL to the TLS Neon URL in the ignored root .env. RAG_PG_BIN can override the client tools directory. Keep backups, credentials and the scheduled script accessible only to trusted users. Archives contain private database content in unencrypted PostgreSQL custom format. Use encrypted storage and maintain a separate off-device copy.

1. Run `venv_audit\Scripts\python -m scripts.backup` from the repository root.
2. Inspect the newest UTC folder in backups/daily. Each source gets its own repeatable-read snapshot, archive, SHA-256 manifest and a fresh local restore. The verifier compares all public tables in binary form, sequences, index validity and validated constraints. Rapid sequence changes during a dump can cause a conservative failure. Retry when writes are quiet. No failing snapshot replaces a good one.
3. Run `.\scripts\register-backup.ps1` once. The Windows task RAG-Verified-Database-Backups runs daily at 09:00 local time under the signed-in user's limited token with missed-start catch-up. It runs the installed backups/backup.py copy even after a branch change. Review and refresh that copy manually after changing the job. Keep the virtual environment and working directory available.
4. Check `Get-ScheduledTaskInfo -TaskName RAG-Verified-Database-Backups` and the latest status.log daily. Expect result 0 and both verified manifests. No pruning is automatic. Monitor disk space and missed runs. The job refuses new dumps below 5 GiB free. If needed, disable the task with `Disable-ScheduledTask -TaskName RAG-Verified-Database-Backups`.

Database backups do not include external files, service secrets, cluster roles or the original uploaded PDFs. To recover, verify the digest against the saved manifest, restore into a **new empty** database with compatible pgvector using pg_restore --exit-on-error --single-transaction --no-owner --no-privileges, and verify fingerprints, permissions, ownership, visibility and sequences. Reconcile newer writes before switching connections. Retain the old database until recovery is validated.

## Workspace migration and rollback

1. Record the deployed revisions. Stop writes, confirm both verified backups are current and rehearse on copies first. Use the direct database endpoint, without putting credentials in command history. Use psql with a private service definition or environment variables and `-X -v ON_ERROR_STOP=1`.
2. Apply `-f database/schema.sql` to local first. Compare document, version, chunk and ledger values before and after. Verify an existing owner can retrieve their documents, a second identity cannot, and readiness passes with the new backend. Repeat on Neon only after approval. Deploy the API before the UI. Existing users default to open workspaces with visible documents.
3. Both SQL files run transactionally. Roll back a failed open transaction or disconnect. Before reverting the backend, stop writers and run `-f database/rollback_workspace.sql`. It restores the previous search view and leaves additive schema in place. It refuses rollback if any workspace is closed or document is trashed. In that case keep the new privacy checks and roll forward with a fix. Never switch to an older backend that ignores hidden records.
4. Trash hides all versions from retrieval, listings and version access. Restore returns the same version and IDs. Trash counts toward storage limits. Closing a workspace blocks new queries, uploads and library reads. Signing in with the same Google identity allows reopening. Existing in-flight requests may finish. Neither operation erases data, resets quotas or changes the Google account. No purge runs.

## Upload controls

Default HTTP upload size is 20 MiB plus 64 KiB multipart allowance. Each API process accepts four concurrent upload requests and serializes ingestion. Web PDF extraction runs in a child process with a 45-second timeout, a 256 MiB Linux address-space limit, 500 pages and one million extracted characters. Embedding is capped at 1,500 chunks per PDF. The timeout covers parsing only. The parser runs under the service identity and is not a security sandbox. Keep the service unprivileged and restrict inbound request sizes at the reverse proxy too.
