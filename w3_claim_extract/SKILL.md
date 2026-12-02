---
name: scientific-claim-data-extraction
description: >-
  Evidence-grounded structured extraction of scientific conclusions, experimental conditions,
  comparators, and quantitative data records (metric, raw value, scalar, units, error bar,
  sample size, statistical test) from real papers (PDF, LaTeX, JATS/XML, DOCX, Markdown, CSV/JSON).
  Enforces 1-to-1 /input/target-fields.json coverage, author-vs-prior-work attribution separation,
  cross-page table stitching, text-vs-table conflict detection, anti-hallucination verification,
  and Harbor /app/output/result.json contract compliance.
---

# Scientific Claim & Quantitative Data Extraction Skill

## 1. Harbor Runtime Contract (Mandatory)

When executed inside the DeepSeek Harness / Harbor evaluation container (Skill installed at `/skills/weekly-skill`):

- **Authoritative Inputs**:
  - `/input/case.json` — read `case_id` and `output_contract` verbatim.
  - `/input/task.md` — read case-specific task instructions and scope.
  - `/input/target-fields.json` (when present, organizer revision v2) — emit **exactly one result per requested `field_id`**, preserving `scalar`, `units`, `statistic`, `experimental_condition`, `comparator`, exact `paragraph_id`/locator, `verbatim_quote`, and status in `{reported, not_reported, source_conflict, extraction_failed}`.
  - All actual scientific source files under `/input/` (`.pdf`, `.tex`, `.md`, `.txt`, `.xml`/`.nxml`/JATS, `.html`, `.docx`, `.csv`, `.tsv`, `.json`/`.jsonl`, including supplements). **Never assume source content from filenames, metadata labels, or prior knowledge.**
- **Working & Output Paths**:
  - Scratch & intermediate artifacts: `/app/work/`
  - Final deliverables: `/app/output/`
    - `/app/output/result.json` — verbatim `case_id`, ALL original `output_contract` required fields, plus honest `status`, `sources`, `uncertainty`, and `change_records`.
    - `/app/output/claims_and_data.json` — unified structured conclusions, quantitative records, 1-to-1 `field_results`, conflicts log, and unreported/figure-only register.
    - `/app/output/extracted_data.csv` — clean RFC-4180 UTF-8 CSV (zero `NaN`/`None`/`null` tokens).
    - `/app/output/extraction_report.md` — human-auditable report following `/skills/weekly-skill/resources/extraction_report_template.md`.
- **Budget & Early Checkpointing Discipline**:
  - Budget: **64 model requests**, **900 seconds**, **16,384 tokens/response**.
  - **Save an honest partial `/app/output/result.json` early at Stage 2** before deep semantic editing, then refine and overwrite cleanly at Stage 4 and re-verify at Stage 5.

## 2. Core Non-Negotiable Grounding & Epistemic Rules

1. **Condition-Bound Numbers Only**: Never output an orphan scalar. Every reported numeric value MUST remain bound to its `raw_value`, `unit`, `error_value` + `error_type` (SD/SEM/95% CI/IQR), `sample_size`, `comparator`/`baseline`, `p_value`, `experimental_condition`, and exact provenance locator.
2. **Literal Preservation (No Silent Conversion or Rounding)**: Keep `raw_value` and `unit` verbatim as printed in the source. Do NOT silently convert units (e.g., `mM` to `uM`, `0.85` to `85%`) or round away precision.
3. **Author Findings vs. Cited Prior Work vs. Speculation**:
   - Classify every conclusion into `claim_stance`: `author_finding`, `cited_prior_work`, `methodological_note`, `limitation`, or `speculative_hypothesis`.
   - Classify `epistemic_strength`: `definitive`, `qualified`, `suggestive`, or `speculative`. Never upgrade hedged language (`may`, `might`, `could`, `suggests`, `preliminary`, `可能`, `提示`) into `definitive` facts.
   - Classify every quantitative record's `attribution`: `author_own`, `cited_prior_work`, `background_context`, or `mixed_comparison`. Never promote a cited baseline result (`Smith et al. (2022) reported 88.1%`) as `author_own`!
4. **Anti-Hallucination & Honest Absence**:
   - **A guessed value is not extraction. An absent field is NOT zero (`0`).**
   - **A literal quotation match alone does not establish semantic correctness**: verify that the quoted passage actually measures the requested metric under the matching experimental condition and comparator.
   - Use canonical honesty tags consistently:
     - `[NOT_REPORTED]` (`status: "not_reported"`, `scalar: null`): genuinely absent across all provided files.
     - `[FIGURE_ONLY_UNREADABLE]` (`status: "extraction_failed"`, `scalar: null`): discussed only as a curve/bar in a figure with no printed numeric value in text or caption — NEVER visually estimate unprinted numbers!
     - `[CONFLICT_IN_SOURCE]` (`status: "source_conflict"`): source files contain conflicting values (e.g., Abstract vs. Table 1 or main text vs. supplement); preserve BOTH values and their exact locators.
     - `[CITED_PRIOR_WORK]`: result originates from cited literature rather than the authors' own experiments.
     - `[ERROR_TYPE_NOT_REPORTED]`: `±` dispersion is printed, but paper omits whether it is SD, SEM, IQR, or 95% CI.
     - `[UNREADABLE_SCAN]`: scanned PDF page with no text layer and unavailable/failed OCR.
