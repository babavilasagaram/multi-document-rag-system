-- Stop all writers first. Never silently reactivate a closed workspace or document.
BEGIN;
SET LOCAL lock_timeout = '5s';
LOCK TABLE documents, closed_workspaces IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT FROM documents WHERE trashed_at IS NOT NULL)
       OR EXISTS (SELECT FROM closed_workspaces) THEN
        RAISE EXCEPTION 'Rollback blocked by saved privacy state. Roll forward instead.';
    END IF;
END $$;
CREATE OR REPLACE VIEW active_document_chunks AS
SELECT c.id, c.content, c.metadata, c.embedding, c.document_id, c.chunk_index,
       c.version, v.original_filename
FROM document_chunks c
JOIN documents d ON d.document_id = c.document_id AND d.current_version = c.version
JOIN document_versions v ON v.document_id = c.document_id AND v.version = c.version;
-- Keep additive columns and table for a later forward upgrade.
COMMIT;
