# CLAUDE.md — Right by Luck: Auditing Execution Accuracy in Text-to-SQL

This file is the complete spec for the project. Read it fully before writing code.
Build in the order given in "Build plan". Never invent results: every number in the
README, dashboard or emails must come from files in `results/`.

---

## 1. Goal

Text-to-SQL models are ranked by **execution accuracy (EX)**: a predicted query counts as
correct if it returns the same rows as the gold query on one database. A wrong query can
return the right rows by coincidence (a filter that happens not to matter, a join that
happens to give the same rows). The Domyn survey *Reimagining Text-to-SQL* (Dave, Sarmah,
Pasquali, 2026, arXiv 2611.00171) names this as a known weakness of EX.

**Research questions**
1. RQ1: What fraction of EX-correct predictions are actually wrong ("right by luck")?
2. RQ2: Does correcting for this change model rankings?
3. RQ3: Where does it happen: which difficulty levels, which databases (especially the
   finance databases), which error types?
4. RQ4: How many database variants are enough to catch it, and which kind of perturbation
   catches the most?
5. RQ5 (extension): Does giving the model a semantic layer (column descriptions) improve
   audited accuracy, and does it improve it more or less than EX suggests?

**Deliverables**
- A public GitHub repo `right-by-luck` with code, cached model outputs and results.
- A static dashboard (single HTML page, hostable on GitHub Pages).
- A README with the headline result, a 30-second GIF of the case explorer, and method.
- Optional: a live demo (Streamlit, Hugging Face Spaces).

---

## 2. Dataset

**Primary: BIRD Mini-Dev (SQLite version)**
- Source: GitHub repo `bird-bench/mini_dev`. Follow its README for the data download link
  (the databases are distributed as a zip, not stored in git).
- 500 question/SQL pairs over 11 SQLite databases.
- Fields used: `question_id`, `db_id`, `question`, `evidence` (external knowledge hint),
  `SQL` (gold), `difficulty` (`simple` / `moderate` / `challenging`).
- Each database folder also has `database_description/*.csv` with column descriptions.
  These are used only in the RQ5 extension.
- **Finance subset:** `financial` and `debit_card_specializing`. Report every metric for
  this subset separately, because Domyn works on financial services.

**Optional scale-up:** full BIRD dev set (1,534 questions, same 11 databases) once the
pipeline works on Mini-Dev.

**Data hygiene**
- Never modify the original databases. Work on copies in `data/variants/`.
- Record the dataset version (commit hash of `mini_dev`, zip checksum) in `results/meta.json`.
- Before anything else, execute every gold query on its database. Drop and log any gold
  query that errors, times out (>30 s) or returns zero rows. Report how many were dropped.

---

## 3. Models

Use 3 open models of different sizes so ranking changes are meaningful.

- Provider: NVIDIA NIM (OpenAI-compatible API, base URL `https://integrate.api.nvidia.com/v1`,
  key in env var `NVIDIA_API_KEY`). Model IDs change, so first call the `/v1/models`
  endpoint, pick one small (~7–8B), one mid-size (~30B, ideally a code model) and one large
  (~70B) instruct model, and pin the exact IDs in `config.yaml`.
- Fallbacks if credits run out: another OpenAI-compatible provider, or a local model via
  Ollama. Keep the provider behind one `llm_client.py` interface.
- Decoding: temperature 0, max 512 output tokens, fixed seed where supported.
- **Cache every response** to `cache/generations/{model}.jsonl` keyed by `question_id`.
  Re-runs must never re-call the API for a cached item.
- Log tokens and wall time per call; report total cost/time in `results/meta.json`.

Budget: 500 questions × 3 models = 1,500 calls (+1,500 for the RQ5 extension).

---

## 4. Prompt (baseline generation)

Same zero-shot prompt for every model:

```
You are an expert SQLite developer.
Database schema:
{CREATE TABLE statements for all tables in db_id}
{for each table: 3 example rows}

External knowledge: {evidence}
Question: {question}

Return only one SQLite query in a ```sql code block.
```

- Extract the SQL from the first ```sql block; if none, take the whole reply.
- If extraction fails or the query errors, it counts as wrong under every metric.
- RQ5 variant: append column descriptions from `database_description/*.csv` under each
  table ("semantic layer" prompt). Everything else identical.

---

## 5. Execution

`executor.py`:
- Open SQLite in read-only mode (`file:...?mode=ro`, `uri=True`).
- 30-second timeout using `set_progress_handler`; timeout = wrong.
- Return rows as a list of tuples. Normalise floats to 6 decimal places and convert
  everything to comparable types before comparing.
- Unit-test the timeout and the read-only guarantee.

---

## 6. Perturbed database variants (the audit)

For each database, generate K variants (default K = 5, seeds 0..K-1). Each variant is
produced by one or more of these perturbations:

