"""Load Mini-Dev questions, schemas, sample rows and column descriptions."""
from __future__ import annotations

import csv
import json
from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


@lru_cache(maxsize=1)
def config() -> dict:
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def path(key: str) -> Path:
    return ROOT / config()["paths"][key]


def load_questions() -> list[dict]:
    with open(path("questions"), encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def db_path(db_id: str) -> Path:
    return path("databases") / db_id / f"{db_id}.sqlite"


def is_finance(db_id: str) -> bool:
    return db_id in config()["dataset"]["finance_dbs"]


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def schema_ddl(db_id: str) -> list[tuple[str, str]]:
    """[(table_name, CREATE TABLE sql)] for user tables."""
    from executor import connect_ro
    with connect_ro(db_path(db_id)) as conn:
        return conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY rowid").fetchall()


def sample_rows(db_id: str, table: str, n: int = 3) -> tuple[list[str], list[tuple]]:
    from executor import connect_ro
    with connect_ro(db_path(db_id)) as conn:
        cur = conn.execute(f"SELECT * FROM {_q(table)} LIMIT {int(n)}")
        return [d[0] for d in cur.description], cur.fetchall()


def column_descriptions(db_id: str) -> dict[str, list[dict]]:
    """{table: [{column, description, value_description}]} from database_description/*.csv."""
    out: dict[str, list[dict]] = {}
    ddir = path("databases") / db_id / "database_description"
    if not ddir.exists():
        return out
    for f in sorted(ddir.glob("*.csv")):
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                with open(f, encoding=enc, newline="") as fh:
                    rows = list(csv.DictReader(fh))
                break
            except UnicodeDecodeError:
                continue
        cols = []
        for r in rows:
            r = {(k or "").strip(): (v or "").strip() for k, v in r.items()}
            cols.append({
                "column": r.get("original_column_name", ""),
                "description": r.get("column_description", "") or r.get("column_name", ""),
                "value_description": r.get("value_description", ""),
            })
        out[f.stem] = cols
    return out
