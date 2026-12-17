"""results/ from the variant store: E2 main table, E3 breakdowns, E4 K ablation,
E5 perturbation-type ablation, E6 auditor controls, plus validity/integrity summaries.

Model sources are the candidate files cache/queries/{prompt}__{alias}.jsonl ("base:small" ...).
Everything here is deterministic given the caches (fixed bootstrap seed).
"""
from __future__ import annotations

import itertools
import json
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import audit  # noqa: E402
from data import ROOT, config, path  # noqa: E402
from perturb import ALL_TYPES  # noqa: E402
from stats import mcnemar, mean_ci, paired_diff, ratio_ci  # noqa: E402
from variants_run import STORE, load_candidates  # noqa: E402

OUT = path("results")


def r4(x):
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else round(float(x), 4)


def model_sources(prompt: str = "base") -> list[str]:
    srcs = sorted({c["source"] for c in load_candidates() if c["source"].startswith(prompt + ":")})
    order = {a: i for i, a in enumerate(config()["llm"]["models"])}
    return sorted(srcs, key=lambda s: order.get(s.split(":", 1)[1], 99))


def specs_all(seeds) -> list:
    return [(ALL_TYPES, s) for s in seeds]


def summarize(df: pd.DataFrame) -> dict:
    ex, au = df.ex.to_numpy(), df.audited.to_numpy()
    out = {"n": len(df), "n_ex_correct": int(ex.sum()), "n_luck": int(df.luck.sum())}
    for col in ("ex", "strict_ex", "em", "audited"):
        m, lo, hi = mean_ci(df[col].to_numpy())
        out.update({col: r4(m), f"{col}_lo": r4(lo), f"{col}_hi": r4(hi)})
    d = paired_diff(ex, au)
    out.update({"inflation_pp": r4(100 * d["diff"]), "inflation_lo_pp": r4(100 * d["lo"]),
                "inflation_hi_pp": r4(100 * d["hi"])})
    m, lo, hi = ratio_ci(df.luck.to_numpy(), ex)
    out.update({"luck_rate": r4(m), "luck_rate_lo": r4(lo), "luck_rate_hi": r4(hi)})
    out["mcnemar_p"] = r4(mcnemar(ex, au)["p_value"])
    return out


def e2_e3(sources: list[str]) -> dict[str, pd.DataFrame]:
    frames = {s: audit.judge_source(s) for s in sources}
    rows, brk = [], []
    for s, df in frames.items():
        for subset, d in (("all", df), ("excl_low_variant", df[~df.low_variant])):
            rows.append({"source": s, "subset": subset, **summarize(d)})
        groups = [("difficulty", k, g) for k, g in df.groupby("difficulty")]
        groups += [("db_id", k, g) for k, g in df.groupby("db_id")]
        groups += [("finance", "finance", df[df.finance]), ("finance", "non_finance", df[~df.finance])]
        for dim, k, g in groups:
            brk.append({"source": s, "dimension": dim, "group": k, **summarize(g)})
    main = pd.DataFrame(rows)
    if len(sources) > 1:
        allm = main[main.subset == "all"].copy()
        allm["rank_ex"] = allm.ex.rank(ascending=False, method="min").astype(int)
        allm["rank_audited"] = allm.audited.rank(ascending=False, method="min").astype(int)
        main = main.merge(allm[["source", "subset", "rank_ex", "rank_audited"]], on=["source", "subset"], how="left")
    main.to_csv(OUT / "e2_main.csv", index=False)
    pd.DataFrame(brk).to_csv(OUT / "e3_breakdown.csv", index=False)

    pw = []
    for a, b in itertools.combinations(sources, 2):
        da, db = frames[a].set_index("question_id"), frames[b].set_index("question_id")
        common = da.index.intersection(db.index)
        for metric in ("ex", "audited"):
            d = paired_diff(da.loc[common, metric].to_numpy(), db.loc[common, metric].to_numpy())
            pw.append({"a": a, "b": b, "metric": metric, **{k: r4(v) if isinstance(v, float) else v
                                                             for k, v in d.items()}})
    pd.DataFrame(pw).to_csv(OUT / "e2_pairwise.csv", index=False)
    return frames


def caught_rate(df: pd.DataFrame) -> tuple:
    """Among EX-correct rows: fraction the audit rejects."""
    d = df[df.ex]
    return ratio_ci(d.luck.to_numpy(), np.ones(len(d))) if len(d) else (np.nan,) * 3


