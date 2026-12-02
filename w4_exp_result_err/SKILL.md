---
name: exp-result-err-diagnosis
description: >-
  Data-first scientific experimental result interpretation, multi-dimensional anomaly
  localization, control QC auditing, dual-track sensitivity analysis, differential
  root-cause diagnosis, executable verification checklists, and follow-up experimental
  design. Activate whenever interpreting tabular, multi-sheet workbook, raw curve/trace,
  computational split/estimator, log, or paper-backed experimental results and diagnosing
  outliers, drift, batch/operator effects, control failures, or unit/entry errors.
---

# Experimental Result Interpretation & Anomaly Analysis (`exp-result-err-diagnosis`)

## 1. Purpose, Scope & Applicability

This skill converts raw scientific experimental records (tables, multi-sheet Excel workbooks,
bulk raw trace curves, computational split/estimator outputs, MATLAB/Python analysis scripts,
instrument/QC logs, and primary papers) into an auditable, locator-grounded, second-person
reproducible interpretation covering **five required sections**:

1. **Result Trends (`结果趋势`)**: directional trajectory, inflection/turning points, plateau/saturation
   regimes, and quantitative deltas relative to reference controls, citing exact intervals and methods.
2. **Anomalies & Control QC (`异常点`)**: exact localization across sample, batch, operator, channel,
   well, split, estimator, timepoint, and trace dimensions with explicit statistical/physical thresholds
   and mandatory **dual-track sensitivity (`all_data` vs `excluding_flagged_outliers`)**.
3. **Differential Root-Cause Hypotheses (`可能原因`)**: ranked competing explanations across six
   canonical families with Evidence FOR, Evidence AGAINST, correlation-vs-causation confounders, and
   honest epistemic status.
4. **Executable Verification Checklist (`复核步骤`)**: concrete, second-person reproducible audit
   steps pointing to exact files, sheets, rows, columns, script lines, and arithmetic checks.
5. **Follow-Up Experimental Design & Confirmation Items (`后续实验建议与确认项`)**: next-round
   discriminating experiments covering all six design elements (hypotheses/variables, controls,
   equipment/materials, time/cost constraints, parameter ranges, risks/exception handling) plus
   safety, ethics, equipment availability, and expert sign-off items.

**Out-of-scope / boundaries**: This skill NEVER fabricates missing wet-lab measurements, post-hoc
reruns, calibration certificates, or statistical thresholds absent from `/input/`. When materials are
missing, unreadable, or ambiguous, it preserves those gaps verbatim with explicit epistemic markers.

---

## 2. Harbor Runtime Contract & Execution Budget

- **Installed Skill Root**: `/skills/weekly-skill`
  - Scripts: `/skills/weekly-skill/scripts/exp_data_ingest.py`, `anomaly_diagnosis_engine.py`, `diagnosis_grounding_verify.py`
  - Resources: `/skills/weekly-skill/resources/anomaly_taxonomy_rubric.json`, `anomaly_report_template.md`
- **Actual Inputs (Read Directly — Never Assume from Labels)**:
  - `/input/case.json` (source of verbatim `case_id` and `output_contract`)
  - `/input/task.md` (task requirements, questions, constraints)
  - All actual experimental files under `/input/` (`.csv`, `.tsv`, `.dat`, `.xlsx`, `.json`, `.jsonl`,
    raw trace directories, `.m`/`.py`/`.R`/`.yaml`, `.log`/`.txt`/`.md`, and raw `.pdf` files with no
    pre-extracted answer layer).
- **Workspace & Outputs**:
  - Scratch files: `/app/work/` (`exp_data_index.json`, `case_brief.json`, `anomaly_report.json`,
    `anomaly_summary.md`, `verification_report.json`).
  - Final deliverables: `/app/output/result.json` (verbatim `case_id`, ALL required `output_contract`
    fields, plus honest `status`, `sources`, `uncertainty`, `change_records`) and
    `/app/output/experiment_diagnosis_report.md` (plus any case-requested editable Office/diagram
    artifacts paired with real rendered PDF/PNG previews when requested).
- **Budget Discipline (64 requests / 900s / 16384 tokens)**:
  - Always run Stage 1 & Stage 2 first (`--init-checkpoint /app/output/result.json`) within the first
    2–4 turns so an honest, contract-compliant partial deliverable is persisted early.
  - Inspect `case_brief.json` and `anomaly_summary.md` instead of dumping hundreds of raw trace files
    into model context.

---

## 3. Non-Negotiable Scientific & Epistemic Rules