5. **Strict Locator Hygiene**:
   - Include `page` **ONLY** for true `.pdf` sources (`is_pdf: true` in `source_index.json`). **NEVER fabricate `page: 1` on Markdown, LaTeX, JATS/XML, DOCX, CSV, or JSON sources!**
   - Always cite the finest real locator available: `source_file`, `page` (PDF only), `section_id`, `paragraph_id`, `table_id` + `row_index` + `col_index`, or `figure_id`.

## 3. Five-Stage Executable Workflow

### Stage 1 — Preflight & Multi-Format Source Indexing

Run Script 1 to deterministically parse every actual input file, reconstruct cross-page/merged tables, detect garbled CID/PUA glyphs and unreadable scanned pages, tag citation/hedging cues, and rank candidate locators for `/input/target-fields.json`:

```bash
python3 /skills/weekly-skill/scripts/claim_data_index.py \
  --input-dir /input \
  --out-index /app/work/source_index.json \
  --out-brief /app/work/case_brief.json
```

Inspect `/app/work/case_brief.json` immediately to review:
- `case_id`, `output_contract`, `input_inventory` (file formats, parse backends, PDF page counts, unreadable pages)
- `target_fields` and `target_field_candidates` (top candidate paragraphs and table rows per `field_id`)
- `cross_source_conflict_hints`, `figure_only_candidates`, `citation_risk_paragraphs`, and `garbled_paragraphs`.

### Stage 2 — Early Harbor Checkpoint & Draft Seeding

Immediately write an honest Stage-2 partial checkpoint to `/app/output/result.json` AND generate a zero-hallucination draft skeleton `/app/work/extraction_draft.json` containing deterministically parsed table records and target-field slots:

```bash
python3 /skills/weekly-skill/scripts/claim_record_builder.py \
  --source-index /app/work/source_index.json \
  --case-brief /app/work/case_brief.json \
  --init-checkpoint /app/output/result.json \
  --auto-seed /app/work/extraction_draft.json
```

### Stage 3 — Semantic Reading & Structured Draft Authoring

Read `/skills/weekly-skill/resources/extraction_schema_rubric.json` for exact field definitions, then read targeted paragraphs and tables in `/app/work/source_index.json` (covering Abstract, Methods, Results, Tables, Figure Captions, Discussion/Limitations, and any Supplementary files). Edit `/app/work/extraction_draft.json` to:

1. **Resolve every `field_id` in `field_results`** (1-to-1 with `/input/target-fields.json` when present):
   - Confirm semantic match (metric + entity + experimental condition + comparator + attribution), NOT just keyword overlap.
   - Set `status` to `reported`, `not_reported`, `source_conflict`, or `extraction_failed`.
   - For `not_reported` / `extraction_failed`, set `scalar: null` (never `0`) and explain honestly in `notes`.
2. **Author `claims`**:
   - Extract key conclusions, explicitly separating `author_finding`, `limitation`, `speculative_hypothesis`, `cited_prior_work`, and `methodological_note`.
   - Match `epistemic_strength` strictly to the authors' actual hedging language.
   - Bind every claim's `conditions`, `scope_boundaries`, `linked_data_ids`, and exact `evidence` (`source_locator` + `verbatim_quote`).
3. **Curate `data_records`**:
   - Bind experimental conditions, sample size (`n`), baseline/comparator, `delta_vs_baseline`, `p_value`, `error_value` + `error_type`, and `attribution` to every table & body quantitative record.
4. **Log `conflicts` and `unreported_and_figure_only`**:
   - Preserve both sides of any Abstract/Text vs. Table or Main vs. Supplement discrepancy with `[CONFLICT_IN_SOURCE]`.
   - Distinguish absent items (`[NOT_REPORTED]`) from figure-only/unreadable items (`[FIGURE_ONLY_UNREADABLE]` / `[UNREADABLE_SCAN]`).
5. **Set final honest `status`** (`completed` if all readable sources processed; `partial` if scanned/garbled/unsupported files blocked portions; `insufficient_evidence` if source lacks requested material) and populate `extra_contract_fields` if `/input/case.json` defines domain-specific contract keys.

### Stage 4 — Deterministic Normalization, Cross-Check & Artifact Export

Run Script 2 on `/app/work/extraction_draft.json` to normalize values, run cross-source consistency checks, and generate all four deliverables under `/app/output/`:

