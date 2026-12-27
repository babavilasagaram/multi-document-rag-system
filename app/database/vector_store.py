import json
import re
from pathlib import Path

from app.database.connection import get_connection
from app.config import settings


class QuotaExceeded(Exception):
    def __init__(self, message, retry=None):
        super().__init__(message)
        self.retry = retry


def check_quota(cursor, owner, new_document):
    # The tentative new identity is already visible to this transaction.
    # Serialize the count and insert so two uploads cannot take the last slot.
    cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 1))", (owner,))
    if new_document:
        cursor.execute("SELECT count(*) FROM documents WHERE owner_sub = %s", (owner,))
        if cursor.fetchone()[0] > settings.max_documents_per_user:
            raise QuotaExceeded("Document limit reached for this account.")
    cursor.execute(
        """SELECT count(*), greatest(1, ceil(extract(epoch FROM
           (min(v.indexed_at) + interval '24 hours' - statement_timestamp()))))::int
           FROM document_versions v JOIN documents d USING (document_id)
           WHERE d.owner_sub = %s AND v.indexed_at > statement_timestamp() - interval '24 hours'""",
        (owner,),
    )
    recent, retry = cursor.fetchone()
    if recent >= settings.max_uploads_per_day:
        raise QuotaExceeded("Upload limit reached for the last 24 hours.", retry)


class DocumentNotFound(Exception):
    pass


class DocumentConflict(Exception):
    pass


def find_duplicate(cursor, content_hash, owner_sub):
    cursor.execute(
        """
        SELECT d.document_id, d.current_version, v.original_filename, count(c.id)
        FROM documents d
        JOIN document_versions v ON (v.document_id, v.version) = (d.document_id, d.current_version)
        JOIN document_chunks c ON (c.document_id, c.version) = (d.document_id, d.current_version)
        WHERE d.content_hash = %s AND d.owner_sub IS NOT DISTINCT FROM %s AND d.trashed_at IS NULL
        GROUP BY d.document_id, d.current_version, v.original_filename
        ORDER BY d.document_id LIMIT 1
        """,
        (content_hash, owner_sub),
    )
    row = cursor.fetchone()
    if row:
        return dict(document_id=row[0], version=row[1], filename=row[2],
                    chunks=row[3], status="SKIPPED")


def store_embeddings(embedded_chunks, source, content_hash, *, filename=None,
                     document_id=None, expected_version=None, owner_sub=None):
    """Append a complete revision and switch the active version in one transaction."""
    if not embedded_chunks or not source or len(content_hash) != 64:
        raise ValueError("Invalid document, hash or empty chunks")
    upload = filename is not None
    filename = filename or Path(source).name
    with get_connection() as conn, conn.cursor() as cursor:
        # Serialize equal-content uploads, including the first insert when
        # there is no document row to lock. Recheck after embedding.
        cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{owner_sub}:{content_hash}",))
        if owner_sub is not None:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 1))", (owner_sub,))
            cursor.execute("SELECT 1 FROM closed_workspaces WHERE owner_sub = %s", (owner_sub,))
            if cursor.fetchone():
                raise DocumentConflict("Workspace closed during upload.")
            cursor.execute("SELECT 1 FROM documents WHERE owner_sub = %s AND content_hash = %s "
                           "AND trashed_at IS NOT NULL", (owner_sub, content_hash))
            if cursor.fetchone():
                raise DocumentConflict("This PDF is in Trash. Restore it first.")
        if upload and document_id is None:
            duplicate = find_duplicate(cursor, content_hash, owner_sub)
            if duplicate:
                return duplicate

        inserted = None
        if document_id is None:
            cursor.execute(
                """INSERT INTO documents (source, content_hash, owner_sub) VALUES (%s, %s, %s)
                   ON CONFLICT (source) DO NOTHING RETURNING document_id""",
                (source, content_hash, owner_sub),
            )
            inserted = cursor.fetchone()
            if inserted:
                document_id, version = inserted[0], 1
            else:
                if upload:
                    raise DocumentConflict("Upload identifier collision. Retry the upload.")
                cursor.execute("SELECT document_id FROM documents WHERE source = %s "
                               "AND owner_sub IS NOT DISTINCT FROM %s", (source, owner_sub))
                row = cursor.fetchone()
                if not row:
                    raise DocumentConflict("Source is unavailable in this workspace.")
                document_id = row[0]
        elif expected_version is None:
            raise ValueError("Replacement requires expected_version")

        if not inserted:
            # Lock the identity first. A join can miss the revision created by
            # another writer while this statement waits for its lock.
            cursor.execute(
                """SELECT source, current_version, content_hash FROM documents
                   WHERE document_id = %s AND owner_sub IS NOT DISTINCT FROM %s AND trashed_at IS NULL FOR UPDATE""",
                (document_id, owner_sub),
            )
            row = cursor.fetchone()
            if not row:
                raise DocumentNotFound()
            source, current, old_hash = row
            if expected_version is not None and expected_version != current:
                raise DocumentConflict("This document changed. Refresh before uploading again.")
            if old_hash == content_hash:
                cursor.execute(
                    """SELECT original_filename, count(*) FROM active_document_chunks
                       WHERE document_id = %s AND version = %s GROUP BY original_filename""",
                    (document_id, current),
                )
                existing = cursor.fetchone()
                if existing:
                    old_name, count = existing
                    # An explicit, hash-matched upload can supply a missing
                    # legacy name. Keep the original source and all chunks.
                    if (upload and current == 1 and source == f"data/uploads/{old_name}"
                            and re.fullmatch(r"[0-9a-f]{32}\.pdf", old_name)
                            and filename != old_name):
                        cursor.execute(
                            """UPDATE document_versions SET original_filename = %s
                               WHERE document_id = %s AND version = 1""",
                            (filename, document_id),
                        )
                        return dict(document_id=document_id, version=1, source=source,
                                    filename=filename, chunks=count, status="SKIPPED",
                                    restored_name=True)
                    return dict(document_id=document_id, version=current, source=source,
                                filename=old_name, chunks=count, status="SKIPPED")
            if upload and find_duplicate(cursor, content_hash, owner_sub):
                raise DocumentConflict("This PDF is already indexed under another document.")
            version = current + 1

        if owner_sub is not None:
            check_quota(cursor, owner_sub, bool(inserted))
        cursor.execute(
            """INSERT INTO document_versions (document_id, version, original_filename, content_hash)
               VALUES (%s, %s, %s, %s)""",
            (document_id, version, filename, content_hash),
        )
        rows = ((document_id, version, index, chunk["text"],
                 json.dumps({**chunk["metadata"], "source": filename}),
                 "[" + ",".join(map(str, chunk["embedding"])) + "]")
                for index, chunk in enumerate(embedded_chunks))
        if settings.bulk_copy and len(embedded_chunks) >= 32:
            with cursor.copy("""COPY document_chunks
                    (document_id, version, chunk_index, content, metadata, embedding)
                    FROM STDIN""") as stream:
                for row in rows:
                    stream.write_row(row)
        else:
            cursor.executemany(
                """INSERT INTO document_chunks
                   (document_id, version, chunk_index, content, metadata, embedding)
                   VALUES (%s, %s, %s, %s, %s::jsonb, %s::vector)""", rows,
            )
        cursor.execute(
            """UPDATE documents SET current_version = %s, content_hash = %s, updated_at = NOW()
               WHERE document_id = %s""",
            (version, content_hash, document_id),
        )
    return dict(document_id=document_id, version=version, filename=filename, source=source,
                chunks=len(embedded_chunks), status="STORED")