| Type | What it does | What it catches |
|---|---|---|
| `shuffle` | Shuffle values within a column (non-key columns only) | Coincidental value matches |
| `insert` | Add 10–20% synthetic rows sampled from each column's value distribution | Missing filters, wrong joins |
| `delete` | Remove a random 20% of rows | Over-broad joins, LIMIT tricks |
| `null` | Set 5–10% of values in nullable columns to NULL | NULL handling bugs |
| `boundary` | Extract literals from the gold SQL (numbers, dates, strings); insert rows with values equal to and just next to each literal | Off-by-one comparisons (`>` vs `>=`), wrong literals |

`boundary` follows the "neighbour database" idea from Zhong, Yu and Klein (2020),
*Semantic Evaluation for Text-to-SQL with Distilled Test Suites*. Cite it.

**Integrity rules (must hold for every variant)**
- Primary keys stay unique; foreign keys point to existing parent rows (sample FK values
  from the parent table); NOT NULL columns are never set to NULL; column types are kept.
- Write each rule as a pytest test that runs over every generated variant.

**Variant validity filter (per question)**
- Keep a variant for a question only if the gold query runs without error and returns
  at least one row on it.
- Report the average number of valid variants per question. If a question has fewer than
  3 valid variants, flag it and report results with and without such questions.

**Audit rule**
- A prediction is **audited-correct** only if its result matches the gold result on the
  original database **and** on every valid variant.
- A prediction is **right by luck** if it is EX-correct but not audited-correct.

---

## 7. Metrics

All metrics are reported per model, overall, per difficulty, per database and for the
finance subset.