def e4(sources: list[str]) -> pd.DataFrame:
    rows = []
    for s in sources + ["mutant"]:
        for k in config()["audit"]["k_ablation"]:
            df = audit.judge_source(s, specs=specs_all(range(k)))
            m, lo, hi = caught_rate(df)
            rows.append({"source": s, "k": k, "n_ex_correct": int(df.ex.sum()), "n_luck": int(df.luck.sum()),
                         "luck_rate": r4(m), "luck_rate_lo": r4(lo), "luck_rate_hi": r4(hi),
                         "audited": r4(df.audited.mean())})
    out = pd.DataFrame(rows)
    out.to_csv(OUT / "e4_k.csv", index=False)
    return out


def e5(sources: list[str]) -> pd.DataFrame:
    seeds = config()["audit"]["seeds"]
    rows = []
    for s in sources + ["mutant"]:
        for t in list(ALL_TYPES) + ["all"]:
            specs = specs_all(seeds) if t == "all" else [((t,), sd) for sd in seeds]
            df = audit.judge_source(s, specs=specs)
            m, lo, hi = caught_rate(df)
            rows.append({"source": s, "perturbation": t, "n_ex_correct": int(df.ex.sum()),
                         "n_luck": int(df.luck.sum()), "luck_rate": r4(m), "luck_rate_lo": r4(lo),
                         "luck_rate_hi": r4(hi), "mean_valid_variants": r4(df.n_valid.mean())})
    out = pd.DataFrame(rows)
    out.to_csv(OUT / "e5_types.csv", index=False)
    return out


def e6() -> dict:
    res = {}
    g = audit.judge_source("gold")
    res["gold_vs_gold"] = {"n": len(g), "ex": r4(g.ex.mean()), "audited": r4(g.audited.mean()),
                           "luck_rate": r4(g.luck.sum() / max(1, g.ex.sum()))}
    rw = audit.judge_source("rewrite")
    rw = rw[rw.sql.notna()]
    res["rewrites"] = {"n": len(rw), "ex_correct": int(rw.ex.sum()), "false_alarms": int(rw.luck.sum()),
                       "false_alarm_rate": r4(rw.luck.sum() / max(1, rw.ex.sum())),
                       "flagged": rw[rw.luck][["question_id", "style", "first_divergent"]].to_dict("records")}
    allm = [json.loads(line) for line in open(ROOT / "cache" / "mutants_all.jsonl", encoding="utf-8")]
    mu = audit.judge_source("mutant")
    mu = mu[mu.sql.notna()]
    per_op = {}
    for op, d in [("all", mu)] + list(mu.groupby("op")):
        gen = [m for m in allm if op == "all" or m["op"] == op]
        m_s, lo_s, hi_s = ratio_ci((~d.strict_ex).to_numpy(), np.ones(len(d)))
        m_a, lo_a, hi_a = ratio_ci(d.luck.to_numpy(), np.ones(len(d)))
        m_b, lo_b, hi_b = ratio_ci((d.luck | ~d.strict_ex).to_numpy(), np.ones(len(d)))
        per_op[op] = {"generated": len(gen), "errors": sum(m["status"] == "error" for m in gen),
                      "ex_wrong": sum(m["status"] == "ex_wrong" for m in gen), "ex_correct": len(d),
                      "caught_ex": 0.0,
                      "caught_strict_ex": r4(m_s), "caught_strict_ex_ci": [r4(lo_s), r4(hi_s)],
                      "caught_audit": r4(m_a), "caught_audit_ci": [r4(lo_a), r4(hi_a)],
                      "caught_audit_or_strict": r4(m_b), "caught_audit_or_strict_ci": [r4(lo_b), r4(hi_b)]}
    res["mutants"] = per_op
    hc = ROOT / "controls" / "human_check.csv"
    if hc.exists():
        h = pd.read_csv(hc)
        lab = h[h.truly_wrong.notna()]
        tw = lab.truly_wrong.astype(bool).to_numpy()
        m_p, lo_p, hi_p = ratio_ci(tw, np.ones(len(tw))) if len(tw) else (None, None, None)
        res["human_check"] = {"n": len(lab), "truly_wrong": int(tw.sum()),
                              "precision": r4(m_p) if len(tw) else None,
                              "precision_ci": [r4(lo_p), r4(hi_p)] if len(tw) else None,
                              "sample": "50 right-by-luck cases drawn with random.Random(0) from the base-prompt models",
                              "reviewer": "labelled by the AI assistant (Claude) that built the pipeline, not by an independent human",
                              "file": "controls/human_check.csv"}
    (OUT / "e6_controls.json").write_text(json.dumps(res, indent=2))
    return res


