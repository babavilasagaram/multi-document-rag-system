from fastapi import HTTPException

from app.config import settings
from app.database.connection import get_connection


def consume(owner: str, operation: str, *, allow_closed=False):
    maximum = {"read": settings.reads_per_minute, "upload": settings.uploads_per_minute,
               "query": settings.queries_per_minute}[operation]
    with get_connection() as conn:
        if not allow_closed and conn.execute(
            "SELECT 1 FROM closed_workspaces WHERE owner_sub = %s", (owner,)
        ).fetchone():
            raise HTTPException(423, "Workspace closed. Restore your workspace to continue.")
        # The unique key serializes concurrent requests even across processes.
        # Never move a window backwards if a request waited across a boundary.
        accepted = conn.execute(
            """INSERT INTO api_rate_limits AS r (owner_sub, operation, window_start, hits)
               VALUES (%s, %s, date_trunc('minute', statement_timestamp()), 1)
               ON CONFLICT (owner_sub, operation) DO UPDATE SET
                 hits = CASE WHEN r.window_start < excluded.window_start THEN 1 ELSE r.hits + 1 END,
                 window_start = greatest(r.window_start, excluded.window_start)
               WHERE r.window_start < excluded.window_start OR r.hits < %s
               RETURNING hits""",
            (owner, operation, maximum),
        ).fetchone()
        if not accepted:
            retry = conn.execute(
                """SELECT greatest(1, ceil(extract(epoch FROM
                   (window_start + interval '1 minute' - clock_timestamp()))))::int
                   FROM api_rate_limits WHERE owner_sub = %s AND operation = %s""",
                (owner, operation),
            ).fetchone()[0]
            raise HTTPException(429, f"{operation.capitalize()} limit reached. Retry in {retry}s.",
                                headers={"Retry-After": str(retry)})
