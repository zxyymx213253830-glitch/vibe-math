---
name: lit-data-clean-standardize
description: >-
  Deterministic, provenance-preserving scientific literature data cleaning and
  standardization workbench. Profiles heterogeneous extracted tables and source
  papers (.csv/.tsv/.json/.jsonl/.xlsx/.md/.tex/.xml/.pdf), aligns schemas,
  decomposes compound measurement cells (mean +/- SD, CI/IQR, <LOD, ranges,
  US/EU locales), performs exact 7D SI/affine unit conversion with strict
  anti-fabrication refusal for unknown/molar-mass/density-dependent units,
  isolates distinct experimental contexts during deduplication while
  quarantining same-context conflicts, and independently verifies row
  accountability, arithmetic, and Harbor output_contract compliance.
---

# Literature Data Cleaning & Standardization Skill (`lit-data-clean-standardize`)

## 1. Purpose, Scope & Non-Negotiable Principles

This Skill transforms messy, multi-format records extracted from scientific papers into statistically ready, fully auditable datasets while addressing the four core scientific data-cleaning challenges:

1. **规得齐 (Schema & Field Alignment)**: Maps heterogeneous column headers across papers/extractors to a canonical schema (`R-FLD-001` / `R-FLD-002`), extracts header-embedded units, and explicitly lists all `unmapped_fields` preserved verbatim.
2. **换得准 (Exact Unit & Numeric Format Standardization)**: Handles US/EU numeric locales (`R-NUM-001` / `R-NUM-002`), decomposes compound cells (`mean ± sd`, `median (IQR)`, `value (95% CI)`, `<LOD`, numeric ranges `a–b`) (`R-CMP-001..004`), and executes exact 7D SI dimensional + affine conversions (`R-UNIT-001`) using CODATA 2018 constants. Applies linear scale **only** (never affine offset) to temperature uncertainties (`± Δ°C -> ± ΔK`).
3. **合得对 (Context-Isolated Deduplication & Synonym Normalization)**: Normalizes DOIs, typography, and controlled synonyms (`R-SYN-001`); merges only verified exact or format-variant duplicate extractions within the **same source and experimental context** (`R-DEDUP-001` / `R-DEDUP-002`). **Never merges distinct conditions, replicates, or independent papers (`R-DEDUP-004`)** and **never silently resolves same-context value conflicts (`R-DEDUP-003`)**.
4. **追得回 (Non-Destructive Provenance Traceability)**: Every retained and quarantined record preserves `raw_value` verbatim alongside `value_std`, `unit_raw`, `unit_std`, `conversion_formula`, `conversion_factor`, `rule_id`, and exact `source_locator` (`file:line`, `sheet:row`, or `file[idx]`). Zero silent row drops: `input_rows == retained_rows + logged_deduped_rows + logged_quarantined_rows`.

### Strict Anti-Fabrication Policy

- **NEVER** impute `0`, `0.0`, column mean, median, or `LOD/2` for missing sentinels (`N/A`, `-`, `—`, `ND`, `BDL`, `NULL`, `""`). Always set numeric fields to `null` and record `missing_reason` + explicit tag (`[NOT_REPORTED]`, `[BELOW_DETECTION_LIMIT]`, `[NOT_APPLICABLE]`).
- **NEVER** convert units requiring unknown physical constants (`mM -> mg/L` requires molar mass; `wt% -> vol%` or `mg/kg -> mg/L` requires density; `ppm -> mg/m^3` requires gas law/matrix density; `IU -> mg` requires assay factor). Leave `value_std = null` and tag `[UNCONVERTIBLE_UNIT: <reason>]`.
- **NEVER** invent a scalar midpoint for a range cell (`10–20 mg/L`); preserve `range_low_std` and `range_high_std` and leave `value_std = null`.
- **NEVER** strip inequality operators from censored values (`<0.01 mg/L`); preserve `qualifier_op = "<"`.
- **NEVER** fabricate provenance locators, infer data from misleading domain labels/filenames, or invent benchmark scores. Read the actual files under `/input/`.