1. **Anti-Silent-Deletion (Dual-Track Sensitivity Rule)**:
   - NEVER discard suspect outliers silently without a documented physical, instrumental, or raw-export
     cause in `/input/`.
   - Whenever ANY anomaly is flagged, ALWAYS report BOTH `all_data` (unfiltered) AND
     `excluding_flagged_outliers` (sensitivity) statistics (`n`, `mean`, `sd`, `median`, `IQR`, `MAD`,
     `CV%`) and state `conclusion_stability` (`ROBUST`, `QUANTITATIVELY_SENSITIVE`, or
     `QUALITATIVELY_FLIPPED`).
2. **Differential Root-Cause Ranking (No Single-Guess Mechanism)**:
   - Evaluate and rank competing hypotheses across all six canonical families:
     - `instrument_drift_or_calibration`
     - `batch_or_operator_effect`
     - `sample_contamination_or_degradation`
     - `control_failure`
     - `data_entry_or_unit_error`
     - `genuine_scientific_phenomenon_or_regime_shift`
   - For every candidate, cite exact Evidence FOR (with locators), Evidence AGAINST, confounding /
     correlation-vs-causation risks, and minimal discriminating diagnostic checks.
3. **Strict Epistemic Honesty & Ambiguity Preservation**:
   - NEVER claim an unverified root cause as proven fact. Tag unconfirmed causes with
     `[HYPOTHESIS_UNCONFIRMED]`. Only mark `LOG_CORROBORATED_NEEDS_CONFIRMATION` when an explicit
     instrument/lab log line in `/input/` directly documents the fault.
   - NEVER fabricate wet-lab reruns, new replicates, calibration logs, or benchmark scores.
   - Retain all source unit, normalization, method, and threshold ambiguities verbatim using:
     - `[AMBIGUOUS_UNIT_OR_METHOD]` — missing or conflicting units, unstated normalization/threshold
     - `[NOT_REPORTED]` — missing control, metadata, log, or field absent from `/input/`
     - `[NEEDS_DIAGNOSTIC_RUN]` — ambiguity requiring targeted follow-up check/rerun
     - `[INSUFFICIENT_REPLICATES]` — `n < 3` (or `n < 4` for IQR)
     - `[CORRELATION_NOT_CAUSATION]` — sequential/batch/treatment confounding

---

## 4. Four-Stage Deterministic Execution Workflow

### Stage 1 — Multi-Format Experimental Data & Protocol Ingestion

Run Script 1 to parse `/input/case.json`, `/input/task.md`, all tables, multi-sheet `.xlsx`
workbooks (stdlib XML), homogeneous raw curve/trace directories, scripts (`.m`/`.py`/`.yaml`), logs,
and PDFs (graceful `pymupdf -> pdfplumber -> pypdf -> pdftotext` cascade):

```bash
python3 /skills/weekly-skill/scripts/exp_data_ingest.py \
  --input-dir /input \
  --out-dir /app/work \
  --summary-stdout
```

Inspect `/app/work/case_brief.json` first to review `case_id`, `required_output_keys`, ingested file
roles, table schemas, script parameters, log errors, and preserved source ambiguities.

### Stage 2 — Deterministic Statistical Diagnosis & Early Checkpoint

Run Script 2 (pure Python stdlib statistical engine) to compute exact per-group statistics, trends,
robust multi-rule outlier detection (Tukey `1.5*IQR`/`3*IQR`, Modified Z via MAD with zero-MAD guard,
exact Grubbs ESD, 10x/100x/1000x magnitude shifts, sign flips, physical bounds, sensor saturation,
trace truncation, duplicates), dual-track sensitivity, control QC, run-order drift (Spearman/Pearson),
between-batch/operator/split ANOVA (`F`, `eta^2`, `p`), differential root-cause ranking, and an early
checkpoint of `/app/output/result.json`:

```bash
python3 /skills/weekly-skill/scripts/anomaly_diagnosis_engine.py \
  --index /app/work/exp_data_index.json \
  --out /app/work/anomaly_report.json \
  --markdown-out /app/work/anomaly_summary.md \
  --init-checkpoint /app/output/result.json \
  --case-json /input/case.json
```

Optional threshold overrides (only when `/input/task.md` or protocol specifies custom cutoffs):
`--z-thresh 3.5 --iqr-mult 1.5 --drift-corr 0.65 --alpha 0.05`.

### Stage 3 — Evidence-Grounded Synthesis & Deliverable Refinement

1. Read `/app/work/anomaly_summary.md`, `/app/work/anomaly_report.json`, and
   `/skills/weekly-skill/resources/anomaly_report_template.md`.
