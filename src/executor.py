"""Read-only SQLite execution with a wall-clock timeout, plus result normalisation."""
from __future__ import annotations

import sqlite3
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_TIMEOUT_S = 30.0
FLOAT_DECIMALS = 6


class QueryTimeout(Exception):
    pass


@dataclass
class ExecResult:
    ok: bool
    rows: list[tuple] = field(default_factory=list)
    error: str | None = None
    timed_out: bool = False
    seconds: float = 0.0


def connect_ro(db_path: str | Path) -> sqlite3.Connection:
    """Open a database strictly read-only (URI mode=ro + query_only pragma)."""
    p = Path(db_path).resolve()
    if not p.exists():
        raise FileNotFoundError(p)
    uri = f"file:{p.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
    conn.execute("PRAGMA query_only = ON")
    conn.text_factory = lambda b: b.decode("utf-8", errors="replace")
    return conn


def execute(db_path: str | Path, sql: str | None, timeout_s: float = DEFAULT_TIMEOUT_S,
            conn: sqlite3.Connection | None = None) -> ExecResult:
    """Run one query. Any error, empty SQL or timeout yields ok=False."""
    if not sql or not sql.strip():
        return ExecResult(ok=False, error="empty sql")
    own = conn is None
    t0 = time.perf_counter()
    try:
        if own:
            conn = connect_ro(db_path)
        deadline = t0 + timeout_s

        def _guard() -> int:
            return 1 if time.perf_counter() > deadline else 0  # non-zero aborts

        conn.set_progress_handler(_guard, 10_000)
        try:
            cur = conn.execute(sql)
            rows = [tuple(r) for r in cur.fetchall()]
        finally:
            conn.set_progress_handler(None, 0)
        return ExecResult(ok=True, rows=rows, seconds=time.perf_counter() - t0)
    except sqlite3.OperationalError as e:
        dt = time.perf_counter() - t0
        if "interrupted" in str(e).lower() and dt >= timeout_s:
            return ExecResult(ok=False, error="timeout", timed_out=True, seconds=dt)
        return ExecResult(ok=False, error=f"{type(e).__name__}: {e}", seconds=dt)
    except Exception as e:  # noqa: BLE001 — any failure counts as wrong
        return ExecResult(ok=False, error=f"{type(e).__name__}: {e}", seconds=time.perf_counter() - t0)
    finally:
        if own and conn is not None:
            conn.close()


# ---------------------------------------------------------------- normalisation

def _norm_value(v: Any, decimals: int = FLOAT_DECIMALS) -> Any:
    if v is None:
        return None
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, float):
        r = round(v, decimals)
        if r == 0:
            r = 0.0  # fold -0.0
        return int(r) if r.is_integer() else r
    if isinstance(v, (bytes, bytearray, memoryview)):
        return "0x" + bytes(v).hex()
    return v  # int, str


def normalize_rows(rows: list[tuple], decimals: int = FLOAT_DECIMALS) -> list[tuple]:
    return [tuple(_norm_value(v, decimals) for v in r) for r in rows]


def same_set(a: list[tuple], b: list[tuple]) -> bool:
    """BIRD-official EX: set equality of (normalised) rows."""
    return set(normalize_rows(a)) == set(normalize_rows(b))


def same_multiset(a: list[tuple], b: list[tuple]) -> bool:
    return Counter(normalize_rows(a)) == Counter(normalize_rows(b))


def same_ordered(a: list[tuple], b: list[tuple]) -> bool:
    return normalize_rows(a) == normalize_rows(b)
