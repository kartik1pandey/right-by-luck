"""Per-question judgments: EX, Strict EX, EM, audited accuracy, right-by-luck."""
from __future__ import annotations

import sys
from functools import lru_cache
from pathlib import Path

import pandas as pd
import sqlglot
from sqlglot import exp

sys.path.insert(0, str(Path(__file__).parent))
from data import config, is_finance, load_questions  # noqa: E402
from variants_run import load_candidates, load_store, main_specs, spec_tag, sql_key  # noqa: E402


@lru_cache(maxsize=None)
def _store(db_id: str) -> dict:
    return load_store(db_id)


def clear_cache() -> None:
    _store.cache_clear()


def _norm_sql(sql: str) -> str | None:
    try:
        return sqlglot.parse_one(sql, read="sqlite").sql(dialect="sqlite", normalize=True,
                                                         identify=False).lower()
    except Exception:  # noqa: BLE001
        return None


def exact_match(pred: str, gold: str) -> bool:
    a, b = _norm_sql(pred or ""), _norm_sql(gold)
    return a is not None and a == b


def has_top_order_by(sql: str) -> bool:
    try:
        tree = sqlglot.parse_one(sql, read="sqlite")
    except Exception:  # noqa: BLE001
        return "order by" in sql.lower()
    return isinstance(tree, exp.Query) and tree.args.get("order") is not None


def judge_one(db_id: str, pred_sql: str | None, gold_sql: str, specs: list) -> dict:
    st = _store(db_id)
    g = st["original"][sql_key(gold_sql)]
    p = None
    if pred_sql:
        p = st["original"].get(sql_key(pred_sql))
        if p is None:
            raise KeyError(f"{db_id}: candidate not executed on the original DB; run variants_run.py")
    ex = bool(p and p.ok and g.ok and p.set_h == g.set_h)
    strict = bool(ex and p.multi_h == g.multi_h and (not has_top_order_by(gold_sql) or p.ord_h == g.ord_h))
    valid, failed = [], []
    for types, seed in specs:
        tag = spec_tag(types, seed)
        res = st["variants"].get(tag, {}).get("results", {})
        gv = res.get(sql_key(gold_sql))
        if gv is None:
            raise KeyError(f"{db_id}: variant {tag} not evaluated for gold; run variants_run.py")
        if not (gv.ok and gv.n > 0):
            continue
        valid.append(tag)
        if ex:
            pv = res.get(sql_key(pred_sql))
            if pv is None:
                raise KeyError(f"{db_id}: variant {tag} not evaluated for a candidate; run variants_run.py")
            if not (pv.ok and pv.set_h == gv.set_h):
                failed.append(tag)
    audited = ex and not failed
    return {"ex": ex, "strict_ex": strict, "em": exact_match(pred_sql, gold_sql) if pred_sql else False,
            "n_valid": len(valid), "audited": audited, "luck": ex and not audited,
            "first_divergent": failed[0] if failed else None, "failed_variants": len(failed)}


def judge_source(source: str, specs: list | None = None, dbs: list[str] | None = None) -> pd.DataFrame:
    """One row per (question, candidate) of `source`; missing predictions count as wrong."""
    specs = specs or main_specs()
    qmeta = {q["question_id"]: q for q in load_questions()}
    cands = load_candidates()
    gold = {c["question_id"]: c["sql"] for c in cands if c["source"] == "gold"}
    preds = {}
    for c in cands:
        if c["source"] == source:
            preds.setdefault(c["question_id"], []).append(c)
    rows = []
    min_valid = config()["audit"]["min_valid_variants"]
    for qid, gsql in sorted(gold.items()):
        q = qmeta[qid]
        if dbs is not None and q["db_id"] not in dbs:
            continue
        for c in preds.get(qid, [{"sql": None}]):
            j = judge_one(q["db_id"], c["sql"], gsql, specs)
            rows.append({"source": source, "question_id": qid, "db_id": q["db_id"],
                         "difficulty": q["difficulty"], "finance": is_finance(q["db_id"]),
                         "low_variant": j["n_valid"] < min_valid,
                         **{k: v for k, v in c.items() if k not in ("source", "question_id", "db_id", "sql")},
                         "sql": c["sql"], **j})
    return pd.DataFrame(rows)
