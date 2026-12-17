"""Run candidate queries on the original DB and on ephemeral perturbed variants.

Candidate queries come from cache/queries/*.jsonl ({source, question_id, db_id, sql}).
Gold queries are always candidates (source "gold"). For each database:

1. every candidate is executed on the original DB (fingerprint cached);
2. for each variant spec (types, seed) the overlay is built, integrity-checked (logged),
   and gold + every candidate that is EX-correct on the original is executed on it;
3. the overlay is deleted. Results are cached per (spec, sql hash), so re-runs only
   execute queries that are new.

Store: cache/variant_results/{db_id}.pkl
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pickle
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).parent))
from data import ROOT, config, db_path, load_questions, path  # noqa: E402
from executor import connect_ro, execute, normalize_rows  # noqa: E402
from perturb import ALL_TYPES, VariantBuilder, check_integrity, open_variant, variant_path  # noqa: E402

STORE = ROOT / "cache" / "variant_results"
QUERIES = ROOT / "cache" / "queries"
MAX_KEEP_ROWS = 200


def FP(ok: bool, n: int = 0, set_h: str = "", multi_h: str = "", ord_h: str = "",
       rows: list | None = None, error: str | None = None) -> SimpleNamespace:
    """Fingerprint of one execution (SimpleNamespace so pickles load from any entry point).
    rows: normalised rows, kept when n <= MAX_KEEP_ROWS."""
    return SimpleNamespace(ok=ok, n=n, set_h=set_h, multi_h=multi_h, ord_h=ord_h, rows=rows, error=error)


def _h(obj) -> str:
    return hashlib.sha1(repr(obj).encode("utf-8", "replace")).hexdigest()


def fingerprint(res) -> FP:
    if not res.ok:
        return FP(ok=False, error=res.error)
    rows = normalize_rows(res.rows)
    key = repr
    return FP(ok=True, n=len(rows),
              set_h=_h(sorted(set(rows), key=key)),
              multi_h=_h(sorted(rows, key=key)),
              ord_h=_h(rows),
              rows=rows if len(rows) <= MAX_KEEP_ROWS else None)


def sql_key(sql: str) -> str:
    return hashlib.sha1((sql or "").strip().encode()).hexdigest()


# ------------------------------------------------------------------ specs

def main_specs() -> list[tuple[tuple[str, ...], int]]:
    return [(ALL_TYPES, s) for s in config()["audit"]["seeds"]]


def all_specs() -> list[tuple[tuple[str, ...], int]]:
    kmax = max(config()["audit"]["k_ablation"])
    specs = [(ALL_TYPES, s) for s in range(kmax)]                      # E2/E4
    specs += [((t,), s) for t in ALL_TYPES for s in config()["audit"]["seeds"]]  # E5
    return specs


def spec_tag(types, seed) -> str:
    return variant_path("x", tuple(types), seed).stem


# ------------------------------------------------------------------ candidates

def load_candidates() -> list[dict]:
    kept = set(json.loads((path("results") / "e0_gold.json").read_text())["kept_question_ids"])
    out = [{"source": "gold", "question_id": q["question_id"], "db_id": q["db_id"], "sql": q["SQL"]}
           for q in load_questions() if q["question_id"] in kept]
    files = sorted(QUERIES.glob("*.jsonl")) if QUERIES.exists() else []
    files += sorted((ROOT / "controls").glob("*.jsonl"))  # hand-written controls (E6)
    for f in files:
        with open(f, encoding="utf-8") as fh:
            out += [json.loads(line) for line in fh if line.strip()]
    return [c for c in out if c["question_id"] in kept]


def load_store(db_id: str) -> dict:
    p = STORE / f"{db_id}.pkl"
    return pickle.loads(p.read_bytes()) if p.exists() else {"original": {}, "variants": {}}


def save_store(db_id: str, store: dict) -> None:
    STORE.mkdir(parents=True, exist_ok=True)
    tmp = STORE / f"{db_id}.pkl.tmp"
    tmp.write_bytes(pickle.dumps(store))
    tmp.replace(STORE / f"{db_id}.pkl")


# ------------------------------------------------------------------ worker

def run_db(db_id: str, specs: list, timeout: float, keep: bool = False, work_dir: str | None = None) -> dict:
    t0 = time.time()
    store = load_store(db_id)
    cands = [c for c in load_candidates() if c["db_id"] == db_id]
    gold_sql = {c["question_id"]: c["sql"] for c in cands if c["source"] == "gold"}

    # 1. original
    orig = store["original"]
    todo = {sql_key(c["sql"]): c["sql"] for c in cands if sql_key(c["sql"]) not in orig}
    if todo:
        conn = connect_ro(db_path(db_id))
        for k, sql in todo.items():
            orig[k] = fingerprint(execute(None, sql, timeout, conn=conn))
        conn.close()
        save_store(db_id, store)

    # 2. which queries go to variants: gold + EX-correct candidates
    need: dict[str, str] = {}
    for c in cands:
        g, p = orig.get(sql_key(gold_sql[c["question_id"]])), orig[sql_key(c["sql"])]
        if c["source"] == "gold" or (p.ok and g and g.ok and p.set_h == g.set_h):
            need[sql_key(c["sql"])] = c["sql"]

    builder = None
    counts = Counter()
    for types, seed in specs:
        tag = spec_tag(types, seed)
        v = store["variants"].setdefault(tag, {"results": {}, "integrity": None, "stats": None})
        todo = {k: s for k, s in need.items() if k not in v["results"]}
        if not todo:
            continue
        builder = builder or VariantBuilder(db_id)
        out = variant_path(db_id, types, seed, None if keep else Path(work_dir or path("variants") / ".work"))
        v["stats"] = builder.build(types, seed, out)
        v["integrity"] = check_integrity(out, db_id, builder.rels)
        conn = open_variant(out, db_id)
        for k, sql in todo.items():
            v["results"][k] = fingerprint(execute(None, sql, timeout, conn=conn))
        conn.close()
        if not keep:
            out.unlink()
        counts["variants_built"] += 1
        counts["queries_run"] += len(todo)
        save_store(db_id, store)
    return {"db_id": db_id, "seconds": round(time.time() - t0, 1), **counts,
            "integrity_violations": sum(len(v["integrity"] or []) for v in store["variants"].values())}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", nargs="*")
    ap.add_argument("--specs", choices=["main", "all"], default="all")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--keep", action="store_true", help="keep overlay files on disk")
    ap.add_argument("--work-dir", help="where temporary overlays are built (default data/variants/.work)")
    args = ap.parse_args()
    dbs = args.db or sorted({q["db_id"] for q in load_questions()})
    specs = main_specs() if args.specs == "main" else all_specs()
    timeout = config()["execution"]["timeout_s"]
    # big databases first so they don't finish last
    size = {d: db_path(d).stat().st_size for d in dbs}
    dbs.sort(key=lambda d: -size[d])
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        futs = [ex.submit(run_db, d, specs, timeout, args.keep, args.work_dir) for d in dbs]
        for f in as_completed(futs):
            print(json.dumps(f.result()), flush=True)


if __name__ == "__main__":
    main()
