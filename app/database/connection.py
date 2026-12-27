from contextlib import contextmanager
from time import perf_counter

import psycopg
from psycopg_pool import ConnectionPool, PoolTimeout, TooManyRequests

from app.config import settings
from app.observability import capacity, pressure, wait, db_calls

if not settings.database_url:
    raise ValueError("DATABASE_URL is not configured.")
DATABASE_URL = settings.database_url.get_secret_value()
# Parse locally at startup without logging the DSN.
try:
    psycopg.conninfo.conninfo_to_dict(DATABASE_URL)
except psycopg.Error:
    raise ValueError("Invalid DATABASE_URL") from None


class MeteredCursor(psycopg.Cursor):
    def execute(self, *args, **kwargs):
        db_calls.inc()
        return super().execute(*args, **kwargs)

    def executemany(self, *args, **kwargs):
        db_calls.inc()
        return super().executemany(*args, **kwargs)

    def copy(self, *args, **kwargs):
        db_calls.inc()
        return super().copy(*args, **kwargs)


class PoolBusy(psycopg.OperationalError):
    """Local checkout capacity exhausted."""


_pool = None


def start_pool():
    global _pool
    if settings.db_pool_size and _pool is None:
        _pool = ConnectionPool(
            DATABASE_URL, min_size=0, max_size=settings.db_pool_size, open=True,
            timeout=settings.db_pool_wait_seconds, max_waiting=16, max_idle=60,
            check=ConnectionPool.check_connection,
            kwargs={"connect_timeout": settings.db_connect_timeout_seconds,
                    "cursor_factory": MeteredCursor, "prepare_threshold": None},
        )


def stop_pool():
    global _pool
    pool, _pool = _pool, None
    if pool:
        pool.close()


def _stat(key):
    pool = _pool
    return pool.get_stats().get(key, 0) if pool else 0


for field in ("pool_size", "pool_available", "requests_waiting"):
    capacity.labels(field).set_function(lambda name=field: _stat(name))


@contextmanager
def pooled(pool):
    start = perf_counter()
    try:
        with pool.connection() as conn:
            wait.labels("pool").observe(perf_counter() - start)
            conn.execute("SELECT set_config('statement_timeout', %s, true)",
                         (str(settings.db_statement_timeout_ms),))
            yield conn
    except (PoolTimeout, TooManyRequests):
        pressure.labels("pool_busy").inc()
        raise PoolBusy("Database capacity reached") from None


def get_connection():
    pool = _pool
    if pool is not None:
        return pooled(pool)
    start = perf_counter()
    conn = psycopg.connect(DATABASE_URL, connect_timeout=settings.db_connect_timeout_seconds,
                           cursor_factory=MeteredCursor)
    wait.labels("connect").observe(perf_counter() - start)
    try:
        # Transaction-local so a pooled Neon connection cannot carry this into another request.
        conn.execute("SELECT set_config('statement_timeout', %s, true)",
                     (str(settings.db_statement_timeout_ms),))
    except Exception:
        conn.close()
        raise
    return conn
