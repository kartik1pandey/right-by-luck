"""E6 part 3: mutate gold queries with sqlglot; keep mutants that are EX-correct on the
original DB ("known lucky" queries) as audit candidates.

Writes:
  cache/mutants_all.jsonl         every generated mutant + its status on the original DB
  cache/queries/mutants.jsonl     EX-correct mutants (source "mutant"), fed to variants_run
"""
from __future__ import annotations

import datetime as dt
import json
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import sqlglot
from sqlglot import exp

sys.path.insert(0, str(Path(__file__).parent))
from data import ROOT, config, db_path, load_questions, path  # noqa: E402
from executor import connect_ro, execute, same_set  # noqa: E402

MAX_SITES = 3  # mutants per (question, operator); sites chosen with a fixed seed
OPERATORS = ["drop_predicate", "flip_comparison", "change_aggregation", "remove_distinct",
             "inner_to_left_join", "change_literal"]


def _parse(sql):
    try:
        return sqlglot.parse_one(sql, read="sqlite")
    except Exception:  # noqa: BLE001
        return None


def _sites(tree, op):
    """Nodes where `op` can apply (indexes into a deterministic DFS order)."""
    nodes = list(tree.walk())
    out = []
    for i, n in enumerate(nodes):
        if op == "drop_predicate" and isinstance(n, exp.Where):
            conj = list(n.this.flatten()) if isinstance(n.this, exp.And) else [n.this]
            out += [(i, j) for j in range(len(conj))]
        elif op == "flip_comparison" and isinstance(n, (exp.GT, exp.GTE, exp.LT, exp.LTE)):
            out.append((i, None))
        elif op == "change_aggregation" and isinstance(n, (exp.Count, exp.Sum, exp.Avg)):
            if not (isinstance(n, exp.Count) and isinstance(n.this, exp.Star)):
                out.append((i, None))
        elif op == "remove_distinct" and isinstance(n, exp.Distinct):
            out.append((i, None))
        elif op == "remove_distinct" and isinstance(n, exp.Select) and n.args.get("distinct"):
            out.append((i, "select"))
        elif op == "inner_to_left_join" and isinstance(n, exp.Join):
            side, kind = (n.args.get("side") or "").upper(), (n.args.get("kind") or "").upper()
            if not side and kind in ("", "INNER") and n.args.get("on") is not None:
                out.append((i, None))
        elif op == "change_literal" and isinstance(n, exp.Literal):
            parent = n.parent
            if isinstance(parent, (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Between, exp.In)):
                if not n.is_string or _shift_date(n.this) is not None:
                    out.append((i, None))
    return out


def _shift_date(s: str):
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return (dt.datetime.strptime(s, fmt) + dt.timedelta(days=1)).strftime(fmt)
        except ValueError:
            pass
    return None


def _apply(sql: str, op: str, site) -> str | None:
    tree = _parse(sql)
    i, extra = site
    n = list(tree.walk())[i]
    if op == "drop_predicate":
        conj = list(n.this.flatten()) if isinstance(n.this, exp.And) else [n.this]
        rest = [c for k, c in enumerate(conj) if k != extra]
        if rest:
            n.set("this", exp.and_(*rest))
        else:
            n.pop()
    elif op == "flip_comparison":
        swap = {exp.GT: exp.GTE, exp.GTE: exp.GT, exp.LT: exp.LTE, exp.LTE: exp.LT}[type(n)]
        n.replace(swap(this=n.this.copy(), expression=n.expression.copy()))
    elif op == "change_aggregation":
        if isinstance(n, exp.Count):
            arg = n.this.this if isinstance(n.this, exp.Distinct) else n.this
            if isinstance(n.this, exp.Distinct):
                arg = n.this.expressions[0] if n.this.expressions else None
            if arg is None:
                return None
            n.replace(exp.Sum(this=arg.copy()))
        elif isinstance(n, exp.Sum):
            n.replace(exp.Count(this=n.this.copy()))
        else:  # Avg
            n.replace(exp.Sum(this=n.this.copy()))
    elif op == "remove_distinct":
        if extra == "select":
            n.set("distinct", None)
        else:
            if len(n.expressions) != 1:
                return None
            n.replace(n.expressions[0].copy())
    elif op == "inner_to_left_join":
        n.set("side", "LEFT")
        n.set("kind", None)
    elif op == "change_literal":
        if n.is_string:
            n.replace(exp.Literal.string(_shift_date(n.this)))
        else:
            try:
                v = int(n.this)
                n.replace(exp.Literal.number(v + 1))
            except ValueError:
                v = float(n.this)
                n.replace(exp.Literal.number(round(v * 1.1 if v else 1.0, 6)))
    return tree.sql(dialect="sqlite")


def mutate(q: dict) -> list[dict]:
    tree = _parse(q["SQL"])
    if tree is None:
        return []
    out, seen = [], {q["SQL"].strip()}
    for op in OPERATORS:
        sites = _sites(tree, op)
        random.Random(f"{q['question_id']}|{op}").shuffle(sites)
        for site in sites[:MAX_SITES]:
            try:
                m = _apply(q["SQL"], op, site)
            except Exception:  # noqa: BLE001
                m = None
            if m and m.strip() not in seen:
                seen.add(m.strip())
                out.append({"question_id": q["question_id"], "db_id": q["db_id"], "op": op, "sql": m})
    return out


def _run_db(db_id: str, qs: list[dict], gold_rows: dict, timeout: float) -> list[dict]:
    conn = connect_ro(db_path(db_id))
    out = []
    for q in qs:
        for m in mutate(q):
            r = execute(None, m["sql"], timeout, conn=conn)
            m["status"] = ("error" if not r.ok else
                           "ex_correct" if same_set(r.rows, gold_rows[q["question_id"]]) else "ex_wrong")
            out.append(m)
    conn.close()
    return out


def main() -> None:
    import pickle
    kept = set(json.loads((path("results") / "e0_gold.json").read_text())["kept_question_ids"])
    gold_rows = pickle.loads((ROOT / "cache" / "gold_original.pkl").read_bytes())
    qs = [q for q in load_questions() if q["question_id"] in kept]
    by_db = {}
    for q in qs:
        by_db.setdefault(q["db_id"], []).append(q)
    timeout = config()["execution"]["timeout_s"]
    allm = []
    with ProcessPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(_run_db, d, v, {q["question_id"]: gold_rows[q["question_id"]] for q in v}, timeout)
                for d, v in by_db.items()]
        for f in futs:
            allm += f.result()
    allm.sort(key=lambda m: (m["question_id"], OPERATORS.index(m["op"]), m["sql"]))
    with open(ROOT / "cache" / "mutants_all.jsonl", "w", encoding="utf-8") as f:
        for m in allm:
            f.write(json.dumps(m) + "\n")
    qdir = ROOT / "cache" / "queries"
    qdir.mkdir(parents=True, exist_ok=True)
    with open(qdir / "mutants.jsonl", "w", encoding="utf-8") as f:
        for m in allm:
            if m["status"] == "ex_correct":
                f.write(json.dumps({"source": "mutant", "question_id": m["question_id"], "db_id": m["db_id"],
                                    "op": m["op"], "sql": m["sql"]}) + "\n")
    from collections import Counter
    print(Counter((m["op"], m["status"]) for m in allm))


if __name__ == "__main__":
    main()
