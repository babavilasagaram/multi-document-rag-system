"""Offline upgrade for an existing versioned database. Defaults to rollback."""
import argparse
import hashlib
import re

import psycopg
from psycopg import sql


def original_data(conn):
    """Stream all original fields in primary-key order without logging document data."""
    result = {}
    for table, order in (("documents", "document_id"),
                         ("document_versions", "document_id, version"),
                         ("document_chunks", "id")):
        relation = sql.Identifier(table)
        fields = conn.execute(sql.SQL("SELECT * FROM {} LIMIT 0").format(relation)).description
        columns = sql.SQL(", ").join(
            sql.Identifier(field.name) for field in fields
            if not (table == "documents" and field.name == "owner_sub")
        )
        statement = sql.SQL("COPY (SELECT {} FROM {} ORDER BY {}) TO STDOUT (FORMAT BINARY)").format(
            columns, relation, sql.SQL(order)
        )
        digest = hashlib.sha256()
        with conn.cursor().copy(statement) as stream:
            for block in stream:
                digest.update(block)
        result[table] = digest.digest()
    return result


def assign_owner(conn, subject, apply=False):
    if not re.fullmatch(r"[0-9]{1,255}", subject):
        raise ValueError("Use the numeric Google account ID shown in Settings.")
    with conn.transaction(force_rollback=not apply):
        conn.execute("SET LOCAL lock_timeout = '5s'")
        conn.execute("LOCK TABLE documents, document_versions, document_chunks IN ACCESS EXCLUSIVE MODE")
        conn.execute("ALTER TABLE documents ADD COLUMN IF NOT EXISTS owner_sub TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS documents_owner_hash_idx ON documents (owner_sub, content_hash)")
        if conn.execute("SELECT 1 FROM documents WHERE owner_sub <> %s LIMIT 1", (subject,)).fetchone():
            raise ValueError("This database already contains another owner's documents.")
        counts = """SELECT (SELECT count(*) FROM documents), (SELECT count(*) FROM document_versions),
                           (SELECT count(*) FROM document_chunks)"""
        before = conn.execute(counts).fetchone()
        snapshot = original_data(conn)
        changed = conn.execute("UPDATE documents SET owner_sub = %s WHERE owner_sub IS NULL", (subject,)).rowcount
        owned = conn.execute("SELECT count(*) FROM documents WHERE owner_sub = %s", (subject,)).fetchone()[0]
        if owned != before[0] or before != conn.execute(counts).fetchone():
            raise RuntimeError("Ownership validation failed")
        if original_data(conn) != snapshot:
            raise RuntimeError("Original document, version or chunk data changed. Rolling back.")
    return before, changed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--database", choices=["DATABASE_URL", "NEON_DATABASE_URL"], required=True)
    args = parser.parse_args()
    from dotenv import load_dotenv
    import os

    load_dotenv(encoding="utf-8-sig")
    owner = input("Verified Google account ID from Settings: ").strip()
    with psycopg.connect(os.environ[args.database], autocommit=True) as db:
        totals, changed = assign_owner(db, owner, args.apply)
    print("Committed" if args.apply else "Dry run rolled back", totals, "documents assigned", changed)
