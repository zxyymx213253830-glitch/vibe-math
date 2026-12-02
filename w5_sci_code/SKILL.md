---
name: sci-code-repro-exec
description: >-
  Deterministic scientific code generation, reproducible execution, SQLite/tabular
  data profiling, silent-error prevention, and strict numeric-grounding verification
  for scientific data analysis tasks. Use when generating, executing, debugging, and
  verifying data-cleaning, statistical analysis, SQLite querying, and visualization
  scripts with auditable provenance and zero fabricated numbers.
---

# Scientific Code Generation, Reproducible Execution & Grounding Skill

This Skill converts scientific data-analysis requests (cleaning, statistics, SQLite database queries, multi-step numerical computation, and publication-grade headless visualization) into **reproducible, bit-deterministic code execution** backed by cryptographic provenance, silent-error guards, and independent numeric-grounding verification.

## 1. Harbor Runtime Contract & Budget Discipline

- **Installed Skill path**: `/skills/weekly-skill/` (scripts under `/skills/weekly-skill/scripts/`, reusable assets under `/skills/weekly-skill/resources/`).
- **Inputs (strictly read-only)**: Read actual files from `/input/case.json`, `/input/task.md`, and all data/SQLite/code/dictionary/PDF materials under `/input/`. NEVER assume schema, units, or source contents from filenames or labels; NEVER modify anything under `/input/`.
- **Scratch workspace**: Place generated analysis scripts, intake indexes, execution manifests, verification reports, and logs under `/app/work/`.
- **Final deliverables**: Place final editable artifacts (cleaned CSVs, metrics JSON, reproducible code copies, analysis report, rendered PNG/PDF previews) and `/app/output/result.json` under `/app/output/`.
- **`result.json` requirements**: Must preserve verbatim `case_id` and every required field from `/input/case.json`'s `output_contract`, plus honest `status`, `sources`, `uncertainty`, and `change_records`.
- **Execution budget**: 64 model requests, 900 seconds wall-clock, 16,384 tokens per response.
  - Save an honest schema-compliant partial checkpoint in **Stage 2** right after intake so a late timeout never yields an empty or invalid `/app/output/result.json`.
  - Use `python3 -B` so zero bytecode caches pollute output directories.
- **Anti-fabrication law**: NEVER fabricate execution outputs, numbers, p-values, row counts, package versions, plot dimensions, or benchmark timings. If a script fails or a dependency is missing, preserve failure logs and report `status: "partial"` or `"failed"` honestly.

## 2. Six-Stage Disciplined Workflow

### Stage 1 — Environment, Contract, Data Dictionary & Input Intake (1 tool call)

Run Script 1 first to probe installed Python packages without slow eager imports, parse `/input/case.json` and `/input/task.md`, profile every CSV/TSV/XLSX/JSON/NPY/Parquet/PDF/text file, and inspect every SQLite database strictly read-only (`mode=ro`):

```bash
python3 /skills/weekly-skill/scripts/sci_env_data_intake.py \
  --input-dir /input \
  --out-dir /app/work
```

Read `/app/work/case_brief.json` and `/app/work/env_data_index.json` (plus any flagged data dictionary files and full `/input/task.md`) BEFORE writing code. Specifically inspect:
1. Exact `case_id`, `output_contract` required fields, and expected output filenames.
2. Installed packages vs missing packages and `fallback_guidance` (e.g., stdlib `csv`/`sqlite3` if `pandas` is absent).
3. `data_quality_alerts`: missing-value sentinels, `NaN`/`Inf` tokens, exact duplicate rows, header whitespace/units, mixed-type columns, and SQLite primary/foreign keys + NULL counts.

### Stage 2 — Early Checkpoint & Analysis Specification (1 tool call)

Immediately create an honest schema-compliant checkpoint in `/app/output/result.json`:

```bash
python3 /skills/weekly-skill/scripts/repro_exec_runner.py \
  --init-checkpoint /app/output/result.json \
  --case-brief /app/work/case_brief.json
```

Before coding, lock down five explicit decisions based on `/input/task.md` and the data dictionary:
1. **Column & unit alignment**: Map raw headers to exact dictionary definitions and physical units.
2. **Missing-value policy**: NEVER silently replace missing/NaN sentinels with `0`; choose and log listwise deletion, pairwise deletion, or justified imputation.
3. **Duplicate-row policy**: Determine from the data dictionary / primary keys whether exact duplicates are experimental replicates (retain) or duplicate ingestion records (deduplicate); when ambiguous, compute and report a sensitivity check under both rules.
4. **Statistical & SQLite guardrails**: Plan assumption checks (sample size, normality, variance homogeneity -> Welch t-test or Mann-Whitney/Kruskal-Wallis fallback) and read-only SQLite query invariants (row-count reconciliation, NULL-safe predicates, zero-row query checks).
5. **Analytical-limit & sanity checks**: Choose at least one mathematical identity or conservation check (e.g., OLS normal equations `X^T r = 0`, subgroup counts sum to total `N`, variance >= 0, finite assertions).

