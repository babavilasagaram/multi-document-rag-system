
-- PostgreSQL schema for the Multi-Document RAG project
-- Requires the pgvector extension.
-- Also upgrades an existing installation. Stop old writers before running.
BEGIN;
SET LOCAL lock_timeout = '5s';

CREATE EXTENSION IF NOT EXISTS vector;

-- UTC usage ledger. Empty account is reserved for the application total.
CREATE TABLE IF NOT EXISTS generation_usage (
    usage_day date NOT NULL,
    account text NOT NULL,
    charged bigint NOT NULL CHECK (charged >= 0),
    input_tokens bigint NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
    output_tokens bigint NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
    attempts bigint NOT NULL DEFAULT 1,
    reported bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (usage_day, account)
);

-- Per-account fixed windows, shared across API workers and replicas.
CREATE TABLE IF NOT EXISTS api_rate_limits (
    owner_sub TEXT NOT NULL,
    operation TEXT NOT NULL,
    window_start TIMESTAMPTZ NOT NULL,
    hits INTEGER NOT NULL CHECK (hits > 0),
    PRIMARY KEY (owner_sub, operation)
);

-- Sequences used by the existing database design
CREATE SEQUENCE IF NOT EXISTS documents_document_id_seq;
CREATE SEQUENCE IF NOT EXISTS document_chunks_id_seq;

-- Documents table
CREATE TABLE IF NOT EXISTS documents (
    document_id BIGINT NOT NULL
        DEFAULT nextval('documents_document_id_seq'::regclass),
    source TEXT NOT NULL,
    content_hash CHAR(64) NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    CONSTRAINT documents_pkey PRIMARY KEY (document_id)
);

ALTER SEQUENCE documents_document_id_seq
    OWNED BY documents.document_id;

CREATE UNIQUE INDEX IF NOT EXISTS documents_source_key
    ON documents (source);

-- Document chunks table
CREATE TABLE IF NOT EXISTS document_chunks (
    id BIGINT NOT NULL
        DEFAULT nextval('document_chunks_id_seq'::regclass),
    content TEXT NOT NULL,
    metadata JSONB NOT NULL,
    embedding VECTOR(384) NOT NULL,
    document_id BIGINT NOT NULL,
    chunk_index INTEGER NOT NULL,

    CONSTRAINT document_chunks_pkey PRIMARY KEY (id),

    CONSTRAINT fk_document_chunks_document
        FOREIGN KEY (document_id)
        REFERENCES documents(document_id)
        ON DELETE CASCADE
);

ALTER SEQUENCE document_chunks_id_seq
    OWNED BY document_chunks.id;

-- Preserve every existing row and ID as version 1. Never infer a merge
-- from matching basenames or hashes in legacy data.
ALTER TABLE documents ADD COLUMN IF NOT EXISTS current_version INTEGER NOT NULL DEFAULT 1;
ALTER TABLE document_chunks ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1;

CREATE TABLE IF NOT EXISTS document_versions (
    document_id BIGINT NOT NULL REFERENCES documents(document_id),
    version INTEGER NOT NULL CHECK (version > 0),
    original_filename TEXT NOT NULL,
    content_hash CHAR(64) NOT NULL,
    indexed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (document_id, version)
);

INSERT INTO document_versions (document_id, version, original_filename, content_hash, indexed_at)
SELECT document_id, current_version, regexp_replace(replace(source, chr(92), '/'), '^.*/', ''),
       content_hash, updated_at
FROM documents
ON CONFLICT (document_id, version) DO NOTHING;

CREATE UNIQUE INDEX IF NOT EXISTS uq_document_version_chunk_index
    ON document_chunks (document_id, version, chunk_index);
-- Older installations created this key either as a UNIQUE constraint
-- (which owns its index) or as a standalone unique index.
ALTER TABLE document_chunks DROP CONSTRAINT IF EXISTS uq_document_chunk_index;
DROP INDEX IF EXISTS uq_document_chunk_index;
-- NULL is the private offline corpus. HTTP requests always require a Google subject.
ALTER TABLE documents ADD COLUMN IF NOT EXISTS owner_sub TEXT;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS trashed_at TIMESTAMPTZ;
CREATE TABLE IF NOT EXISTS closed_workspaces (
    owner_sub TEXT PRIMARY KEY,
    closed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS documents_owner_hash_idx ON documents (owner_sub, content_hash);
CREATE INDEX IF NOT EXISTS documents_hash_idx ON documents (content_hash);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'document_chunks'::regclass
                   AND conname = 'chunk_version_fk') THEN
        ALTER TABLE document_chunks ADD CONSTRAINT chunk_version_fk
            FOREIGN KEY (document_id, version) REFERENCES document_versions(document_id, version);
    END IF;
END $$;

CREATE OR REPLACE VIEW active_document_chunks AS
SELECT c.id, c.content, c.metadata, c.embedding, c.document_id, c.chunk_index,
       c.version, v.original_filename
FROM document_chunks c
JOIN documents d ON d.document_id = c.document_id AND d.current_version = c.version
JOIN document_versions v ON v.document_id = c.document_id AND v.version = c.version
WHERE d.trashed_at IS NULL
AND NOT EXISTS (SELECT FROM closed_workspaces w WHERE w.owner_sub = d.owner_sub);

CREATE TABLE IF NOT EXISTS answer_feedback (
    answer_id UUID PRIMARY KEY,
    owner_sub TEXT NOT NULL,
    helpful BOOLEAN NOT NULL,
    sources JSONB NOT NULL,
    rated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS feedback_time ON answer_feedback(rated_at);
-- Short-lived, owner-scoped receipts. Never store PDF bytes or absolute paths.
CREATE TABLE IF NOT EXISTS upload_jobs (
    job_id TEXT PRIMARY KEY,
    owner_sub TEXT NOT NULL,
    upload_id TEXT NOT NULL CHECK (upload_id ~ '^[0-9a-f]{32}$'),
    filename TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    document_id BIGINT,
    expected_version INTEGER,
    receipt JSONB NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL DEFAULT now() + interval '1 hour'
);
CREATE INDEX IF NOT EXISTS upload_jobs_expiry ON upload_jobs(expires_at);
CREATE UNIQUE INDEX IF NOT EXISTS upload_jobs_owner_active ON upload_jobs(owner_sub)
    WHERE receipt->>'state' IN ('queued','processing');

COMMIT;
