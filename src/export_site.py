"""Export the deployable website's data (site/data/): results + a browser-runnable audit.

For each playground database the site ships, gzipped:
  db/{db}__original.sqlite.gz    the untouched BIRD database
  db/{db}__all_s{seed}.sqlite.gz the audit overlay for that seed: only the perturbed tables
The browser opens an overlay and ATTACHes the original as `orig`, exactly like
perturb.open_variant, so unperturbed tables resolve to the original.

Before the site data is written, the audit is re-run in Python on exactly those overlay files
and the per-database EX-correct / right-by-luck counts are checked against
results/e3_breakdown.csv.

    python src/export_site.py [--work-dir C:/rbl_site_work] [--db financial ...]
"""
from __future__ import annotations

import argparse
import gzip
import json
import shutil
import time
from pathlib import Path

import pandas as pd

from data import config, db_path, load_questions, path
from executor import ExecResult, execute, same_set
from perturb import ALL_TYPES, VariantBuilder, check_integrity, open_variant, variant_path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site" / "data"
PLAY_DBS = ["financial", "debit_card_specializing", "toxicology", "superhero", "student_club",
            "california_schools"]
MODELS = {"small": "nvidia_nemotron-3.5-lightning-30b-a3b",
          "mid": "poolside_laguna-xs-2.1",
          "large": "nvidia_nemotron-3.5-super-vl-120b-a12b"}
TIMEOUT_S = 30


def run_overlay(overlay: Path, db: str, sql: str) -> ExecResult:
    """Run on overlay + original attached as `orig`, with the same 30 s timeout as executor.py."""
    if not sql or not sql.strip():
        return ExecResult(ok=False, error="empty sql")
    conn = open_variant(overlay, db)
    deadline = time.perf_counter() + TIMEOUT_S
    conn.set_progress_handler(lambda: 1 if time.perf_counter() > deadline else 0, 10_000)
    try:
        return ExecResult(ok=True, rows=conn.execute(sql).fetchall())
    except Exception as e:  # noqa: BLE001 - any failure counts as wrong
        return ExecResult(ok=False, error=f"{type(e).__name__}: {e}")
    finally:
        conn.close()


def study_timeouts(db: str) -> set[str]:
    """SQL keys whose run on the original database timed out in the study's own run. A query near
    the 30 s limit can finish on a quieter machine; the site keeps the study's verdict for those."""
    from variants_run import load_store
    return {k for k, fp in load_store(db).get("original", {}).items() if getattr(fp, "error", None) == "timeout"}


def perturb_sample(work: Path, seed: int = 0, n: int = 7) -> dict:
    """A few real rows of superhero.superhero, original vs the seed-0 audit copy, for the
    'how it works' illustration on the site."""
    import sqlite3
    cols = ["id", "superhero_name", "height_cm", "weight_kg"]
    sel = f"SELECT {', '.join(cols)} FROM %s ORDER BY id LIMIT {n}"
    with sqlite3.connect(db_path("superhero")) as c:
        orig = c.execute(sel % "superhero").fetchall()
    conn = open_variant(variant_path("superhero", ALL_TYPES, seed, work), "superhero")
    ids = [r[0] for r in orig]
    copy = {r[0]: r for r in conn.execute(
        f"SELECT {', '.join(cols)} FROM superhero WHERE id IN ({','.join('?' * len(ids))})", ids)}
    extra = conn.execute(f"SELECT {', '.join(cols)} FROM superhero WHERE id NOT IN "
                         f"(SELECT id FROM orig.superhero) ORDER BY id LIMIT 2").fetchall()
    conn.close()
    return {"table": "superhero", "cols": cols, "original": orig,
            "copy": [list(copy[i]) if i in copy else None for i in ids], "inserted": extra}


