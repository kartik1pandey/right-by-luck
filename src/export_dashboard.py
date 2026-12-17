"""results/ (+ the variant store for case rows) -> dashboard/data.json."""
from __future__ import annotations

import json
import pickle
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
from data import ROOT, config, load_questions, path  # noqa: E402
from variants_run import STORE, sql_key  # noqa: E402

OUT = path("results")
MAX_ROWS = 15


def _csv(name):
    p = OUT / name
    return json.loads(pd.read_csv(p, keep_default_na=False, na_values=[""]).to_json(orient="records")) if p.exists() else []


def _json(name):
    p = OUT / name
    return json.loads(p.read_text()) if p.exists() else None


def _rows(fp):
    if fp is None:
        return {"ok": False, "n": 0, "rows": [], "truncated": False, "error": "not run"}
    rows = fp.rows if fp.rows is not None else []
    return {"ok": fp.ok, "n": fp.n, "rows": [list(map(_cell, r)) for r in rows[:MAX_ROWS]],
            "truncated": fp.rows is None or fp.n > MAX_ROWS, "error": fp.error}


def _cell(v):
    if isinstance(v, float):
        return round(v, 6)
    return v


def cases() -> list[dict]:
    """Every right-by-luck case of the baseline models, with rows for the case explorer."""
    from audit import judge_source
    from analyze import model_sources
    qm = {q["question_id"]: q for q in load_questions()}
    labels = {}
    tax = OUT / "e7_cases.csv"
    if tax.exists():
        for r in pd.read_csv(tax).itertuples():
            labels[(r.source, r.question_id)] = r.labels.split("|")
    manual = {}
    hc = ROOT / "controls" / "human_check.csv"
    if hc.exists():
        for r in pd.read_csv(hc).itertuples():
            manual[(r.source, int(r.question_id))] = {"truly_wrong": bool(r.truly_wrong), "reason": r.reason,
                                                      "category": r.manual_category}
    stores, out = {}, []
    for s in model_sources("base"):
        df = judge_source(s)
        for r in df[df.luck].itertuples():
            st = stores.setdefault(r.db_id, pickle.loads((STORE / f"{r.db_id}.pkl").read_bytes()))
            q = qm[r.question_id]
            gk, pk = sql_key(q["SQL"]), sql_key(r.sql)
            var = st["variants"][r.first_divergent]["results"]
            out.append({
                "id": f"{s}|{r.question_id}", "source": s, "alias": s.split(":", 1)[1],
                "model": getattr(r, "model", None), "question_id": int(r.question_id), "db_id": r.db_id,
                "difficulty": r.difficulty, "finance": bool(r.finance),
                "question": q["question"], "evidence": q.get("evidence") or "",
                "gold_sql": q["SQL"], "pred_sql": r.sql, "labels": labels.get((s, r.question_id), []),
                "manual": manual.get((s, int(r.question_id))),
                "n_valid": int(r.n_valid), "failed_variants": int(r.failed_variants),
                "original": {"gold": _rows(st["original"].get(gk)), "pred": _rows(st["original"].get(pk))},
                "variant": {"tag": r.first_divergent, "gold": _rows(var.get(gk)), "pred": _rows(var.get(pk))},
            })
    return out


def main() -> None:
    cfg = config()
    meta = _json("meta.json") or {}
    data = {
        "meta": {"models": cfg["llm"]["models"], "k": cfg["audit"]["k"],
                 "finance_dbs": cfg["dataset"]["finance_dbs"],
                 "dataset": (meta.get("dataset") or {}).get("name"),
                 "e0": {k: v for k, v in (_json("e0_gold.json") or {}).items()
                        if k not in ("kept_question_ids",)},
                 "variants": _json("variants_summary.json")},
        "e2": _csv("e2_main.csv"), "e2_pairwise": _csv("e2_pairwise.csv"),
        "e3": _csv("e3_breakdown.csv"), "e4": _csv("e4_k.csv"), "e5": _csv("e5_types.csv"),
        "e6": _json("e6_controls.json"), "e7": _csv("e7_taxonomy.csv"),
        "e7_validation": _json("e7_labeller_validation.json"),
        "e7_manual": _json("e7_manual_check.json"), "e8": _csv("e8_semantic.csv"),
        "headline": _json("headline.json"),
        "cases": cases(),
    }
    d = ROOT / "dashboard"
    d.mkdir(exist_ok=True)
    (d / "data.json").write_text(json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
    print(f"dashboard/data.json: {len(data['cases'])} cases, {(d / 'data.json').stat().st_size / 1e6:.2f} MB")


if __name__ == "__main__":
    main()
