# Scientific Reading Benchmark Specification & Evaluation Report Template

> **Honesty & Scope Notice**: Replace bracketed fields strictly from actual script outputs (`/app/work/bench_index.json`, `/app/output/eval_report.json`, `/app/work/integrity_audit.json`). Never invent model predictions, external leaderboard numbers, or PDF page numbers on non-PDF sources. Automated rule-based scores and structural integrity checks are **not** official DSH scores and do **not** replace independent human semantic validation.

## 1. Case & Benchmark Specification

- **Case ID**: `<case_id>`
- **Dataset Version**: `<dataset_version>` (SHA-256: `<items_sha256>`)
- **Evaluation Status**: `<executed | [NOT_EXECUTED]>`
- **Bootstrap Resamples / Seed**: `<2000> / <42>`

### Source Corpus Inventory

| Source ID | Path | Format | Native Pages | Passages | Tables | SHA-256 (prefix) | Status |
|---|---|---|---:|---:|---:|---|---|
| `<source_id>` | `<rel_path>` | `<format>` | `<true/false>` | `<n>` | `<m>` | `<sha256[:12]>` | `<status>` |

## 2. Benchmark Stratification & Quality Gates

- **Total Items**: `<N>` (Answerable: `<N_ans>`, Unanswerable Traps: `<N_unans>` [`<pct>%`])
- **Task-Type Distribution**: `factoid: <n>`, `table_numeric: <n>`, `multi_hop: <n>`, `formula_reasoning: <n>`, `conflict_detection: <n>`, `unanswerable_abstention: <n>`
- **Difficulty Tiers**: `easy: <n>`, `medium: <n>`, `hard: <n>`
- **Independent Integrity Audit (`bench_integrity_verify.py`)**: `<PASS | PASS_WITH_WARNINGS | FAIL>` (Errors: `<0>`, Warnings: `<0>`)

## 3. System-vs-Baseline Scorecard (0/1/2 Rubric + 95% Bootstrap CIs)

*(If no candidate predictions exist in `/input/`, state `Status: [NOT_EXECUTED]` and omit synthetic rows.)*

| System | N | Rubric Norm (95% CI) | Strict Acc=2 (95% CI) | Token F1 (Ans) | Numeric Acc | Citation F1 (95% CI) | Abstention Acc | FAR (Unans) | Score 0/1/2 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `<baseline>` | `<n>` | `<m> [lo, hi]` | `<m> [lo, hi]` | `<m>` | `<m>` | `<m> [lo, hi]` | `<m>` | `<m>` | `<0>/<1>/<2>` |
| `<system_b>` | `<n>` | `<m> [lo, hi]` | `<m> [lo, hi]` | `<m>` | `<m>` | `<m> [lo, hi]` | `<m>` | `<m>` | `<0>/<1>/<2>` |

### Stratified Breakdown by Task Type

| Task Type | Count | `<baseline>` Rubric Norm | `<system_b>` Rubric Norm | `<system_b>` Citation F1 |
|---|---:|---:|---:|---:|
| `factoid` | `<n>` | `<m>` | `<m>` | `<m>` |
| `table_numeric` | `<n>` | `<m>` | `<m>` | `<m>` |
| `multi_hop` | `<n>` | `<m>` | `<m>` | `<m>` |
| `formula_reasoning` | `<n>` | `<m>` | `<m>` | `<m>` |
| `conflict_detection` | `<n>` | `<m>` | `<m>` | `<m>` |
| `unanswerable_abstention` | `<n>` | `<m>` | `<m>` | `<m>` |

## 4. Paired Statistical Significance (vs Baseline)

| Comparison | N | Delta Rubric Norm (95% CI) | Delta Citation F1 | McNemar (b / c) | Exact McNemar p | Paired Permutation p |
|---|---:|---:|---:|---|---:|---:|
| `<system_b>` vs `<baseline>` | `<n>` | `<+d [lo, hi]>` | `<+d>` | `<b> / <c>` | `<p>` | `<p>` |

## 5. Inter-Annotator Agreement & Human Review Queue

- **Human vs Human Cohen's κ**: unweighted=`<k>`, linear=`<kl>`, quadratic=`<kq>`, exact=`<po>` (N=`<n>`)
- **Automated Grader vs Human Cohen's κ**: unweighted=`<k>`, linear=`<kl>`, quadratic=`<kq>`, exact=`<po>` (N=`<n>`)
- **Items Flagged for Human Semantic Adjudication**: `<list of item_ids or None>`

## 6. Granular Error-Bucket Breakdown & Failure-to-Regression Plan

| Error Bucket | `<baseline>` Count | `<system_b>` Count | Example Failure ID | Next-Version Targeted Regression Action |
|---|---:|---:|---|---|
| `FALSE_ANSWER_ON_UNANSWERABLE` | `<n>` | `<n>` | `<FAIL-...>` | Add absent-attribute contrast trap item |
| `UNGROUNDED_EVIDENCE` | `<n>` | `<n>` | `<FAIL-...>` | Add verbatim locator-binding regression check |
| `NUMERIC_OR_UNIT_ERROR` | `<n>` | `<n>` | `<FAIL-...>` | Add SI unit-conversion table extraction item |
| `PARTIAL_MULTI_HOP` | `<n>` | `<n>` | `<FAIL-...>` | Add explicit multi-span bridge item |

## 7. Version Diff & Historical Comparability

- **Comparison**: `<prev_version>` -> `<curr_version>`
- **Comparable (Hash-Identical) Items**: `<k>/<N>` (`<comparable_item_ids>`)
- **Invalidated / Re-Evaluated Items**: `<modified_item_ids>`, `<removed_item_ids>`, `<added_item_ids>`
- **Incremental Re-Scoring Log**: Reused `<r>` cached item grades; recomputed `<c>` affected item grades.

## 8. Contamination, Leakage & Limitation Statement

- **Duplicate / Leakage Audit**: Duplicate IDs=`<0>`, Duplicate/Near-Duplicate Questions=`<0>`, Split Overlap=`<0>`, Answer-in-Question Leakage=`<0>`.
- **Locator Honesty**: `<Confirm native PDF pages vs paragraph/table locators>`.
- **Known Limitations**:
  1. Small-sample statistical power caveats (`[SMALL_SAMPLE_CI_UNSTABLE]` when N < 5).
  2. Lexical/unit rule grading may underestimate valid non-exact paraphrases (mitigated via `accepted_aliases` and `dispute_flag` human adjudication queue).
  3. Technical synthetic integrity checks verify grounding and arithmetic consistency, not independent semantic gold judgment or official DSH scores.