---

## 2. Harbor Runtime Contract & Budget Discipline

- **Installed Skill Path**: `/skills/weekly-skill/`
  - Scripts: `/skills/weekly-skill/scripts/lit_data_profile.py`, `lit_data_standardize.py`, `clean_data_verify.py`
  - Reusable Rulebook & Template: `/skills/weekly-skill/resources/unit_schema_rules.json`, `cleaning_report_template.md`
- **Input Contract (Read-Only)**:
  - `/input/case.json`: Authoritative `case_id`, `output_contract`, optional locale/unit/schema rules.
  - `/input/task.md`: Case-specific cleaning instructions, unit targets, and constraints.
  - All data tables & original paper PDFs under `/input/`.
- **Workspace & Output Contract**:
  - Scratch / intermediate artifacts: `/app/work/` (`case_brief.json`, `extracted_records.json`, `data_profile.json`, `source_docs_index.json`, `verify_report.json`).
  - Final deliverables: `/app/output/` (`cleaned_dataset.csv`, `cleaned_dataset.json`, `transformation_log.json`, `quarantined_records.json`, `cleaning_report.md`, and `/app/output/result.json`).
  - `/app/output/result.json` **MUST** contain verbatim `case_id`, ALL required keys declared in `/input/case.json`'s `output_contract`, plus honest `status`, `sources`, `uncertainty`, and `change_records`.
- **Execution Budget Discipline (64 model requests / 900 seconds / 16384 tokens per response)**:
  - **Stage 1 (Requests 1–4, ~15s)**: Read `/input/case.json`, `/input/task.md`, and run `lit_data_profile.py` to inspect all real input files and data quality defects before making any assumptions.
  - **Stage 2 (Requests 5–12, ~30s)**: Build a case-specific override config `/app/work/case_override.json` ONLY if `/input/task.md` specifies custom target units, field names, locale rules, or dedup keys; run `lit_data_standardize.py` **with `--init-checkpoint /app/output/result.json`** to commit a valid, honest, contract-compliant early deliverable immediately!
  - **Stage 3 (Requests 13–45)**: Inspect `quarantined_records.json`, `cleaning_report.md`, and (if PDFs exist) `/app/work/source_docs_index.json` to cross-verify high-severity conflicts, unit ambiguities, or unreadable cells against the original paper; enrich `/app/output/result.json` strictly with verified evidence and exact locators.
  - **Stage 4 (Final Sign-Off, leave >= 10 requests / 120s buffer)**: Run `clean_data_verify.py` (Script 3). If any error is reported, fix the root cause (never bypass the gate) and re-run until `[VERIFY PASS]` with `errors=0`.

---

## 3. Exact Multi-Stage Execution Workflow

### Stage 1 — Profile All Inputs & Extract Case Contract

Run Script 1 to inspect `/input/case.json`, `/input/task.md`, all tables (`.csv`, `.tsv`, `.json`, `.jsonl`, `.xlsx`, `.md`, `.tex`, `.xml`), and any original `.pdf`/`.txt` papers:

```bash
python3 /skills/weekly-skill/scripts/lit_data_profile.py \
  --input-dir /input \
  --work-dir /app/work \
  --rules /skills/weekly-skill/resources/unit_schema_rules.json
```

Inspect `/app/work/case_brief.json` and `/app/work/data_profile.json` immediately to verify:
- Exact `case_id` and `output_contract_required_fields`
- Detected encoding/mojibake cells, locale (`us`/`eu`/`mixed`), missing sentinels, compound formats, unit heterogeneity, exact duplicates, and alias drift clusters
- Whether `/app/work/source_docs_index.json` extracted original paper text/page locators

### Stage 2 — Deterministic Standardization & Early Checkpoint

