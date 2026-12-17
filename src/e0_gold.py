"""E0: execute every gold query on its original database; drop and log failures."""
from __future__ import annotations

import hashlib
import json
import pickle
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from data import ROOT, config, db_path, load_questions, path  # noqa: E402
from executor import execute  # noqa: E402


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    cfg = config()
    qs = load_questions()
    timeout = cfg["execution"]["timeout_s"]
    kept, dropped, gold_rows = [], [], {}
    for q in qs:
        r = execute(db_path(q["db_id"]), q["SQL"], timeout)
        rec = {"question_id": q["question_id"], "db_id": q["db_id"], "seconds": round(r.seconds, 3)}
        if not r.ok:
            dropped.append({**rec, "reason": "timeout" if r.timed_out else "error", "detail": r.error})
        elif not r.rows:
            dropped.append({**rec, "reason": "empty"})
        else:
            kept.append(q["question_id"])
            gold_rows[q["question_id"]] = r.rows
        if (len(kept) + len(dropped)) % 100 == 0:
            print(f"{len(kept) + len(dropped)}/{len(qs)}", flush=True)

    out = path("results")
    out.mkdir(parents=True, exist_ok=True)
    n = len(qs)
    res = {
        "n_questions": n,
        "n_kept": len(kept),
        "n_dropped": len(dropped),
        "drop_rate": round(len(dropped) / n, 4),
        "dropped_by_reason": dict(Counter(d["reason"] for d in dropped)),
        "dropped": dropped,
        "kept_question_ids": kept,
        "per_db": dict(Counter(q["db_id"] for q in qs)),
        "per_difficulty": dict(Counter(q["difficulty"] for q in qs)),
        "stop_threshold_exceeded": len(dropped) / n > 0.05,
    }
    (out / "e0_gold.json").write_text(json.dumps(res, indent=2))
    # Gold results on original DBs, reused by the audit (not a reported result).
    (ROOT / "cache" / "gold_original.pkl").write_bytes(pickle.dumps(gold_rows))

    # Dataset provenance -> results/meta.json (merged with existing keys)
    meta_p = out / "meta.json"
    meta = json.loads(meta_p.read_text()) if meta_p.exists() else {}
    commit = cfg["dataset"]["source_repo_commit"]
    manifest = json.loads(path("manifest").read_text())
    meta["dataset"] = {
        "name": "BIRD Mini-Dev (SQLite)",
        "mini_dev_repo_commit": commit,
        "hf_release": manifest.get("release"),
        "hf_revision": manifest.get("revision"),
        "questions_file_sha256": sha256(path("questions")),
        "zip_url": cfg["dataset"]["zip_url"],
        "zip_sha256": meta.get("dataset", {}).get("zip_sha256"),
        "db_sha256": {d.name: sha256(d / f"{d.name}.sqlite")
                      for d in sorted(path("databases").iterdir()) if (d / f"{d.name}.sqlite").exists()},
    }
    meta_p.write_text(json.dumps(meta, indent=2))
    print(json.dumps({k: v for k, v in res.items() if k not in ("dropped", "kept_question_ids")}, indent=2))
    for d in dropped:
        print("DROPPED", d)


if __name__ == "__main__":
    main()
