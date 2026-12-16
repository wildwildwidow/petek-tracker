"""Persistent request-budget guard for DeadChaps tiers.

This module deliberately knows nothing about DeadChaps endpoints or auth headers.
The API adapter must call reserve() immediately before every real HTTP request.
"""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class BudgetSnapshot:
    daily_used: int
    minute_used: int
    daily_soft_limit: int
    daily_hard_limit: int
    minute_soft_limit: int
    minute_hard_limit: int


class BudgetExceeded(RuntimeError):
    def __init__(self, reason: str, retry_after: int | None = None):
        super().__init__(reason)
        self.retry_after = retry_after


class DeadChapsBudget:
    """SQLite-backed atomic quota guard; all attempted HTTP requests count."""

    def __init__(
        self,
        database_path: str,
        *,
        daily_soft_limit: int = 1500,
        daily_hard_limit: int = 2000,
        minute_soft_limit: int = 20,
        minute_hard_limit: int = 30,
        clock=time.time,
    ):
        if not (0 < daily_soft_limit <= daily_hard_limit):
            raise ValueError("Invalid daily limits")
        if not (0 < minute_soft_limit <= minute_hard_limit):
            raise ValueError("Invalid minute limits")
        self.database_path = str(database_path)
        self.daily_soft_limit = daily_soft_limit
        self.daily_hard_limit = daily_hard_limit
        self.minute_soft_limit = minute_soft_limit
        self.minute_hard_limit = minute_hard_limit
        self.clock = clock
        self._initialize()

    def _connect(self):
        path = Path(self.database_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.database_path, timeout=30)
        conn.execute("PRAGMA busy_timeout=30000")
        return conn

    def _initialize(self):
        with self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS deadchaps_request_usage (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    requested_at INTEGER NOT NULL,
                    purpose TEXT NOT NULL DEFAULT 'general',
                    units INTEGER NOT NULL DEFAULT 1
                )
            """)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(deadchaps_request_usage)").fetchall()}
            if "units" not in columns:
                conn.execute("ALTER TABLE deadchaps_request_usage ADD COLUMN units INTEGER NOT NULL DEFAULT 1")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_deadchaps_usage_time ON deadchaps_request_usage(requested_at)")
            conn.execute("DELETE FROM deadchaps_request_usage WHERE requested_at < ?", (int(self.clock()) - 172800,))

    def configure_from_me(self, *, per_minute: int, per_day: int | None):
        """Adopt server-reported limits while keeping a 20% safety reserve."""
        if per_minute <= 0 or (per_day is not None and per_day <= 0):
            return
        self.minute_hard_limit = min(30, int(per_minute))
        self.minute_soft_limit = max(1, int(self.minute_hard_limit * 0.8))
        if per_day is not None:
            self.daily_hard_limit = min(2000, int(per_day))
            self.daily_soft_limit = max(1, int(self.daily_hard_limit * 0.8))
        else:
            # Unlimited daily tier: retain conservative local protection rather than
            # inventing an unlimited local request budget.
            self.daily_hard_limit = min(self.daily_hard_limit, 2000)
            self.daily_soft_limit = min(self.daily_soft_limit, 1600)

    def snapshot(self) -> BudgetSnapshot:
        now = int(self.clock())
        daily_window_start = now - 86400
        with self._connect() as conn:
            daily = conn.execute(
                "SELECT COALESCE(SUM(units),0) FROM deadchaps_request_usage WHERE requested_at > ?", (daily_window_start,)
            ).fetchone()[0]
            minute = conn.execute(
                "SELECT COUNT(*) FROM deadchaps_request_usage WHERE requested_at > ?", (now - 60,)
            ).fetchone()[0]
        return BudgetSnapshot(int(daily), int(minute), self.daily_soft_limit,
                              self.daily_hard_limit, self.minute_soft_limit, self.minute_hard_limit)

    def reserve(self, purpose: str = "general", *, critical: bool = False,
                daily_units: int = 1) -> BudgetSnapshot:
        """Reserve one minute request and its documented per-id daily cost."""
        if not isinstance(daily_units, int) or daily_units < 1:
            raise ValueError("daily_units must be a positive integer")
        now = int(self.clock())
        daily_window_start = now - 86400
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            daily = int(conn.execute(
                "SELECT COALESCE(SUM(units),0) FROM deadchaps_request_usage WHERE requested_at > ?", (daily_window_start,)
            ).fetchone()[0])
            minute = int(conn.execute(
                "SELECT COUNT(*) FROM deadchaps_request_usage WHERE requested_at > ?", (now - 60,)
            ).fetchone()[0])
            daily_cap = self.daily_hard_limit if critical else self.daily_soft_limit
            minute_cap = self.minute_hard_limit if critical else self.minute_soft_limit
            if daily + daily_units > daily_cap:
                raise BudgetExceeded(
                    "Daily DeadChaps request budget is exhausted" if critical else
                    "Daily planned budget reached; preserving reserve for critical recovery",
                    retry_after=max(1, int(conn.execute(
                        "SELECT MIN(requested_at) FROM deadchaps_request_usage WHERE requested_at > ?",
                        (daily_window_start,),
                    ).fetchone()[0] or now) + 86400 - now),
                )
            if minute >= minute_cap:
                oldest = conn.execute(
                    "SELECT MIN(requested_at) FROM deadchaps_request_usage WHERE requested_at > ?",
                    (now - 60,),
                ).fetchone()[0]
                raise BudgetExceeded("DeadChaps per-minute request budget reached", retry_after=max(1, int(oldest or now) + 60 - now))
            conn.execute(
                "INSERT INTO deadchaps_request_usage(requested_at,purpose,units) VALUES(?,?,?)",
                (now, str(purpose)[:80], daily_units),
            )
            conn.execute("DELETE FROM deadchaps_request_usage WHERE requested_at < ?", (now - 172800,))
            conn.commit()
            daily += daily_units
            minute += 1
        return BudgetSnapshot(daily, minute, self.daily_soft_limit,
                              self.daily_hard_limit, self.minute_soft_limit, self.minute_hard_limit)
