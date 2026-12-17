"""E1 (and E8): generate SQL with each pinned model; cache every response.

  python src/generate.py --list-models            # print /v1/models
  python src/generate.py                          # baseline prompt, all pinned models
  python src/generate.py --prompt semantic        # RQ5 semantic-layer prompt

Cache: cache/generations/{model}.jsonl (baseline) or {model}__semantic.jsonl, one line per
question_id. Cached questions are never sent again. Extracted SQL is exported to
cache/queries/{prompt}__{alias}.jsonl for the audit.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from data import (ROOT, column_descriptions, config, load_questions, path,  # noqa: E402
                  sample_rows, schema_ddl)

MAX_CELL = 80  # truncate long example values in the prompt


def _cell(v) -> str:
    s = "NULL" if v is None else str(v)
    s = s.replace("\n", " ")
    return s if len(s) <= MAX_CELL else s[:MAX_CELL] + "..."


@lru_cache(maxsize=None)
def schema_block(db_id: str, semantic: bool) -> str:
    n = config()["llm"]["sample_rows"]
    descs = column_descriptions(db_id) if semantic else {}
    descs_lc = {k.lower(): v for k, v in descs.items()}
    parts = []
    for table, ddl in schema_ddl(db_id):
        parts.append(ddl.strip() + ";")
        cols, rows = sample_rows(db_id, table, n)
        parts.append(f"/* {n} example rows from {table}:\n" + "\t".join(cols) + "\n" +
                     "\n".join("\t".join(_cell(v) for v in r) for r in rows) + "\n*/")
        if semantic and table.lower() in descs_lc:
            lines = []
            for d in descs_lc[table.lower()]:
                if not d["column"]:
                    continue
                s = f"-- {d['column']}: {d['description']}"
                if d["value_description"]:
                    s += f" (values: {d['value_description']})"
                lines.append(" ".join(s.split()))
            parts.append(f"/* Column descriptions for {table}:\n" + "\n".join(lines) + "\n*/")
    return "\n".join(parts)


def build_prompt(q: dict, semantic: bool = False) -> str:
    return ("You are an expert SQLite developer.\n"
            "Database schema:\n"
            f"{schema_block(q['db_id'], semantic)}\n\n"
            f"External knowledge: {q.get('evidence') or ''}\n"
            f"Question: {q['question']}\n\n"
            "Return only one SQLite query in a ```sql code block.")


_SQL_BLOCK = re.compile(r"```sql\s*(.*?)(?:```|$)", re.S | re.I)


def extract_sql(reply: str) -> str:
    m = _SQL_BLOCK.search(reply or "")
    sql = m.group(1) if m else (reply or "")
    return sql.strip().rstrip(";").strip()


def safe(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", model)


def cache_file(model: str, prompt: str) -> Path:
    return path("cache") / (safe(model) + ("" if prompt == "base" else f"__{prompt}") + ".jsonl")


def load_cache(p: Path) -> dict[int, dict]:
    if not p.exists():
        return {}
    out = {}
    with open(p, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                r = json.loads(line)
                out[r["question_id"]] = r
    return out


def run_model(client, alias: str, model: str, prompt: str, qs: list[dict], workers: int) -> None:
    cf = cache_file(model, prompt)
    cf.parent.mkdir(parents=True, exist_ok=True)
    cached = load_cache(cf)
    todo = [q for q in qs if q["question_id"] not in cached]
    print(f"{alias} ({model}) [{prompt}]: {len(cached)} cached, {len(todo)} to generate", flush=True)
    lock = threading.Lock()

    def one(q):
        c = client.complete(model, build_prompt(q, semantic=(prompt == "semantic")))
        rec = {"question_id": q["question_id"], "db_id": q["db_id"], "model": model, "prompt": prompt,
               "reply": c.text, "sql": extract_sql(c.text), "prompt_tokens": c.prompt_tokens,
               "completion_tokens": c.completion_tokens, "seconds": round(c.seconds, 3),
               "finish_reason": c.finish_reason}
        with lock, open(cf, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
        return rec

    done = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(one, q) for q in todo]
        for f in as_completed(futs):
            f.result()
            done += 1
            if done % 25 == 0:
                print(f"  {alias}: {done}/{len(todo)}", flush=True)


def export_queries(prompt: str) -> None:
    """cache/generations -> cache/queries/{prompt}__{alias}.jsonl (audit candidates)."""
    qdir = ROOT / "cache" / "queries"
    qdir.mkdir(parents=True, exist_ok=True)
    for alias, model in config()["llm"]["models"].items():
        if not model:
            continue
        cached = load_cache(cache_file(model, prompt))
        if not cached:
            continue
        with open(qdir / f"{prompt}__{alias}.jsonl", "w", encoding="utf-8") as f:
            for qid in sorted(cached):
                r = cached[qid]
                f.write(json.dumps({"source": f"{prompt}:{alias}", "question_id": qid, "db_id": r["db_id"],
                                    "model": model, "sql": r["sql"]}) + "\n")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list-models", action="store_true")
    ap.add_argument("--prompt", choices=["base", "semantic"], default="base")
    ap.add_argument("--models", nargs="*", help="aliases from config.yaml (default: all)")
    ap.add_argument("--limit", type=int, help="only the first N questions (spot checks)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--export-only", action="store_true")
    args = ap.parse_args()

    if not args.export_only:
        from llm_client import LLMClient
        client = LLMClient()
        if args.list_models:
            print("\n".join(client.list_models()))
            return
        kept = set(json.loads((path("results") / "e0_gold.json").read_text())["kept_question_ids"])
        qs = [q for q in load_questions() if q["question_id"] in kept][: args.limit]
        models = config()["llm"]["models"]
        for alias in args.models or list(models):
            if not models.get(alias):
                sys.exit(f"model '{alias}' not pinned in config.yaml")
            run_model(client, alias, models[alias], args.prompt, qs, args.workers)
    export_queries(args.prompt)


if __name__ == "__main__":
    main()
