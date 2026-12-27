"""Transactional admission for generation. No connection is held during inference."""
import logging

from app.config import settings
from app.database.connection import get_connection
from app.observability import budget_denials, event


class BudgetExceeded(Exception):
    def __init__(self, retry):
        super().__init__("Daily generation budget reached.")
        self.retry = retry


def reserve(owner, amount):
    if not owner or amount <= 0:
        raise ValueError("Invalid budget reservation")
    with get_connection() as db:
        day, retry = db.execute(
            """SELECT t::date, ceil(extract(epoch FROM (t::date + 1 - t)))::int
               FROM (SELECT now() AT TIME ZONE 'UTC' AS t) AS clock"""
        ).fetchone()
        # Always lock the shared row first. An exception rolls back both rows.
        for account, limit in (("", settings.llm_daily_tokens), (owner, settings.llm_user_daily_tokens)):
            row = db.execute(
                """INSERT INTO generation_usage AS u (usage_day, account, charged)
                   SELECT %s, %s, %s::bigint WHERE %s::bigint <= %s
                   ON CONFLICT (usage_day, account) DO UPDATE
                   SET charged = u.charged + excluded.charged, attempts = u.attempts + 1
                   WHERE u.charged + excluded.charged <= %s
                   RETURNING charged""",
                (day, account, amount, amount, limit, limit),
            ).fetchone()
            if not row:
                scope = "user" if account else "global"
                budget_denials.labels(scope).inc()
                event("budget_denied", logging.WARNING, scope=scope)
                raise BudgetExceeded(max(1, retry))
    return day


def settle(owner, day, reserved, usage):
    """Keep the full reservation on missing accounting or ambiguous failures."""
    if not isinstance(usage, dict):
        return False
    incoming, outgoing, total = (usage.get(k) for k in ("input_tokens", "output_tokens", "total_tokens"))
    if (not all(type(x) is int and x >= 0 for x in (incoming, outgoing, total))
            or total < incoming + outgoing or total == 0):
        return False
    if total > reserved:
        event("reservation_exceeded", logging.ERROR, tokens=total, reserved=reserved)
    with get_connection() as db:
        for account in ("", owner):
            row = db.execute(
                """UPDATE generation_usage SET charged = charged + %s,
                   input_tokens = input_tokens + %s, output_tokens = output_tokens + %s,
                   reported = reported + 1 WHERE usage_day = %s AND account = %s
                   RETURNING charged""",
                (total - reserved, incoming, outgoing, day, account),
            ).fetchone()
            if not row:
                raise RuntimeError("Missing usage reservation")
            if not account and row[0] >= settings.llm_daily_tokens * .8:
                event("budget_warning", logging.WARNING, charged=row[0], limit=settings.llm_daily_tokens)
    return True


def daily_totals():
    with get_connection() as db:
        row = db.execute(
            """SELECT charged, input_tokens, output_tokens, attempts, reported
               FROM generation_usage WHERE usage_day = (now() AT TIME ZONE 'UTC')::date
               AND account = ''"""
        ).fetchone()
        votes = db.execute("""
            SELECT count(*) FILTER (WHERE helpful), count(*) FILTER (WHERE NOT helpful)
            FROM answer_feedback WHERE rated_at >=
              (date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC')
        """).fetchone()
    return dict(zip(("charged_tokens", "input_tokens", "output_tokens", "attempts", "reported",
                     "helpful", "unhelpful"), (row or (0, 0, 0, 0, 0)) + votes))