```bash
python3 /skills/weekly-skill/scripts/claim_record_builder.py \
  --source-index /app/work/source_index.json \
  --case-brief /app/work/case_brief.json \
  --draft /app/work/extraction_draft.json \
  --out-json /app/output/claims_and_data.json \
  --out-csv /app/output/extracted_data.csv \
  --out-md /app/output/extraction_report.md \
  --out-result /app/output/result.json
```

Review any printed builder alerts (`cite=...`, `hedge=...`, `unit=...`, `cond=...`) in `/app/output/claims_and_data.json["quality_checks"]`.

### Stage 5 — Independent Strict Grounding Verification & Repair

Run Script 3 to independently verify every locator, verbatim quote, number, unit, error bar, p-value, sample size, attribution boundary, experimental condition, CSV hygiene rule, target-field coverage, and Harbor `output_contract` key:

```bash
python3 /skills/weekly-skill/scripts/extraction_grounding_verify.py \
  --source-index /app/work/source_index.json \
  --case-json /input/case.json \
  --claims-json /app/output/claims_and_data.json \
  --csv /app/output/extracted_data.csv \
  --result-json /app/output/result.json \
  --out-audit /app/work/verification_audit.json
```

- **Exit code `0` (`PASS`)**: All grounding, anti-hallucination, CSV, and Harbor contract checks succeeded.
- **Exit code `2` (`FAIL`)**: Read `/app/work/verification_audit.json`, fix every reported violation in `/app/work/extraction_draft.json` (never silence the verifier!), re-run Stage 4 and Stage 5 until `error_count == 0`.

## 4. Exception & Boundary Handling Matrix

| Failure / Edge Scenario | Automatic Detection | Required Disposition & Tag |
|---|---|---|
| Scanned PDF (no text layer) | `claim_data_index.py` checks `<30` alnum chars + images; attempts `pdftoppm` + `tesseract` fallback (`--ocr-pages`) | If OCR succeeds, mark `extraction_method: "ocr_tesseract"` + uncertainty note. If OCR unavailable/fails, mark `status: "extraction_failed"`, tag `[UNREADABLE_SCAN]`, never guess text. |
| CID / PUA / Replacement garble (`(cid:N)`, `U+E000..F8FF`, `\ufffd`) | Flagged in `garbled_paragraphs` with exact page & `paragraph_id` | Do not guess garbled numbers or units; mark affected fields `extraction_failed` and cite garbled paragraph locator in `uncertainty`. |
| Cross-page or merged-cell table (`Table 2 (continued)`, `colspan`/`rowspan`) | Automatically stitched into one `table_id` (`is_cross_page: true`) preserving per-row `page` | Extract rows under unified headers while retaining exact per-row `page`, `row_index`, and `col_index`. |
| Figure-only metric ("as shown in Fig. 3b", no printed number) | Flagged in `figure_only_candidates`; Script 3 blocks ungrounded figure-only numbers (`FABRICATED_FIGURE_ONLY_VALUE`) | Set `status: "extraction_failed"`, `scalar: null`, `raw_value: "[FIGURE_ONLY_UNREADABLE]"`, cite `figure_id` + referencing `paragraph_id`. |
| Abstract/Text vs. Table or Main vs. Supplement discrepancy | Flagged in `cross_source_conflict_hints` and Script 2 conflict detector | Set `status: "source_conflict"`, tag `[CONFLICT_IN_SOURCE]`, record BOTH values and both locators; distinguish rounding vs. material conflict. |
| Missing unit or ambiguous `±` error bar | Flagged by Script 2 `missing_unit_warnings` / `missing_error_type_warnings` | Preserve verbatim value; set `unit: "[NOT_REPORTED]"` or `error_type: "[ERROR_TYPE_NOT_REPORTED]"` — never invent units or assume `±` means SD. |
| Target field genuinely absent in paper | Zero grounded matches after checking body, tables, captions, and supplements | Set `status: "not_reported"`, `scalar: null`, `raw_value: "[NOT_REPORTED]"` — NEVER coerce to `0`. |
| Non-PDF input (`.md`, `.tex`, `.xml`, `.docx`, `.csv`) | `is_pdf: false` recorded in `source_index.json`; Script 3 fails on `FABRICATED_PAGE_ON_NON_PDF` | Keep `page: null`; cite `section_id`, `paragraph_id`, `table_id:row:col`, or `line_range`. |
| Missing optional PDF packages (`fitz`, `pdfplumber`, `pypdf`) | Graceful cascade `pymupdf -> pdfplumber -> pypdf -> pdftotext` | Falls back automatically without crashing; if zero PDF parsers exist, records honest `extraction_failed` + runtime warning. |
| Unsupported format or permission error | Caught per-file in `claim_data_index.py` | Records file status (`unsupported_format` / `permission_denied`) in `sources` and `uncertainty`; continues indexing remaining files. |
