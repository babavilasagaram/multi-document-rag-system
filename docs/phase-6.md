# Phase 6 research workspace

Use AI Research to choose the whole library or check one or more documents. Confirming a different selection starts a new chat. A selection filters candidates before ranking, including the lexical branch when enabled. Duplicate filenames are distinguished by document ID. New chat retains the selection and forgets the previous conversation handle in the UI.

## Conversation and privacy

The browser supplies an opaque previous answer ID. A single API worker keeps a bounded cache of 256 entries with 30-minute access windows. Restarting the worker or evicting a handle can end a conversation sooner. Expired entries are inaccessible and removed on subsequent inserts. Leaving AI Research resets the browser's chat. Previous text is not saved to PostgreSQL.

Each continuation checks the authenticated owner, selected document set, and current, visible versions behind the last two cited answers. These turns contribute up to 500 question characters and 600 answer characters each to the next Groq prompt. Prior text is untrusted context for resolving references. The current question drives retrieval, with recent question terms added for short or referential follow-ups. Start a fresh chat for unrelated questions. This heuristic can misinterpret an ambiguous reference.

## Sources and feedback

Select an inline reference or an ID-specific source button to load indexed passages for that exact version and page. Overlap, OCR and table extraction can change how a page reads. A user can choose an original PDF up to 20 MiB for a local preview. Browser Web Crypto checks its content fingerprint against the version before opening a temporary blob URL at the cited page. Use HTTPS or localhost. A different file, legacy digest or changed indexing signature may not verify. The text preview remains usable. Embedded PDF rendering and page jumps depend on browser support. No additional PDF bytes are sent to the server.

A thumbs-up or thumbs-down saves the answer UUID, verified owner, boolean rating, timestamp and cited document IDs, versions and page numbers. A new vote replaces the same answer's rating during the session. This is explicit feedback, with no automatic model training. Closing a workspace does not purge saved votes.

## Rollout

Apply database/schema.sql after the usual verified backups and local rehearsal. It adds answer_feedback. Release the backend before the frontend. Keep a single API worker as with background uploads. An older frontend can continue calling POST /query. Reverting the frontend first leaves existing records intact. No change to the default answer mode is required.

- POST /query/stream accepts question, optional document_ids and optional previous. An omitted or null selection searches all visible documents. Empty selections are rejected. Requests use the normal per-user query limit. Clients must parse newline-delimited JSON and wait for a final frame before storing a response. A stream may end with an error even after HTTP 200.
- Phase 4 uses Groq streaming. Drafts are cumulative prefixes ending at a validated citation reference. A single-citation answer may arrive all at once. A valid source ID alone does not prove a claim. Phase 5 and 5.1 expose progress and withhold answer text until complete verification. Missing usage or interrupted generation retains the conservative token reservation.
- GET /documents/{id}/versions/{version}/pages/{page} reads one visible, owned page.
- PUT /query/{answer_id}/feedback accepts a strict boolean helpful. The server supplies source IDs from its own answer record.

## Checks

Run the existing API suite including tests/test_versions.py on a disposable local pgvector instance, then run pnpm exec tsc --noEmit and pnpm exec playwright test. Use mock generation to avoid spending production quota. Before production activation, test streamed provider usage reporting, proxy buffering and real PDF viewing on the target devices. The separate Phase 4/5/5.1 evaluation remains a single-turn comparison.