If `/input/task.md` specifies custom target units, column mappings, locale rules, synonyms, or context/dedup keys not already in `/input/case.json`, write `/app/work/case_override.json` (optional) with any subset of:
```json
{
  "decimal_locale": "auto",
  "target_units": {"temperature": "K", "concentration": "ug/mL"},
  "field_mapping": {"raw_col_name": "canonical_field"},
  "synonyms": {"raw alias": "Canonical Name"},
  "context_keys": ["source_id", "doi", "table_id", "condition", "method", "sample_id"]
}
```

Then run Script 2 (with `--init-checkpoint /app/output/result.json` to persist an early compliant deliverable):

```bash
python3 /skills/weekly-skill/scripts/lit_data_standardize.py \
  --work-dir /app/work \
  --output-dir /app/output \
  --rules /skills/weekly-skill/resources/unit_schema_rules.json \
  --template /skills/weekly-skill/resources/cleaning_report_template.md \
  --layout auto \
  --decimal-locale auto \
  --init-checkpoint /app/output/result.json
```

Optional flags when required by `/input/task.md`:
- `--config /app/work/case_override.json` — apply case-specific rulebook overrides
- `--target-units-json '{"temperature":"K","energy":"kJ/mol"}'` — inline target unit map
- `--decimal-locale us|eu|auto` — enforce explicit decimal/thousands locale
- `--layout long|wide|auto` — force long-record or wide-table standardization mode
- `--keep-conflicts-in-table` — retain conflicting same-context pairs inside `cleaned_dataset` with `CONFLICT_IN_SOURCE` flag (default segregates conflicts into `quarantined_records.json` while conserving total row count)

### Stage 3 — Evidence Cross-Check & Deliverable Refinement

1. Read `/app/output/quarantined_records.json` and `/app/output/cleaning_report.md`.
2. If original paper PDFs were indexed in `/app/work/source_docs_index.json`, verify flagged `[CONFLICT_IN_SOURCE]`, `[UNREADABLE]`, `[OUT_OF_RANGE]`, or `[AMBIGUOUS_VALUE]` entries against the exact page/table text in the paper.
   - If the original paper unambiguously resolves an extraction typo (e.g., garbled character or wrong unit column), document the paper page/table evidence explicitly — **never resolve a genuine scientific conflict between two experiments or guess an unreported physical constant**.
3. Refine `/app/output/result.json` so every required field in `/input/case.json`'s `output_contract` is complete, concise, grounded in exact locators, and uses explicit uncertainty tags (`[UNCONVERTIBLE_UNIT]`, `[AMBIGUOUS_VALUE]`, `[NOT_REPORTED]`, `[BELOW_DETECTION_LIMIT]`, `[CONFLICT_IN_SOURCE]`, `[OUT_OF_RANGE]`, `[UNREADABLE]`).

### Stage 4 — Independent Zero-Trust Verification Gate (Mandatory)

Run Script 3 after any edit to `/app/output/` deliverables:

```bash
python3 /skills/weekly-skill/scripts/clean_data_verify.py \
  --input-dir /input \
  --work-dir /app/work \
  --output-dir /app/output \
  --result-json /app/output/result.json \
  --rules /skills/weekly-skill/resources/unit_schema_rules.json \
  --report-out /app/work/verify_report.json \
  --strict
```

Do **NOT** finish until Script 3 exits `0` (`[VERIFY PASS]`). If Script 3 reports any error (`SILENT_ROW_DROP`, `UNIT_ARITHMETIC_ERROR`, `SILENT_IMPUTATION_DETECTED`, `RAW_VALUE_DROPPED`, `NON_FINITE_CSV_VALUE`, `PROVENANCE_LOCATOR_MISMATCH`, `MISSING_CONTRACT_FIELD`, `CASE_ID_MISMATCH`), diagnose and fix the output or rule configuration and re-verify.

---

## 4. Exception, Edge-Case & Boundary Handling Matrix