def validity_and_integrity() -> dict:
    g = audit.judge_source("gold")
    nv = g.n_valid
    out = {"main_k": config()["audit"]["k"],
           "mean_valid_variants": r4(nv.mean()),
           "questions_low_variant": int(g.low_variant.sum()),
           "low_variant_question_ids": g[g.low_variant].question_id.tolist(),
           "valid_variant_histogram": {int(k): int(v) for k, v in nv.value_counts().sort_index().items()}}
    built, viol = 0, []
    for f in sorted(STORE.glob("*.pkl")):
        st = pickle.loads(f.read_bytes())
        for tag, v in st["variants"].items():
            if v["integrity"] is not None:
                built += 1
                viol += [f"{f.stem}/{tag}: {e}" for e in v["integrity"]]
    out["variants_built"] = built
    out["integrity_violations"] = viol
    (OUT / "variants_summary.json").write_text(json.dumps(out, indent=2))
    return out


def e7(frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Error categories of right-by-luck cases per model (primary and any-label counts)."""
    from taxonomy import CATEGORIES, label, validate_on_mutants
    from data import load_questions
    gold = {q["question_id"]: q["SQL"] for q in load_questions()}
    rows, cases = [], []
    for s, df in frames.items():
        luck = df[df.luck]
        prim, anyl = {c: 0 for c in CATEGORIES}, {c: 0 for c in CATEGORIES}
        for _, r in luck.iterrows():
            p, alls = label(r.sql, gold[r.question_id])
            prim[p] += 1
            for c in alls:
                anyl[c] += 1
            cases.append({"source": s, "question_id": int(r.question_id), "db_id": r.db_id,
                          "primary": p, "labels": "|".join(alls)})
        for c in CATEGORIES:
            rows.append({"source": s, "category": c, "primary": prim[c], "any_label": anyl[c],
                         "n_luck": len(luck), "primary_share": r4(prim[c] / len(luck)) if len(luck) else None})
    out = pd.DataFrame(rows)
    out.to_csv(OUT / "e7_taxonomy.csv", index=False)
    pd.DataFrame(cases).to_csv(OUT / "e7_cases.csv", index=False)
    (OUT / "e7_labeller_validation.json").write_text(json.dumps(validate_on_mutants(), indent=2))
    hc = ROOT / "controls" / "human_check.csv"
    if hc.exists():
        h = pd.read_csv(hc).merge(pd.DataFrame(cases), on=["source", "question_id", "db_id"])
        agree = (h.primary == h.manual_category)
        conf = h.groupby(["manual_category", "primary"]).size().reset_index(name="n")
        (OUT / "e7_manual_check.json").write_text(json.dumps({
            "n": len(h), "primary_agreement": r4(agree.mean()) if len(h) else None,
            "agreement_truly_wrong_only": r4(agree[h.truly_wrong.astype(bool)].mean()) if h.truly_wrong.any() else None,
            "manual_distribution": h.manual_category.value_counts().to_dict(),
            "auto_distribution": h.primary.value_counts().to_dict(),
            "confusion": conf.to_dict(orient="records"),
            "reviewer": "labelled by the AI assistant (Claude) that built the pipeline, not by an independent human"},
            indent=2))
    return out


def e8() -> pd.DataFrame | None:
    """Semantic-layer prompt vs baseline: EX gain vs audited gain per model (paired over questions)."""
    sem = model_sources("semantic")
    if not sem:
        return None
    rows = []
    for s in sem:
        alias = s.split(":", 1)[1]
        b = audit.judge_source(f"base:{alias}").set_index("question_id")
        m = audit.judge_source(s).set_index("question_id")
        common = b.index.intersection(m.index)
        b, m = b.loc[common], m.loc[common]
        row = {"model": alias, "n": len(common)}
        for metric in ("ex", "audited"):
            d = paired_diff(m[metric].to_numpy(), b[metric].to_numpy())
            row.update({f"{metric}_base": r4(b[metric].mean()), f"{metric}_semantic": r4(m[metric].mean()),
                        f"{metric}_gain_pp": r4(100 * d["diff"]), f"{metric}_gain_lo_pp": r4(100 * d["lo"]),
                        f"{metric}_gain_hi_pp": r4(100 * d["hi"]), f"{metric}_gain_significant": d["significant"]})
        lb = ratio_ci(b.luck.to_numpy(), b.ex.to_numpy())
        lm = ratio_ci(m.luck.to_numpy(), m.ex.to_numpy())
        row.update({"luck_rate_base": r4(lb[0]), "luck_rate_semantic": r4(lm[0])})
        # gain difference (audited gain - EX gain), paired over questions
        gd = paired_diff((m.audited.astype(float) - b.audited.astype(float)).to_numpy(),
                         (m.ex.astype(float) - b.ex.astype(float)).to_numpy())
        row.update({"audited_minus_ex_gain_pp": r4(100 * gd["diff"]), "audited_minus_ex_gain_lo_pp": r4(100 * gd["lo"]),
                    "audited_minus_ex_gain_hi_pp": r4(100 * gd["hi"])})
        rows.append(row)
    out = pd.DataFrame(rows)
    out.to_csv(OUT / "e8_semantic.csv", index=False)
    return out


def generation_meta() -> dict:
    """Calls, tokens and wall time per model/prompt from cache/generations -> results/meta.json."""
    from generate import cache_file, load_cache
    out = {}
    for prompt in ("base", "semantic"):
        for alias, model in config()["llm"]["models"].items():
            c = load_cache(cache_file(model, prompt))
            if not c:
                continue
            v = list(c.values())
            out[f"{prompt}:{alias}"] = {
                "model": model, "calls": len(v),
                "prompt_tokens": sum(r["prompt_tokens"] or 0 for r in v),
                "completion_tokens": sum(r["completion_tokens"] or 0 for r in v),
                "api_seconds": round(sum(r["seconds"] for r in v), 1),
                "finish_length": sum(r["finish_reason"] == "length" for r in v),
                "empty_sql": sum(not r["sql"] for r in v)}
    meta_p = OUT / "meta.json"
    meta = json.loads(meta_p.read_text()) if meta_p.exists() else {}
    meta["generation"] = out
    meta["llm"] = {k: v for k, v in config()["llm"].items() if k != "models"} | {"models": config()["llm"]["models"]}
    meta_p.write_text(json.dumps(meta, indent=2))
    return out


def headline() -> dict:
    """Pooled numbers for the README/dashboard headline, all derived from files in results/."""
    e2 = pd.read_csv(OUT / "e2_main.csv")
    e2 = e2[e2.subset == "all"]
    ctrl = json.loads((OUT / "e6_controls.json").read_text())
    n_luck, n_ex = int(e2.n_luck.sum()), int(e2.n_ex_correct.sum())
    out = {"models": e2.source.tolist(), "pooled_n_ex_correct": n_ex, "pooled_n_luck": n_luck,
           "pooled_luck_rate": r4(n_luck / n_ex) if n_ex else None}
    best = e2.sort_values("ex", ascending=False).iloc[0]
    out["best_ex_model"] = {k: (best[k].item() if hasattr(best[k], "item") else best[k])
                            for k in ["source", "ex", "ex_lo", "ex_hi", "audited", "audited_lo", "audited_hi",
                                      "luck_rate", "luck_rate_lo", "luck_rate_hi", "n_luck", "n_ex_correct"]}
    hc = ctrl.get("human_check")
    if hc and hc.get("precision") is not None:
        out["manual_precision"] = hc["precision"]
        out["manual_precision_ci"] = hc["precision_ci"]
        out["estimated_truly_wrong_share_of_ex_correct"] = r4(n_luck / n_ex * hc["precision"])
        out["estimate_note"] = "pooled luck rate x manual-check precision; a point estimate, no CI"
    (OUT / "headline.json").write_text(json.dumps(out, indent=2))
    return out


def main() -> None:
    print("generation:", json.dumps(generation_meta()))
    sources = model_sources("base")
    print("validity:", json.dumps({k: v for k, v in validity_and_integrity().items()
                                   if k != "low_variant_question_ids"}))
    print("e6:", json.dumps(e6(), indent=1)[:3000])
    if sources:
        frames = e2_e3(sources)
        print(pd.read_csv(OUT / "e2_main.csv").to_string())
        print(e7(frames).query("primary > 0").to_string())
    e8r = e8()
    if e8r is not None:
        print(e8r.to_string())
    e4(sources)
    e5(sources)
    print(pd.read_csv(OUT / "e4_k.csv").to_string())
    print(pd.read_csv(OUT / "e5_types.csv").to_string())
    if sources:
        print("headline:", json.dumps(headline()))


if __name__ == "__main__":
    main()