### Stage 3 — Author Reproducible Scientific Script(s)

Write clean, CLI-parameterized analysis code under `/app/work/analyze.py` (using `/skills/weekly-skill/resources/analysis_script_template.py` and `/skills/weekly-skill/resources/sci_code_rubric.json` as reference). Mandatory coding rules:
- Accept explicit CLI args (`--input-dir`, `--output-dir`, `--seed`) and avoid hardcoded host paths.
- Seed every RNG stream explicitly (`random.seed(seed)`, `np.random.default_rng(seed)`, `random_state=seed`).
- Open all SQLite databases strictly read-only (`sqlite3.connect(f"file:{uri}?mode=ro", uri=True)`).
- Fit any scalers, encoders, or imputers strictly inside training folds (zero train/test leakage).
- Assert all exported metrics and tables are finite (`math.isfinite`, no `NaN`/`Inf`).
- For visualization: enforce `MPLBACKEND=Agg`, NEVER call `plt.show()`, label axes/units/legends from the data dictionary verbatim, include sample size `n`, and save real rendered `.png` (and `.pdf` if requested) previews to `/app/output/`.
- Export structured results to `/app/output/analysis_metrics.json` (with `sort_keys=True` and **NO wall-clock timestamps inside scientific output files**, so repeated runs are bit-identical!).

### Stage 4 — Static AST Audit, Deterministic Execution & Dual-Run Verification

Run the script exclusively through Script 2 so static AST safety checks, clean headless environment overrides (`MPLBACKEND=Agg`, `PYTHONHASHSEED`, single-thread BLAS, `SOURCE_DATE_EPOCH`), input immutability checks, artifact profiling, and 2-run bit-identical determinism are captured automatically into `/app/work/exec_manifest.json`:

```bash
python3 /skills/weekly-skill/scripts/repro_exec_runner.py \
  --script /app/work/analyze.py \
  --script-args "--input-dir /input --output-dir /app/output --seed 42" \
  --input-index /app/work/env_data_index.json \
  --watch-dir /app/output \
  --manifest /app/work/exec_manifest.json \
  --seed 42 \
  --timeout 180 \
  --check-determinism
```

*(For multi-script pipelines, run each script sequentially and pass `--append-manifest` on subsequent steps.)*

**Interpret exit codes immediately**:
- `0`: Static AST audit passed, script exited `0`, `/input` remained immutable, and Run 1 vs Run 2 produced bit-identical artifacts and stdout.
- `3`: Blocked by static AST audit (syntax error, `plt.show()`, unsafe call, or hardcoded-answer bypass). Fix the exact line reported and rerun.
- `4`: Determinism check failed (drifted artifact or stdout between Run 1 and Run 2). Remove unseeded RNG, dict/set iteration nondeterminism, or embedded timestamps and rerun.
- `5`: Input immutability violation (a file under `/input/` changed). Fix script to be strictly read-only.
- Other nonzero / `124` (timeout): Inspect `/app/work/logs/*.stderr.log` and `exec_manifest.json`, diagnose root cause, fix cleanly, and rerun. NEVER mask a failure as success.

### Stage 5 — Assemble Final Deliverables & Run Strict Grounding Verification

1. Copy the final executed script into `/app/output/` (e.g., `/app/output/analyze.py`) if code delivery is requested or helpful for independent reruns, ensuring you do NOT edit `/app/work/analyze.py` after its manifest run (any code edit requires rerunning Stage 4).
2. Write `/app/output/report.md` (concise methods, cleaning rules table, executed results with units, SQLite queries & row counts, assumption checks, analytical sanity checks, plot references, and explicit exceptions/limitations).
3. Write final `/app/output/result.json` with:
   - Verbatim `case_id` and every `output_contract` required key
   - Metrics copied directly from executed `/app/output/analysis_metrics.json` and output CSVs
   - Exact artifact paths, cleaning/query rule summaries, environment & seed provenance
   - Honest `status` (`completed` / `partial` / `failed` / `blocked`), `sources` (with input SHA-256), `uncertainty`, and `change_records`.
4. Run independent strict verification via Script 3:

```bash
python3 /skills/weekly-skill/scripts/sci_code_grounding_verify.py \
  --case-json /input/case.json \
  --input-index /app/work/env_data_index.json \
  --exec-manifest /app/work/exec_manifest.json \
  --result-json /app/output/result.json \
  --output-dir /app/output \
  --report /app/output/report.md \
  --out-report /app/work/verify_report.json \
  --require-determinism \
  --strict
```

### Stage 6 — Final Delivery Gate

Verify `/app/work/verify_report.json` reports `"passed": true` with `error_count == 0`. Address every actionable warning (e.g., unaddressed duplicate/missing alerts). If any verification error occurs (ungrounded metric, named metric conflict, NaN/Inf in CSV/JSON, missing PNG preview, missing contract field, post-run script edit), fix the underlying cause and re-run Stage 4/5 before finishing.

