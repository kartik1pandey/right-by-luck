# Right by Luck: auditing execution accuracy in text-to-SQL

<!-- RESULTS:HEADLINE -->
**Result.** On BIRD Mini-Dev, **31.1%** of the queries that execution accuracy (EX) scores as correct
(82 of 264, pooled over 3 open models) return different rows from the gold query on a perturbed copy of the
database. For the best model, EX falls from **30.7%** to an audited **22.0%**, and its luck rate is
**28.1%** (95% CI 22.0–35.6%). A manual review of 50 of these flagged queries found **46%** (23/50) to be
truly wrong; the rest fail only because a perturbation broke a real-world data invariant. That puts the
share of EX-correct queries that are actually wrong at roughly **14%**. The model ranking does not change.

![Case explorer](docs/case_explorer.gif)
<!-- /RESULTS:HEADLINE -->

**Website:** [kartik1pandey.github.io/right-by-luck](https://kartik1pandey.github.io/right-by-luck/) (findings, case files and an in-browser audit playground; source in `site/`, see [Website](#website)) · **Dashboard:** `dashboard/index.html` · **Spec:** [`CLAUDE.md`](CLAUDE.md)

## Why it matters

Text-to-SQL models are ranked by **execution accuracy (EX)**: a predicted query counts as correct
if it returns the same rows as the gold query *on one database*. A wrong query can return the right
rows by coincidence: a filter that happens not to remove anything, a join that happens to produce
the same rows, a `>` where `>=` was meant but no row sits on the boundary. The Domyn survey
*Reimagining Text-to-SQL* (Dave, Sarmah, Pasquali, 2026) names this as a known weakness of EX.
In finance, a query that is only correct on today's data is a real risk: it silently breaks
when the data changes.

This project measures how often that happens.

## Method

```
gold SQL ──┐                      ┌─ original DB ──────► EX (BIRD official: set of rows)
           ├─► execute on ───────►┤
pred SQL ──┘                      └─ K perturbed variants of the DB
                                       (shuffle · insert · delete · null · boundary)
                                              │
              audited-correct = same rows as gold on the original AND on every valid variant
              right by luck   = EX-correct but not audited-correct
```

**Dataset.** BIRD Mini-Dev, SQLite version: 500 questions over 11 databases. Questions come from
the canonical Hugging Face release (`birdsql/bird_mini_dev`), databases from the package linked in
the `bird-bench/mini_dev` README. Versions and checksums are in `results/meta.json`. Every gold
query was first executed on its database; queries that error, time out (>30 s) or return no rows
are dropped and logged (`results/e0_gold.json`). The finance subset is `financial` +
`debit_card_specializing`.

**Models.** Three open models served by NVIDIA NIM, zero-shot, one fixed prompt (schema DDL, 3
example rows per table, the evidence hint and the question), temperature 0, max 512 output
tokens, reasoning switched off (`enable_thinking=false`). Model IDs are pinned in `config.yaml`;
every response is cached in `cache/generations/`.

**Perturbed variants.** For each database, variants are generated with fixed seeds by
`src/perturb.py`:

| Type | What it does |
|---|---|
| `shuffle` | shuffle values within non-key columns (each column with probability 0.5) |
| `insert` | add 10–20% synthetic rows sampled column-by-column, FK values sampled from parent rows |
| `delete` | remove 20% of rows (only rows no child row references, so FKs stay valid) |
| `null` | set 5–10% of values in nullable non-key columns to NULL |
| `boundary` | insert rows whose values equal, and sit just next to, each literal in the gold SQL (Zhong et al., 2020) |

Every variant must keep primary keys unique, foreign keys valid (declared FKs and FKs inferred
from gold-query joins), NOT NULL columns non-null, and value types and DDL unchanged. Each
variant is checked at build time, and the checks are also pytest tests (`tests/test_integrity.py`).
A variant counts for a question only if the gold query returns at least one row on it.

*Implementation note.* Variants are stored as overlays: a small SQLite file with the perturbed
tables, opened as `main` with the untouched original attached read-only, so unqualified table
names resolve to the perturbed copy. Variants are rebuilt deterministically from their seed,
evaluated and deleted; results are cached in `cache/variant_results/`.

**Metrics.** EX (set equality), Strict EX (multiset, order-sensitive when the gold query has
`ORDER BY`), EM (sqlglot-normalised exact match), audited accuracy, inflation (EX − audited) and
luck rate (right-by-luck / EX-correct). 95% bootstrap CIs over questions (1,000 resamples), an
exact McNemar test of EX vs audited per model, and paired bootstrap tests for model differences.

**Validating the auditor.** (1) gold vs gold must give 0% luck; (2) 30 hand-written equivalent
rewrites of gold queries (`controls/rewrites.jsonl`) must all be accepted; (3) mutation testing:
gold queries mutated with sqlglot (drop a predicate, flip `>`/`>=`, swap an aggregate, drop
`DISTINCT`, INNER→LEFT JOIN, change a literal), keeping only mutants that are still EX-correct on
the original database, which are known lucky queries; (4) a manual check of right-by-luck cases.

<!-- RESULTS:BODY -->
## Results

All numbers below are read from `results/`; file names are given with each table. 499 of 500 gold
queries were kept (q40 timed out at 30 s; `results/e0_gold.json`). Questions have on average 4.77 valid
variants out of K = 5. The 14 questions with fewer than 3 valid variants are flagged, and excluding them
changes no conclusion (`results/variants_summary.json`, `e2_main.csv`, subset `excl_low_variant`). All
385 variants passed every integrity check.

### Main result (RQ1, RQ2): `results/e2_main.csv`, `results/e2_pairwise.csv`

| Model (NIM ID) | EX | Strict EX | EM | Audited | Inflation | Luck rate | McNemar p |
|---|---|---|---|---|---|---|---|
| small (`nvidia/nemotron-3.5-lightning-30b-a3b`) | 6.8% [4.8, 9.0] | 6.2% | 0.0% | 5.2% [3.4, 7.2] | 1.6 pp [0.6, 2.8] | 23.5% [9.7, 38.2] (8/34) | 0.008 |
| mid (`poolside/laguna-xs-2.1`) | 15.4% [12.2, 18.6] | 14.4% | 0.2% | 9.2% [6.6, 11.8] | 6.2 pp [4.2, 8.6] | 40.3% [30.0, 52.0] (31/77) | <0.001 |
| large (`nvidia/nemotron-3.5-super-vl-120b-a12b`) | 30.7% [26.7, 34.7] | 29.5% | 0.2% | 22.0% [18.4, 25.5] | 8.6 pp [6.4, 11.2] | 28.1% [22.0, 35.6] (43/153) | <0.001 |

95% bootstrap CIs in brackets (1,000 resamples over questions). EX overstates audited accuracy for every
model (exact McNemar test). **Rankings do not change**: large > mid > small under both EX and audited
accuracy, and every pairwise difference stays significant under audited accuracy (paired bootstrap; the
smallest is mid − small: +4.0 pp [1.4, 6.6]). The mid-size model is the most inflated: 40% of its
EX-correct queries are rejected by the audit, which narrows its gap to the small model from 8.6 pp to 4.0 pp.

### How much of the luck is real? (manual check): `results/e6_controls.json`, `controls/human_check.csv`

50 right-by-luck cases were drawn at random (seed 0) from the three models and judged by reading the
question, both queries and the diverging rows. **23 of 50 (46%, CI 32–60%) are truly wrong**: a dropped
condition stated in the question, slowest vs fastest, counting the wrong rows, the client's district
instead of the account's branch. The other 27 are **false alarms**: the prediction is right on real data,
but a perturbation broke an invariant it relies on. Examples: shuffling an alternate key
(`team_fifa_api_id`), the symmetric storage of `connected` bonds, the consistency between a precomputed
percentage column and its inputs, or NULLs that make `AVG` differ from gold's `SUM/COUNT`.
*These labels were made by the AI assistant that built the pipeline, not by an independent human
annotator; treat them as a first pass.*

So the audit's luck rate is an **upper bound**. Multiplying the pooled luck rate by this precision gives
about **14.3%** of EX-correct queries that are actually wrong (`results/headline.json`; a point estimate
without a CI).

### Where it happens (RQ3): `results/e3_breakdown.csv`, `results/e7_taxonomy.csv`

- **Finance subset** (`financial` + `debit_card_specializing`, 60 questions): very few EX-correct
  queries (2, 4 and 11 per model) and 1 luck case per model, so no finance-specific conclusion can be
  drawn. The large model's finance luck rate is 9.1% (1/11, CI 0–27.8%).
- **Difficulty**: 459 of 499 questions are labelled `challenging` in this release, so the
  simple/moderate groups (8 and 32 questions) are too small to compare.
- **Error types**: the automatic AST-diff labeller assigns 63–81% of luck cases to `wrong_join`. **Do
  not trust that split.** On the 50 manually reviewed cases, its primary label matched the manual one
  only 40% of the time (`results/e7_manual_check.json`); it calls any structural difference (a CTE or
  subquery instead of a join) a join error. Manual labels for the 50 are spread across
  `wrong_join` 15, `wrong_aggregation` 8, `other` 8, `missing_predicate` 6, `wrong_column` 6,
  `extra_predicate` 3, `wrong_literal` 3 and `order_limit` 1. On mutants with a known bug the labeller
  agrees 99% (`e7_labeller_validation.json`), so it is reliable for single edits but not for real model output.

### How many variants, which perturbation (RQ4): `results/e4_k.csv`, `results/e5_types.csv`

| Luck rate at K = | 1 | 3 | 5 | 10 |
|---|---|---|---|---|
| small | 23.5% | 23.5% | 23.5% | 23.5% |
| mid | 29.9% | 37.7% | 40.3% | 41.6% |
| large | 21.6% | 26.8% | 28.1% | 30.7% |
| mutants (control) | 15.0% | 21.2% | 24.4% | 27.5% |

Most catches happen by K = 3–5, but the curves have not flattened at K = 10. One variant type alone
catches far less than all five combined: for the large model, shuffle 16.3%, null 16.3%, insert 15.7%,
delete 9.2%, boundary 7.2%, all combined 28.1%. Shuffle is the strongest single type for every source (tied with null for the large model).
It is also the main source of the false alarms above.

### Auditor validation (controls): `results/e6_controls.json`

| Control | Result |
|---|---|
| Gold vs gold (499 questions) | 0.0% luck rate (target 0%) |
| 30 hand-written equivalent rewrites | 0 / 30 false alarms (target 0%) |
| Manual check of 50 flagged model cases | 46% truly wrong (assistant-labelled, see above) |

Mutation testing on gold queries: 1,221 of 3,138 mutants are still EX-correct on the original database.

| Mutation | EX-correct mutants | caught by EX | Strict EX | Audit |
|---|---|---|---|---|
| drop predicate | 223 | 0% | 0.0% | 54.3% |
| change aggregation | 12 | 0% | 0.0% | 50.0% |
| change literal | 216 | 0% | 0.5% | 38.9% |
| flip comparison | 180 | 0% | 0.6% | 30.0% |
| remove DISTINCT | 92 | 0% | 15.2% | 25.0% |
| INNER → LEFT JOIN | 498 | 0% | 0.0% | 2.0% |
| **all** | **1,221** | **0%** | **1.3%** | **24.4%** |

The audit catches far more than Strict EX. Not every mutant is truly wrong: INNER→LEFT on a foreign key
with no orphans, or a dropped predicate that is implied by another, are genuinely equivalent. So these
rates are lower bounds on sensitivity, not misses.

### Semantic layer (RQ5, extension): `results/e8_semantic.csv`

| Model | EX gain | Audited gain | Audited gain − EX gain |
|---|---|---|---|
| small | +4.4 pp [2.2, 6.6] | +3.0 pp [1.2, 4.8] | −1.4 pp [−2.8, 0.0] |
| mid | +5.6 pp [2.0, 9.0] | +4.6 pp [1.8, 7.4] | −1.0 pp [−3.2, 1.2] |
| large | +3.6 pp [−0.2, 7.0] (n.s.) | +1.0 pp [−2.0, 3.8] (n.s.) | −2.6 pp [−5.2, −0.2] |

Adding column descriptions helps the small and mid models under both metrics, but in every case EX
overstates the gain. For the large model the EX gain is borderline and the audited gain is
indistinguishable from zero.
<!-- /RESULTS:BODY -->

## Limitations

- SQLite only; three models; Mini-Dev is small (500 questions), so per-database numbers have wide CIs.
- NIM offered no working ~8B or dense ~70B chat model when the models were pinned, so the three
  models differ in active parameters (3B / code model / 12B) rather than following the planned
  8B / 30B / 70B spread.
- Reasoning was switched off to fit the 512-token budget; with reasoning on the models may score higher.
- The endpoint is not fully deterministic at temperature 0; results are reproducible from the
  cached responses, not by re-querying.
- **The audit over-flags.** In the manual check, 54% of flagged queries were right on real data and
  failed only because a perturbation broke an implicit invariant: alternate keys, symmetric tables,
  derived columns, case conventions. The luck rates above are upper bounds. Protecting more columns (all
  unique or ID-like columns, derived columns) would raise precision at some cost in sensitivity.
- The 50-case manual check and the manual taxonomy labels were done by the AI assistant that built the
  pipeline, not by an independent human; an independent re-label of `controls/human_check.csv` is needed
  before relying on the 46% figure.
- Perturbations cannot reveal every bug. A mutant that is truly equivalent on every valid database
  (e.g. INNER→LEFT JOIN on a foreign key with no orphans) is, correctly, never caught.
- Variants keep declared and join-inferred foreign keys valid; a query whose correctness depends
  on undeclared constraints may be judged differently.
- BIRD gold queries contain known annotation errors; the Hugging Face release used here includes
  the maintainers' corrections, and its difficulty labels are heavily skewed toward `challenging`.

## Reproduce

```bash
uv venv --python 3.12 .venv && uv pip install -r requirements.txt
# data: questions from HF birdsql/bird_mini_dev, databases into data/raw/dev_databases/
python src/e0_gold.py                       # E0 gold sanity check
python src/mutants.py                       # E6 mutants (no API calls)
python src/generate.py                      # E1 (needs NVIDIA_API_KEY; cached responses are reused)
python src/generate.py --prompt semantic    # E8
python src/variants_run.py --workers 2      # build variants, run all candidates, integrity log
                                            # (add --work-dir <dir> to build temporary overlays elsewhere)
python src/analyze.py                       # results/: E2–E8 (reads controls/human_check.csv)
python src/export_dashboard.py              # dashboard/data.json
pytest                                      # 34 tests
python -m http.server -d dashboard          # view the dashboard at http://localhost:8000
```

With the committed `cache/`, every step after E0 reproduces `results/` without API calls.

## Website

`site/` is a static website (plain HTML, CSS and JavaScript, no build step) that presents the results
and lets visitors run the audit themselves. The playground runs SQLite in the browser (sql.js) on six
databases: financial, debit_card_specializing, toxicology, superhero, student_club and
california_schools. Each audit copy ships only its perturbed tables and attaches the original as
`orig`, exactly like `perturb.open_variant`.

```bash
python src/analyze.py && python src/export_dashboard.py      # results/ -> dashboard/data.json
python src/export_site.py --work-dir C:/rbl_site_work        # site/data/: results, questions, databases
python -m http.server -d site 8000                           # preview at http://localhost:8000
```

`export_site.py` re-runs the audit on the exact files it ships and checks the per-database
EX-correct and right-by-luck counts against `results/e3_breakdown.csv` before writing anything. It is
resumable with `--db <name>`. For a query that timed out (>30 s) in the study's own run, the site keeps
the study's verdict, because such a query can finish in time on a quieter machine.

**Deploy** (the site is about 180 MB, mostly the gzipped databases; the largest file is 21 MB):

| Host | How |
|---|---|
| GitHub Pages | Push the repo, then Settings → Pages → Source: *GitHub Actions*. `.github/workflows/pages.yml` publishes `site/` on every push to `main`. Link: `https://<user>.github.io/<repo>/` |
| Netlify | New site from Git; `netlify.toml` sets the publish folder to `site`. Or drag the `site/` folder onto app.netlify.com/drop. |
| Vercel | Import the repo; `vercel.json` sets the output folder to `site`. |
| Render | New Blueprint from the repo; `render.yaml` defines a static site from `site/`. |

After deploying, set `REPO_URL` in `site/assets/js/config.js` to show the "Code" button, and change
`og:image` in `site/index.html` to the full URL of `assets/img/og.png` so link previews show the image.

## References

- Dave, Sarmah, Pasquali (2026). *Reimagining Text-to-SQL.* arXiv:2611.00171.
- Li et al. (2023). *Can LLM Already Serve as A Database Interface? A BIg Bench for Large-Scale
  Database Grounded Text-to-SQLs (BIRD).* NeurIPS. arXiv:2305.03111.
- Zhong, Yu, Klein (2020). *Semantic Evaluation for Text-to-SQL with Distilled Test Suites.* EMNLP.