def gz(src: Path, dst: Path) -> int:
    with open(src, "rb") as f, gzip.GzipFile(dst, "wb", compresslevel=9, mtime=0) as g:
        shutil.copyfileobj(f, g)
    return dst.stat().st_size


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work-dir", default=str(path("variants") / ".site"))
    ap.add_argument("--db", nargs="*", help="only check these databases (resumable chunks)")
    args = ap.parse_args()
    work = Path(args.work_dir)
    seeds = config()["audit"]["seeds"]

    dropped = {int(d["question_id"]) for d in json.loads((path("results") / "e0_gold.json").read_text())["dropped"]}
    qs = [q for q in load_questions() if q["db_id"] in PLAY_DBS and int(q["question_id"]) not in dropped]
    preds = {}
    for alias, stem in MODELS.items():
        for line in open(ROOT / "cache" / "generations" / f"{stem}.jsonl", encoding="utf-8"):
            r = json.loads(line)
            preds[(alias, r["question_id"])] = r["sql"]
    e3 = pd.read_csv(path("results") / "e3_breakdown.csv")
    e3 = e3[e3.dimension == "db_id"]

    for db in args.db or PLAY_DBS:
        ck = work / f"{db}_overlay_checked.json"  # checkpoint per database
        if ck.exists():
            print(f"{db}: checked earlier", flush=True)
            continue
        (work / db).mkdir(parents=True, exist_ok=True)
        b = VariantBuilder(db)
        overlays = []
        for s in seeds:
            ov = variant_path(db, ALL_TYPES, s, work)
            if not ov.exists():
                b.build(ALL_TYPES, s, ov)
            assert not check_integrity(ov, db, b.rels), f"integrity {db} s{s}"
            overlays.append(ov)
        verdicts, timed_out = {}, study_timeouts(db)
        from variants_run import sql_key
        dq = [q for q in qs if q["db_id"] == db]
        for q in dq:
            g0, gv = execute(db_path(db), q["SQL"], TIMEOUT_S), None
            for alias in MODELS:
                sql = preds.get((alias, q["question_id"]))
                if sql_key(sql) in timed_out:  # timed out in the study run: wrong, as there
                    verdicts[f"{alias}|{q['question_id']}"] = [False, False]
                    continue
                p0 = execute(db_path(db), sql, TIMEOUT_S)
                ex = g0.ok and p0.ok and same_set(p0.rows, g0.rows)
                aud = False
                if ex:  # the variants matter only for EX-correct predictions
                    gv = gv or [run_overlay(o, db, q["SQL"]) for o in overlays]
                    aud = True
                    for o, g in zip(overlays, gv):
                        if g.ok and g.rows:  # valid variant for this question
                            pv = run_overlay(o, db, sql)
                            if not (pv.ok and same_set(pv.rows, g.rows)):
                                aud = False
                                break
                verdicts[f"{alias}|{q['question_id']}"] = [bool(ex), bool(aud)]
        mism = []
        for alias in MODELS:
            v = [verdicts[f"{alias}|{q['question_id']}"] for q in dq]
            n_ex, n_luck = sum(x[0] for x in v), sum(x[0] and not x[1] for x in v)
            row = e3[(e3.source == f"base:{alias}") & (e3.group == db)].iloc[0]
            ok = (n_ex, n_luck) == (int(row.n_ex_correct), int(row.n_luck))
            print(f"{db:24s} {alias:5s} EX-correct {n_ex:3d} (results {int(row.n_ex_correct):3d})  "
                  f"luck {n_luck:2d} (results {int(row.n_luck):2d})  {'OK' if ok else 'MISMATCH'}", flush=True)
            if not ok:
                mism.append(alias)
        ck.write_text(json.dumps({"verdicts": verdicts, "mismatches": mism}))

    if args.db:
        return
    (OUT / "db").mkdir(parents=True, exist_ok=True)
    for old in (OUT / "db").glob("*"):
        old.unlink()
    verdicts, sizes, mism = {}, {}, []
    for db in PLAY_DBS:
        saved = json.loads((work / f"{db}_overlay_checked.json").read_text())
        verdicts.update(saved["verdicts"])
        mism += [(db, m) for m in saved["mismatches"]]
        n = gz(db_path(db), OUT / "db" / f"{db}__original.sqlite.gz")
        for s in seeds:
            n += gz(variant_path(db, ALL_TYPES, s, work), OUT / "db" / f"{db}__all_s{s}.sqlite.gz")
        sizes[db] = n
        print(f"  {db}: {n / 1e6:.1f} MB to download", flush=True)
    finance = set(config()["dataset"]["finance_dbs"])
    play = {
        "dbs": [{"id": db, "bytes": sizes[db], "finance": db in finance,
                 "n": sum(q["db_id"] == db for q in qs),
                 "files": {f.name.split("__")[1].split(".")[0]: f.stat().st_size
                           for f in sorted((OUT / "db").glob(f"{db}__*"))}} for db in PLAY_DBS],
        "seeds": seeds,
        "questions": [{
            "id": q["question_id"], "db": q["db_id"], "difficulty": q["difficulty"],
            "question": q["question"], "evidence": q.get("evidence") or "", "gold": q["SQL"],
            "preds": {a: {"sql": preds.get((a, q["question_id"])),
                          "ex": verdicts[f"{a}|{q['question_id']}"][0],
                          "audited": verdicts[f"{a}|{q['question_id']}"][1]} for a in MODELS},
        } for q in qs],
        "verified_against": "results/e3_breakdown.csv",
        "verified": not mism,
    }
    play["sample"] = perturb_sample(work)
    (OUT / "play.json").write_text(json.dumps(play, ensure_ascii=False), encoding="utf-8")
    shutil.copyfile(ROOT / "dashboard" / "data.json", OUT / "results.json")
    print("mismatches:", mism or "none")


if __name__ == "__main__":
    main()