| Condition / Dirty Data Pattern | Rule ID | Deterministic Behavior | Required Tag / Escalation |
|---|---|---|---|
| UTF-8 BOM or CRLF endings | `R-ENC-001` | Stripped cleanly during ingestion; line numbers tracked accurately | Logged in `data_profile.json` |
| UTF-8-as-Latin1/CP1252 mojibake (`Â±`, `Â°C`, `Î¼g`, `Ã—`) | `R-ENC-002` | Repaired via verified single-pass re-decode; `raw_value` preserved verbatim | Auto-applied & logged in `transformation_log.json` |
| Unrecoverable `U+FFFD` / garbled glyph / malformed JSONL / empty row | `R-ENC-003` | Preserved verbatim or segregated to `quarantined_records.json` (never silently dropped) | `[UNREADABLE]` -> human review |
| Missing sentinels (`N/A`, `-`, `—`, `NULL`, `""`) | `R-MIS-001` | Normalized to `value_num=null`, `value_std=null`, `missing_reason="not_reported"` | `[NOT_REPORTED]` (NEVER impute `0.0`) |
| Below-LOD sentinels (`ND`, `BDL`, `<LOD`, `未检出`) | `R-MIS-002` | Normalized to `value_std=null`, `missing_reason="below_detection_limit"` | `[BELOW_DETECTION_LIMIT]` (NEVER impute `0` or `LOD/2`) |
| Censored inequality (`<0.01 mg/L`, `≤ 0.05`) | `R-CMP-003` | Threshold converted to target unit; `qualifier_op` (`<`, `<=`, `>`, `>=`) strictly preserved | Logged in `transformation_log.json` |
| Affine temperature with error (`25.0 ± 0.5 °C -> K`) | `R-CMP-001`, `R-UNIT-001` | Value gets `+273.15` (`298.15 K`); error gets scale ONLY (`±0.5 K`, NO `+273.15`) | Verified independently by Script 3 |
| Range cell (`10–20 mg/L`) | `R-CMP-004` | Both endpoints converted (`range_low_std`, `range_high_std`); `value_std=null` | Never fabricate midpoint as measured scalar |
| Cell embedded unit disagrees with `unit` column | `R-UNIT-002` | Refuse automatic coercion; preserve raw strings; set `value_std=null` | `[CONFLICT_IN_SOURCE]` -> human review |
| Molar-mass / density / gas-law / assay-factor dependent conversion (`mM -> mg/L`, `wt% -> vol%`, `ppm -> mg/m^3`, `IU -> mg`) | `R-UNIT-003` | Refuse conversion; set `value_std=null`, `unit_std=null` | `[UNCONVERTIBLE_UNIT: requires_molar_mass]` (etc.) -> human review |
| Unknown unit token or ambiguous text (`"high"`, `"12 or 15"`) | `R-UNIT-004` | Refuse coercion; set `value_std=null` | `[UNCONVERTIBLE_UNIT]` or `[AMBIGUOUS_VALUE]` -> human review |
| Duplicate extraction within SAME source & context whose standardized values agree | `R-DEDUP-001`, `R-DEDUP-002` | Merge into 1 canonical row; record all absorbed UIDs in `merged_from` and `merge_log` | Logged with conservation check |
| Same ID or same source/context with CONFLICTING values | `R-DEDUP-003` | **DO NOT MERGE**; segregate full conflict pair into `quarantined_records.json` | `[CONFLICT_IN_SOURCE]` -> human review |
| Same entity & metric from DIFFERENT condition/sample/paper | `R-DEDUP-004` | **DO NOT MERGE**; retain separately and record in `preserved_distinct_contexts` | Context isolation verified |
| Physical domain violation (`T < 0 K`, negative concentration, pH outside `[-2, 16]`) | `R-RNG-001` | Retain record (never delete/clip silently); attach explicit flag | `[OUT_OF_RANGE]` -> human review |
| Empty input table or missing optional Python packages (`openpyxl`, `pymupdf`) | Fallback | Pure Python 3.8+ stdlib handles CSV/TSV/JSON/JSONL/XLSX/MD/TEX/XML; PDF falls back gracefully | Honest status reported; zero crash |
