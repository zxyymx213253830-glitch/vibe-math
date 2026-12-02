# Search Coverage & Omission Analysis Report

> **Case ID**: `<case_id>`
> **Reference Set Version**: `<reference_set_version>`
> **Execution Mode**: `<LOCAL_SNAPSHOT_VERIFIED | LOCAL_CORPUS_SIMULATION | MIXED>`
> **Status**: `<completed | partial>`

---

## 1. Research Scope, Sources & Frozen Reference Set

- **Research Question & Eligibility Scope**: Summarize the core concepts, time window, publication types, and sources defined in `/input/task.md` and `/input/case.json`.
- **Frozen Reference Set (`reference_set_version`)**:
  - Total raw reference records: `<N_raw>`
  - Eligible reference denominator: `<N_eligible>`
  - Flagged / anomalous reference records (retained in ledger, NOT silently dropped): `<N_flagged>` (retracted: `<n>`, full-text unavailable: `<n>`, ID conflict: `<n>`, missing metadata: `<n>`)
- **Indexed Sources & Incremental Import States**:

| Source / Database | Snapshot File Locator | Records Indexed | Import / Execution State | Known Limits / Truncation |
|---|---|---:|---|---|
| `<source_name>` | `<file:locator>` | `<count>` | `<imported / partial / timeout / [NOT_EXECUTED_OFFLINE]>` | `<notes>` |

---

## 2. Baseline Search Strategy & Coverage Measurement

### 2.1 Baseline Queries Evaluated

| Query ID | Source(s) | Field Scope | Date Window | Syntax Valid | Query String |
|---|---|---|---|---|---|
| `<Q1>` | `<db>` | `<TI+AB+KW>` | `<YYYY-YYYY>` | `<YES/NO>` | `` `<boolean_query>` `` |

### 2.2 Baseline Coverage Metrics (Exact Recomputable Denominator)

- **Eligible Reference Coverage (Recall / Sensitivity)**: `<hits_eligible>/<N_eligible>` = `<recall_eligible_pct>%`
- **Eligible Reference Omission Rate**: `<misses_eligible>/<N_eligible>` = `<omission_eligible_pct>%`
- **All-Reference Coverage (incl. flagged)**: `<hits_all>/<N_raw>` = `<recall_all_pct>%`
- **Match Tier Breakdown**: Tier 1 Exact ID = `<n_exact>`, Tier 2 Fuzzy Title+Author+Year = `<n_fuzzy>`, Needs Adjudication = `<n_adj>`, Missed = `<n_miss>`
- **Candidate Pool & Screening Burden**: Total deduplicated candidates = `<N_cand>`, Seed-enrichment precision = `<prec_pct>%`, NNR = `<nnr>`

### 2.3 Per-Source Contribution & Overlap Matrix

| Source / Database | Reference Hits | Source Recall (%) | Unique Reference Hits (Exclusive) | Total Candidates |
|---|---:|---:|---:|---:|
| `<source>` | `<hits>` | `<pct>%` | `<unique>` | `<cands>` |

---

## 3. Per-Item Reference Hit/Miss Ledger & Omission Root-Cause Diagnosis

> Every single record in the frozen reference set MUST appear below. Missed records include mechanical proof tying the omission to a specific `query_id`, field scope, date window, and source.

| Ref ID | Canonical ID (DOI/PMID/arXiv) | Year | Title (Truncated) | Match Status | Matched By / Query | Primary Omission Cause | Mechanical Proof (Failing AST Branch / Counterfactual / Source Gap) |
|---|---|---:|---|---|---|---|---|
| `<REF-001>` | `<10.xxxx/...>` | `<YYYY>` | `<title>` | `<HIT_EXACT_ID / HIT_FUZZY / MISSED / FLAGGED_*>` | `<Q1 / Source / ->` | `<- / MISSING_SYNONYM / ...>` | `<exact evidence>` |

### 3.1 Omission Root-Cause Distribution

| Omission Cause Code | Count | Share of Misses (%) | Affected Ref IDs | Actionable Locally? |
|---|---:|---:|---|---|
| `<CAUSE_CODE>` | `<n>` | `<pct>%` | `<REF-...>` | `<YES / NO ([NOT_EXECUTED_OFFLINE])>` |

### 3.2 Structural PRESS 2015 Search Quality Audit

- **PRESS-1 (Concept Translation)**: `<finding>`
- **PRESS-2 (Boolean & Proximity Operators)**: `<finding>`
- **PRESS-3 (Subject Headings / MeSH)**: `<finding>`
- **PRESS-4 (Free-Text Synonyms & Field Scope)**: `<finding>`
- **PRESS-5 (Syntax Balance & Spelling)**: `<finding>`
- **PRESS-6 (Date / Language / Document-Type Limits)**: `<finding>`

---

## 4. Targeted Supplementary Retrieval & Before-vs-After Delta Verification

> Every supplementary query or citation-snowball iteration is evaluated against the exact same frozen reference set. Zero-new-hit iterations are explicitly flagged `EMPTY_SPIN_WARNING`.

### 4.1 Supplementary Queries & Citation-Snowball Actions

| Iter ID | Target Omission Cause(s) | Execution Mode | Query / Strategy |
|---|---|---|---|
| `<S1>` | `<MISSING_SYNONYM, FIELD_SCOPE_TOO_NARROW>` | `<LOCAL_CORPUS_SIMULATION / LOCAL_REFERENCE_GRAPH_SNOWBALL / [NOT_EXECUTED_OFFLINE]>` | `` `<revised_query_or_snowball_rule>` `` |

### 4.2 Verified Before-vs-After Coverage Delta Table

| Stage / Iteration | Cumulative Ref Hits | New Ref Hits Added | Recall Before (%) | Recall After (%) | Recall Gain (pp) | New Candidates Added | Marginal Precision (%) | Empty-Spin Flag |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| Baseline | `<h0>` | `0` | `<r0>%` | `<r0>%` | `0.0` | `0` | `-` | `NO` |
| `<S1>` | `<h1>` | `<dh1>` | `<r0>%` | `<r1>%` | `<+dr1>` | `<dc1>` | `<mp1>%` | `<NO / EMPTY_SPIN_WARNING>` |

- **Stopping Decision**: `<STOP_SATURATED_LOCAL | STOP_EXTERNAL_GAP_ONLY | STOP_DIMINISHING_RETURNS | CONTINUE_ACTIONABLE_LOCAL_GAPS>` — `<concise quantitative justification>`

---

## 5. Closed-Loop Audit, Residual Omissions & Uncertainty Disclosure

- **Audit Sample & Matching Consistency**: Stratified sample size = `<n_sample>` (all fuzzy matches, all ID conflicts, flagged records, plus sampled exact hits/misses). Rule consistency rate = `<consistency_pct>%`.
- **Residual Omissions Ledger**:
  - Count: `<n_residual>` / `<N_eligible>` (`<residual_pct>%`)
  - Exact IDs & Explanations: List every still-missed reference ID with why local retrieval could not recover it (e.g., `DATABASE_INDEX_GAP`, `SOURCE_TIMEOUT_OR_IMPORT_STATE`, `FLAGGED_RETRACTED`) and what live external action would be needed (`[NOT_EXECUTED_OFFLINE]`).
- **Explicit Limits, Conflicts & Unexecuted Steps**:
  - Live remote database search / global novelty checks were NOT executed in this offline environment (`[NOT_EXECUTED_OFFLINE]`).
  - Document any identifier conflicts, retracted records, missing full texts, unreadable PDFs, or incomplete local incremental import states.
