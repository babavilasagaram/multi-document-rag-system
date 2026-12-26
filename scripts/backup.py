"""Create immutable-by-convention daily snapshots and prove each can be restored."""
import hashlib
import json
import os
import secrets
import shutil
import socket
import subprocess
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from dotenv import dotenv_values
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "backups" / "daily"
BIN = Path(os.environ.get("RAG_PG_BIN", r"C:\Program Files\PostgreSQL\18\bin"))


def run(name, *args, connection=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    if connection:
        for key, value in connection.items():
            env["PG" + ("DATABASE" if key == "dbname" else key.upper())] = value
    env.update(PGCONNECT_TIMEOUT="30", PGCLIENTENCODING="UTF8")
    subprocess.run([BIN / (name + (".exe" if os.name == "nt" else "")), *args],
                   check=True, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def fingerprint(db):
    rows = {}
    for name, in db.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY 1"):
        digest = hashlib.sha256()
        # Independent of locale, heap order and schema column types.
        stmt = sql.SQL("COPY (SELECT * FROM public.{} t ORDER BY row_to_json(t)::text "
                       "COLLATE \"C\") TO STDOUT (FORMAT BINARY)").format(sql.Identifier(name))
        with db.cursor().copy(stmt) as stream:
            for buf in stream:
                digest.update(buf)
        count = db.execute(sql.SQL("SELECT count(*) FROM public.{}").format(sql.Identifier(name))).fetchone()[0]
        rows[name] = [count, digest.hexdigest()]
    if not {"documents", "document_versions", "document_chunks", "generation_usage"} <= rows.keys():
        raise ValueError("Wrong source schema")
    for name, in db.execute("SELECT sequencename FROM pg_sequences WHERE schemaname='public'"):
        rows[name] = list(db.execute(sql.SQL("SELECT last_value,is_called FROM public.{}").format(
            sql.Identifier(name))).fetchone())
    return rows


@contextmanager
def restore(archive):
    """Never accept a restore DSN. Only target a new password-protected loopback cluster."""
    with tempfile.TemporaryDirectory(dir=archive.parent, prefix="verify-") as tmp:
        data = Path(tmp) / "pg"
        pw = secrets.token_hex(32)
        secret = Path(tmp) / "secret"
        secret.write_text(pw + "\n")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = str(sock.getsockname()[1])
        run("initdb", "-D", data, "--locale=C", "-E", "UTF8", "-U", "restoreuser",
            "-A", "scram-sha-256", "--pwfile", secret)
        run("pg_ctl", "-D", data, "-w", "-l", str(Path(tmp) / "server.log"),
            "-o", f"-p {port} -h 127.0.0.1", "start")
        try:
            params = dict(host="127.0.0.1", port=port, user="restoreuser", password=pw, dbname="postgres")
            with psycopg.connect(**params, autocommit=True) as db:
                db.execute("CREATE DATABASE rag_versions_test")
            params["dbname"] = "rag_versions_test"
            run("pg_restore", "--exit-on-error", "--single-transaction", "--no-owner",
                "--no-privileges", "-w", "-d", params["dbname"], archive, connection=params)
            yield params
        finally:
            run("pg_ctl", "-D", data, "-w", "-m", "fast", "stop")


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def snapshot(folder, name, dsn):
    params = conninfo_to_dict(dsn)
    host = params["host"]
    if name == "local":
        if host not in ("localhost", "127.0.0.1"):
            raise ValueError("Expected loopback")
    else:
        if not host.endswith(".neon.tech") or params.get("sslmode") not in ("require", "verify-full"):
            raise ValueError("Expected Neon with TLS")
        params["host"] = host.replace("-pooler.", ".")
    archive = folder / (name + ".dump")
    with psycopg.connect(**params, connect_timeout=30) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        snap = db.execute("SELECT pg_export_snapshot()").fetchone()[0]
        expected = fingerprint(db)
        run("pg_dump", "-w", "-Fc", "--lock-wait-timeout=10s", "--snapshot=" + snap,
            "-f", archive, connection=params)
    sha = checksum(archive)
    with restore(archive) as params, psycopg.connect(**params) as db:
        if fingerprint(db) != expected or checksum(archive) != sha:
            raise RuntimeError("Restore mismatch")
        if db.execute("SELECT EXISTS(SELECT FROM pg_index WHERE NOT indisvalid) OR "
                      "EXISTS(SELECT FROM pg_constraint WHERE NOT convalidated)").fetchone()[0]:
            raise RuntimeError("Invalid index or constraint")
    (folder / (name + ".verified.json")).write_text(json.dumps(
        {"sha256": sha, "rows": expected, "bytes": archive.stat().st_size}, indent=2))
    print(name, "restored and verified", expected["documents"][0], "documents", flush=True)


def main():
    cfg = dotenv_values(ROOT / ".env", encoding="utf-8-sig")
    folder = DEST / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    folder.mkdir(parents=True, exist_ok=False)
    failures = []
    for name, key in (("local", "DATABASE_URL"), ("neon", "NEON_DATABASE_URL")):
        try:
            if shutil.disk_usage(folder).free < 5 * 1024**3:
                raise OSError("Low disk space")
            snapshot(folder, name, cfg[key])
        except Exception as error:
            failures.append(f"{name} failed: {type(error).__name__}")
    report = "\n".join(failures) if failures else "Both restores verified"
    (folder / "status.log").write_text(report)
    if failures:
        raise SystemExit(report)


if __name__ == "__main__":
    main()