## 3. Anti-Silent-Error Checklist

| Silent Error Trap | Required Defense |
|---|---|
| Missing values coerced to `0` | Profile all missing sentinels in Stage 1; never call `.fillna(0)` without explicit domain justification (`# intentional_zero_fill`). |
| Unexamined duplicate rows | Report `exact_duplicate_rows` from Stage 1; explicitly document keep-as-replicates vs drop-duplicates (and sensitivity delta when ambiguous). |
| Unchecked statistical test assumptions | Check sample size, normality (Shapiro-Wilk / skew-kurtosis), and variance equality (Levene) before reporting parametric p-values; fall back to Welch t-test / Mann-Whitney / Kruskal-Wallis and log `[ASSUMPTION_VIOLATED]` when triggered. |
| SQLite filter / JOIN / NULL mistakes | Always verify `COUNT(*)` before and after `WHERE`/`JOIN`/`GROUP BY`; handle `IS NULL` vs `!=`; verify non-empty query results or tag `[QUERY_EMPTY]`. |
| Axis / unit / legend mismatch in plots | Read exact units from the data dictionary; verify plot title, axis labels, units, legends, and `n` match the executed table; verify PNG/PDF validity. |
| Train/test data leakage | Split data BEFORE fitting scalers, imputers, encoders, or feature selectors. |
| Nondeterministic / unrepeatable runs | Seed all RNGs, pin single-thread BLAS, omit wall-clock timestamps from data/metrics files, and prove bit-identity with `--check-determinism`. |

## 4. Exception & Boundary Handling Matrix

| Failure / Boundary Condition | Detection | Mandatory Action |
|---|---|---|
| Missing required column / schema mismatch | Stage 1 intake or `KeyError` / `OperationalError` | Inspect exact headers/DDL in `env_data_index.json`; map normalized names only when unambiguously justified by data dictionary; else halt sub-step and tag `[REQUIRES_HUMAN_REVIEW]`. |
| Missing Python library (e.g., `pandas`, `scipy`, `matplotlib`) | Stage 1 `packages` map shows `null` | Switch cleanly to stdlib (`csv`, `sqlite3`, `math`, `statistics`) or `numpy` fallback per `fallback_guidance`; if a capability cannot be approximated cleanly, tag `[DEPENDENCY_UNAVAILABLE]` and report `status: "partial"`. |
| SQLite query returns 0 rows or errors | Query row-count check / `sqlite3.Error` | Preserve exact SQL string, parameter values, and error message; verify schema & filter literals; NEVER invent placeholder rows; tag `[QUERY_EMPTY]`. |
| `NaN` / `Inf` / numerical overflow or singular matrix | `assert_all_finite` / Script 3 sweep | Diagnose cause (zero-variance feature, collinearity, log(0), division by zero); apply documented numerical stabilization (e.g., SVD/pseudoinverse, log1p, filtering invalid rows) and verify analytical checks; never emit `NaN`/`Inf` silently. |
| Static AST audit failure (`rc=3`) | Script 2 `static_audit.errors` | Remove `plt.show()`, unsafe calls, or hardcoded bypasses; re-run Script 2. |
| Determinism drift (`rc=4`) | Script 2 `determinism.drifted_artifacts` | Pin seeds, sort dict/set keys and SQLite `ORDER BY` clauses, remove timestamps from metrics JSON, and re-run `--check-determinism`. |
| Timeout (`rc=124`) or approaching 900s / 64-call budget | Script 2 timeout or turn counter | Reduce expensive grid/bootstrap iterations deterministically or finalize existing verified sub-results; update `/app/output/result.json` with `status: "partial"` and explicit `uncertainty` explaining completed vs incomplete steps. |
| Unreadable PDF / binary format | Stage 1 `[PDF_TEXT_EXTRACTION_UNAVAILABLE]` | Do NOT guess unseen contents; tag `[NOT_REPORTED]` / `[DEPENDENCY_UNAVAILABLE]` and note exact limitation. |

## 5. Standard Honesty & Uncertainty Tags

Use these exact tags in `result.json` (`uncertainty`) and `report.md` whenever evidence is incomplete or an assumption fails:
- `[NOT_REPORTED]`: Requested attribute is absent from input data/dictionary.
- `[QUERY_EMPTY]`: Valid SQLite query returned zero rows under stated constraints.
- `[DEPENDENCY_UNAVAILABLE]`: Optional package/tool is absent in container and no exact fallback exists.
- `[ASSUMPTION_VIOLATED]`: Parametric statistical assumption failed; non-parametric or robust alternative applied.
- `[PARTIAL_RESULT]`: Some sub-tasks succeeded while others failed or hit budget limits; exact scope documented.
- `[REQUIRES_HUMAN_REVIEW]`: Domain ambiguity (e.g., unclear unit conversion or whether duplicates are replicates) requires human confirmation.
