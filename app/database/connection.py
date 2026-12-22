import psycopg

from app.config import settings

if not settings.database_url:
    raise ValueError("DATABASE_URL is not configured.")
DATABASE_URL = settings.database_url.get_secret_value()
# Parse locally at startup without logging the DSN.
try:
    psycopg.conninfo.conninfo_to_dict(DATABASE_URL)
except psycopg.Error:
    raise ValueError("Invalid DATABASE_URL") from None


def get_connection():
    conn = psycopg.connect(DATABASE_URL, connect_timeout=settings.db_connect_timeout_seconds)
    try:
        # Transaction-local so a pooled Neon connection cannot carry this into another request.
        conn.execute("SELECT set_config('statement_timeout', %s, true)",
                     (str(settings.db_statement_timeout_ms),))
    except Exception:
        conn.close()
        raise
    return conn
