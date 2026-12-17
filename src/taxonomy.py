"""E7: label right-by-luck cases by an AST diff between predicted and gold SQL.

label(pred, gold) returns (primary, all_labels). Primary follows a fixed priority so
that, e.g., a changed literal is not also reported as a missing + extra predicate.
The labeller is validated on the mutants, whose true category is known.
"""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

import sqlglot
from sqlglot import exp

sys.path.insert(0, str(Path(__file__).parent))

CATEGORIES = ["wrong_join", "wrong_comparison_operator", "wrong_literal", "missing_predicate",
              "extra_predicate", "wrong_aggregation", "missing_distinct", "order_limit",
              "wrong_column", "other"]
MUTANT_TRUTH = {"drop_predicate": "missing_predicate", "flip_comparison": "wrong_comparison_operator",
                "change_aggregation": "wrong_aggregation", "remove_distinct": "missing_distinct",
                "inner_to_left_join": "wrong_join", "change_literal": "wrong_literal"}

_CMP = (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Like, exp.ILike, exp.In,
        exp.Between, exp.Is)
_RANGE = {exp.GT: "gt", exp.GTE: "gte", exp.LT: "lt", exp.LTE: "lte", exp.EQ: "eq", exp.NEQ: "neq"}
_AGG = (exp.Count, exp.Sum, exp.Avg, exp.Min, exp.Max)


def _cols(node) -> frozenset:
    return frozenset(c.name.lower() for c in node.find_all(exp.Column))


def _lits(node) -> tuple:
    return tuple(sorted(str(l.this).lower() for l in node.find_all(exp.Literal)))


def _strip(node):
    """Copy with table qualifiers removed (aliases differ between queries)."""
    n = node.copy()
    for c in n.find_all(exp.Column):
        c.set("table", None)
    return n


def features(sql: str) -> dict | None:
    try:
        tree = sqlglot.parse_one(sql, read="sqlite")
    except Exception:  # noqa: BLE001
        return None
    preds = []  # (kind, cols, lits)
    for clause in list(tree.find_all(exp.Where)) + list(tree.find_all(exp.Having)):
        for n in clause.find_all(*_CMP):
            if isinstance(n.parent, _CMP):
                continue
            preds.append((_RANGE.get(type(n), type(n).__name__.lower()), _cols(n), _lits(n)))
    cmps = []  # every comparison in the query (SELECT/CASE/ON/WHERE/HAVING ...)
    for n in tree.find_all(*_CMP):
        if not isinstance(n.parent, _CMP):
            cmps.append((_RANGE.get(type(n), type(n).__name__.lower()), _cols(n), _lits(n)))
    joins = Counter()
    for j in tree.find_all(exp.Join):
        side = (j.args.get("side") or "").upper()
        kind = (j.args.get("kind") or "").upper()
        joins[(side or ("INNER" if kind in ("", "INNER") else kind), j.this.name.lower()
               if isinstance(j.this, exp.Table) else "subquery")] += 1
    tables = Counter(t.name.lower() for t in tree.find_all(exp.Table))
    aggs = Counter(type(a).__name__.lower() for a in tree.find_all(*_AGG))
    distinct = sum(1 for _ in tree.find_all(exp.Distinct))
    order = [_strip(o).sql(dialect="sqlite").lower() for o in tree.find_all(exp.Order)]
    limits = [l.sql(dialect="sqlite").lower() for l in tree.find_all(exp.Limit)]
    selected = Counter()
    for s in tree.find_all(exp.Select):
        for e in s.expressions:
            selected[_strip(e.unalias() if isinstance(e, exp.Alias) else e).sql(dialect="sqlite").lower()] += 1
    return {"preds": preds, "cmps": cmps, "joins": joins, "tables": tables, "aggs": aggs, "distinct": distinct,
            "order": order, "limits": limits, "cols": _cols(tree), "selected": selected}


def label(pred_sql: str, gold_sql: str) -> tuple[str, list[str]]:
    p, g = features(pred_sql), features(gold_sql)
    if p is None or g is None:
        return "other", ["other"]
    found = []
    if p["joins"] != g["joins"] or p["tables"] != g["tables"]:
        found.append("wrong_join")
    rng = {"gt", "gte", "lt", "lte", "eq", "neq"}
    g_ops, p_ops = {}, {}
    for src, ops in ((g, g_ops), (p, p_ops)):
        for k, c, _ in src["cmps"]:
            if k in rng:
                ops.setdefault(c, Counter())[k] += 1
    if any(c in p_ops and g_ops[c] != p_ops[c] and sum(g_ops[c].values()) == sum(p_ops[c].values())
           for c in g_ops):  # same number of comparisons on these columns, different operators
        found.append("wrong_comparison_operator")
    g_lit, p_lit = Counter((k, c, l) for k, c, l in g["cmps"]), Counter((k, c, l) for k, c, l in p["cmps"])
    gk, pk = Counter((k, c) for k, c, _ in g["cmps"]), Counter((k, c) for k, c, _ in p["cmps"])
    if g_lit != p_lit and gk == pk:
        found.append("wrong_literal")
    sig_g = Counter(c for _, c, _ in g["preds"])
    sig_p = Counter(c for _, c, _ in p["preds"])
    if sig_g - sig_p:
        found.append("missing_predicate")
    if sig_p - sig_g:
        found.append("extra_predicate")
    if p["aggs"] != g["aggs"]:
        found.append("wrong_aggregation")
    if g["distinct"] > p["distinct"]:
        found.append("missing_distinct")
    if p["order"] != g["order"] or p["limits"] != g["limits"]:
        found.append("order_limit")
    if p["cols"] != g["cols"] or p["selected"] != g["selected"]:
        found.append("wrong_column")
    found = [c for c in CATEGORIES if c in found] or ["other"]
    return found[0], found


def validate_on_mutants() -> dict:
    """Agreement of the primary label (and of any label) with the known mutation."""
    import json
    from data import ROOT, load_questions
    gold = {q["question_id"]: q["SQL"] for q in load_questions()}
    rows = [json.loads(line) for line in open(ROOT / "cache" / "queries" / "mutants.jsonl", encoding="utf-8")]
    per = {}
    for m in rows:
        prim, alls = label(m["sql"], gold[m["question_id"]])
        t = MUTANT_TRUTH[m["op"]]
        d = per.setdefault(m["op"], Counter())
        d["n"] += 1
        d["primary_agree"] += prim == t
        d["any_agree"] += t in alls
    out = {op: {"n": d["n"], "primary_agreement": round(d["primary_agree"] / d["n"], 4),
                "any_label_agreement": round(d["any_agree"] / d["n"], 4)} for op, d in per.items()}
    n = sum(d["n"] for d in per.values())
    out["all"] = {"n": n, "primary_agreement": round(sum(d["primary_agree"] for d in per.values()) / n, 4),
                  "any_label_agreement": round(sum(d["any_agree"] for d in per.values()) / n, 4)}
    return out


if __name__ == "__main__":
    import json
    print(json.dumps(validate_on_mutants(), indent=1))