2. Inspect relevant lines of `/input/task.md`, source scripts (`.m`/`.py`), logs, or PDF excerpts
   recorded in `exp_data_index.json` to connect statistical findings directly to the case's scientific
   question without altering or rounding away deterministic statistics.
3. Produce `/app/output/experiment_diagnosis_report.md` following the 5-section + 6-element template,
   preserving every `file:row:col` / `file#sheet!R#C#` / `file:L#` / `file:p#` locator and every
   `[AMBIGUOUS_UNIT_OR_METHOD]` / `[NOT_REPORTED]` / `[HYPOTHESIS_UNCONFIRMED]` tag.
4. Update `/app/output/result.json` with:
   - Verbatim `case_id` and ALL required `output_contract` fields
   - Honest `status` (`"completed"` if all case requirements are satisfied, `"partial"` if critical
     source files are unreadable/missing, with limits explicitly documented)
   - Complete `sources`, `uncertainty`, and `change_records` (appending Stage-3 synthesis & Stage-4
     verification entries).

### Stage 4 — Independent Strict Grounding & Anti-Fabrication Audit

Run Script 3 with `--strict` before finishing. Do NOT finish while any ERROR remains:

```bash
python3 /skills/weekly-skill/scripts/diagnosis_grounding_verify.py \
  --index /app/work/exp_data_index.json \
  --diagnosis /app/work/anomaly_report.json \
  --result-json /app/output/result.json \
  --case-json /input/case.json \
  --report-md /app/output/experiment_diagnosis_report.md \
  --out /app/work/verification_report.json \
  --strict
```

If Script 3 exits non-zero, read `/app/work/verification_report.json`, fix every flagged error
(`ARITHMETIC_DRIFT_ERROR`, `SILENT_OUTLIER_DELETION_ERROR`, `INVALID_LOCATOR_ERROR`,
`PREMATURE_CAUSAL_CERTAINTY_ERROR`, `FABRICATED_RERUN_OR_DATA_ERROR`, `CASE_ID_MISMATCH`,
`MISSING_OUTPUT_CONTRACT_KEY`), and re-run Stage 4 until `status == "PASS"`.

---

## 5. Exception, Edge-Case & Boundary Handling

| Condition / Failure Mode | Deterministic Detection | Mandatory Disposition |
| :--- | :--- | :--- |
| Missing values / `NaN` / `BDL` / unparsed strings | Script 1 `missing_cells` & `unparsed_numeric_cells` | Report exact `n` and `n_missing`; never impute silently; cite exact cell locators. |
| Missing or conflicting units across files/sheets | Script 1 `missing_metric_unit` / `conflicting_units_across_sources` | Retain source scale verbatim; tag `[AMBIGUOUS_UNIT_OR_METHOD]`; do not guess conversions. |
| Insufficient replicates (`n < 3` or `n < 4` for IQR) | Script 2 `flags: ["[INSUFFICIENT_REPLICATES]"]` | Report raw points and range; disable IQR-based dismissal; recommend `n >= 5` in follow-up plan. |
| `MAD == 0` (identical replicate majority) | Script 2 `ZERO_DISPERSION_DEVIATION` | Never divide by zero; flag any point `!= median` when `>= 75%` of peers are identical. |
| Missing negative/positive controls | Script 1 `no_explicit_control_labeled` | Tag `[NOT_REPORTED]`; downgrade causal confidence; require controls first in follow-up design. |
| Sensor saturation / clipping / truncated traces | Script 1 & 2 `ceiling_rail_points` / `TRACE_TRUNCATED` | Flag upper/lower rails and truncated point counts (`< 50%` median); check sensor full-scale specs. |
| Excel formula errors (`#DIV/0!`, `#REF!`) or uncached values | Script 1 `formula_errors` / `formula_missing_cache` | Preserve exact sheet/cell locators as `[AMBIGUOUS_UNIT_OR_METHOD]`; do not guess missing cached values. |
| Batch/treatment confounded with run order | Script 2 `confounded_with_run_order: true` | Explicitly tag `[CORRELATION_NOT_CAUSATION]`; propose randomized interleaved bridging run. |
| Scanned / image-only PDF or missing PDF backend | Script 1 `[UNREADABLE_OR_SCANNED_PDF]` | Mark affected pages unreadable; set `status: "partial"` if critical protocol details are inaccessible. |
| Conflicting conclusions (`all_data` vs `excl_flagged`) | Script 2 `QUALITATIVELY_FLIPPED` | Highlight reversal prominently; prohibit definitive claim until flagged observations are audited. |