| Metric | Definition |
|---|---|
| EX (BIRD official) | Set of predicted rows == set of gold rows on the original DB. This is the baseline. |
| Strict EX | Multiset comparison (duplicates count); also order-sensitive when the gold query has ORDER BY |
| EM | Exact match after normalising both queries with `sqlglot` (lower bound, for reference) |
| Audited accuracy (TSA) | Correct on original + all valid variants |
| Inflation | EX − Audited accuracy (percentage points) |
| Luck rate (FPR) | (# EX-correct but not audited-correct) / (# EX-correct) |

**Statistics (do not skip; this is the "evaluation rigor" part)**
- 95% bootstrap confidence intervals (1,000 resamples over questions) for every accuracy
  and for the luck rate.
- McNemar test between EX and audited judgments for each model.
- Ranking change: report each model's rank under EX and under audited accuracy, plus
  whether the pairwise difference is significant (paired bootstrap on the difference).
- With only 3 models, do not claim a general "rankings change" result from Kendall's tau;
  report the specific pairwise swaps and their confidence intervals.

---

## 8. Validating the auditor itself (controls)

The audit must be shown to be correct before its results are trusted.

1. **Gold vs gold:** auditing gold against itself must give 0% luck rate. Unit test.
2. **False-alarm check:** hand-write 30 semantically equivalent rewrites of gold queries
   (aliases, reordered conditions, JOIN ↔ subquery, `IN` ↔ `EXISTS`). The audit must
   accept all of them. Report the false-alarm rate.
3. **Mutation testing (sensitivity):** automatically mutate gold queries with `sqlglot`:
   - drop one WHERE predicate
   - `>` ↔ `>=`, `<` ↔ `<=`
   - change aggregation (`COUNT` ↔ `SUM`, `AVG` ↔ `SUM`)
   - remove DISTINCT
   - change INNER JOIN to LEFT JOIN
   - change a literal value

   Keep mutants that are EX-correct on the original DB (these are known lucky queries).
   Report the % of them caught by EX (0% by construction), Strict EX and the audit.
   This is the main **baseline comparison** for the auditor.
4. **Human check:** manually inspect 50 random right-by-luck cases from real model outputs
   and label each as truly wrong or not. Report precision of the audit.

---

## 9. Error taxonomy for right-by-luck cases

Label every right-by-luck case automatically using a `sqlglot` AST diff between predicted
and gold SQL, then manually verify 50 of them.

Categories: `missing_predicate`, `extra_predicate`, `wrong_comparison_operator`,
`wrong_join`, `wrong_aggregation`, `missing_distinct`, `order_limit`, `wrong_column`,
`wrong_literal`, `other`.

Report the distribution per model and the agreement between automatic and manual labels.

---

## 10. Experiments

| ID | Experiment | Output |
|---|---|---|
| E0 | Gold sanity check (errors, empty results, dropped questions) | `results/e0_gold.json` |
| E1 | Generate SQL with 3 models (baseline prompt) | `cache/generations/` |
| E2 | EX, Strict EX, EM, Audited accuracy, luck rate with CIs | `results/e2_main.csv` |
| E3 | Breakdown by difficulty, database, finance subset | `results/e3_breakdown.csv` |
| E4 | K ablation: luck rate for K = 1, 3, 5, 10 | `results/e4_k.csv` |
| E5 | Perturbation-type ablation: each type alone, then all | `results/e5_types.csv` |
| E6 | Auditor controls (gold vs gold, rewrites, mutants, human check) | `results/e6_controls.json` |
| E7 | Error taxonomy | `results/e7_taxonomy.csv` |
| E8 (ext.) | Semantic-layer prompt vs baseline prompt: EX gain vs audited gain | `results/e8_semantic.csv` |

---

## 11. Dashboard (`dashboard/index.html`)

A single static HTML page reading `dashboard/data.json` (exported from `results/`).
Use Plotly.js from a CDN. Must work on GitHub Pages and on a phone.

Views:
1. **Headline:** one sentence with the main result and three numbers (best model's EX,
   audited accuracy, luck rate).
2. **EX vs audited accuracy:** grouped bar chart per model with CI error bars. The gap is
   the inflation.
3. **Leaderboard shift:** slope chart from EX rank to audited rank.
4. **Inflation by difficulty and database:** bar chart, finance databases highlighted.
5. **How many variants are enough:** line chart of luck rate vs K (E4).
6. **Which perturbation catches most:** bar chart (E5).
7. **Why queries passed by luck:** stacked bar of error categories per model (E7).
8. **Auditor validation:** small table of E6 (false-alarm rate, mutant catch rate).
9. **Case explorer (showpiece):** dropdown of right-by-luck cases. For the selected case:
   question and evidence; gold vs predicted SQL side by side with the differing tokens
   highlighted; result on the original DB (match, EX says correct); result on the first
   variant where they diverge (mismatch, audit says wrong), with the rows that differ
   highlighted.

**Optional live demo (`app/streamlit_app.py`):** user types a question for a chosen
database, a model writes SQL, the app runs the audit and shows a **Verified** or
**Fragile** badge with the diverging variant.

---

## 12. Repository layout

```
right-by-luck/
  CLAUDE.md
  README.md
  config.yaml            # model IDs, K, seeds, paths, timeouts
  requirements.txt       # sqlglot, pandas, numpy, scipy, openai, pyyaml, tqdm, pytest
  src/
    data.py              # load Mini-Dev, schemas, sample rows, descriptions
    llm_client.py        # provider wrapper + cache
    generate.py          # E1
    executor.py          # read-only execution with timeout
    perturb.py           # variant generation + integrity checks
    audit.py             # EX, Strict EX, EM, audited accuracy
    mutants.py           # sqlglot mutations (E6)
    taxonomy.py          # AST-diff labelling (E7)
    stats.py             # bootstrap CIs, McNemar, paired tests
    export_dashboard.py  # results/ -> dashboard/data.json
  tests/                 # pytest: executor, integrity, gold-vs-gold, rewrites
  cache/generations/
  data/                  # raw (gitignored) + variants (gitignored)
  results/
  dashboard/index.html
  app/streamlit_app.py   # optional
```

---

## 13. Build plan (in order)

1. **Setup:** repo, `config.yaml`, download Mini-Dev, run E0. Stop and report if more than
   5% of gold queries are dropped.
2. **Executor + tests.**
3. **Perturbation + integrity tests.** Run gold-vs-gold (must be 0%) before going further.
4. **Mutation testing (E6 part 3)** on gold queries only. This validates the auditor
   without spending any API credits.
5. **Generation (E1)** for 3 models with caching. Spot-check 10 outputs per model by hand.
6. **Main audit (E2, E3)** with bootstrap CIs.
7. **Ablations (E4, E5)** and **taxonomy (E7)**, including the 50-case manual checks.
8. **Dashboard**, then README with GIF.
9. **Extension (E8)** if time allows.

Timeline: about 4–5 days (setup + auditor day 1–2, generation + main results day 3,
ablations + dashboard day 4, README + polish day 5).

---

## 14. Testing checklist (all must pass before results go in the README)

- [ ] `pytest` passes: executor timeout, read-only, PK/FK/NOT NULL integrity on every variant
- [ ] Gold vs gold luck rate = 0%
- [ ] False-alarm rate on 30 equivalent rewrites reported (target 0%)
- [ ] Mutant catch rate reported for EX, Strict EX and audit
- [ ] Every number in README and dashboard traced to a file in `results/`
- [ ] Re-running the full pipeline from cache reproduces `results/` exactly
- [ ] Dropped questions and low-variant questions reported, not hidden

---

## 15. README structure

1. One-line result (with real numbers) + dashboard link + GIF of case explorer
2. Why it matters (EX can reward luck; in finance a lucky query is a real risk)
3. Method (dataset, models, perturbations, audit rule) with a small diagram
4. Results table (EX, Strict EX, Audited, luck rate with CIs)
5. Auditor validation (controls)
6. Limitations (SQLite only, 3 models, perturbations may not cover every bug,
   Mini-Dev size, known BIRD annotation errors)
7. How to reproduce
8. References: Domyn survey (arXiv 2611.00171), BIRD, Zhong et al. 2020

---

## 16. Email line (fill only with real results)

> To explore the evaluation point in your survey, I built a small audit on BIRD Mini-Dev:
> re-running execution-correct predictions from [3 models] on [K] perturbed copies of each
> database showed that [X]% of "correct" queries were actually wrong[, and the ranking
> between A and B changed]. Dashboard: [link] · Code: [link]