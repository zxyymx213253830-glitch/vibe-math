---
name: grounded-academic-paper-writer
description: >-
  End-to-end grounded academic manuscript drafting, revision, formatting, bilingual IMRaD
  structuring, bibliography verification, and three-way fact-consistency auditing. Indexes
  heterogeneous research materials (CSV/TSV/JSON/YAML/log/code/BibTeX/RIS/MD/TXT/TEX/PDF/DOCX/images),
  enforces cross-section IMRaD coherence (Title-Abstract-Introduction-Methods-Results-Discussion-Conclusion),
  and strictly verifies every reported number, baseline delta, hyperparameter, p-value, figure/table
  reference, and citation against /input/ with zero fabrication.
---

# Grounded Academic Paper Writing Skill (`w4_paper_write`)

> **Core Principle**: Produce complete, publication-ready, directly editable academic manuscripts **while preserving verifiable source provenance** (*写得实、引得对、全得起来、改得动*). Every quantitative value, delta, hyperparameter, statistical test, figure/table caption, and citation MUST trace to `/input/`. Anything missing, contradictory, or unverified MUST be explicitly tagged — **never fabricated**.

---

## 1. Harbor Runtime Contract (Non-Negotiable)

| Runtime Path / Limit | Requirement |
|---|---|
| Skill install root | `/skills/weekly-skill/` (scripts under `/skills/weekly-skill/scripts/`, resources under `/skills/weekly-skill/resources/`) |
| Authoritative inputs | `/input/case.json`, `/input/task.md`, and all actual source files under `/input/`. Read real files — NEVER guess contents from filenames or potentially inaccurate metadata/domain labels. PDFs have no pre-extracted answer layer. |
| Scratch workspace | `/app/work/` (`case_brief.json`, `materials_index.json`, `imrad_audit.json`, `verification_report.json`) |
| Final deliverables | `/app/output/`: editable manuscript (`manuscript.md` and/or `.tex`/`.docx` per `task.md`/`case.json`), `evidence_ledger.json`, and `result.json` |
| `result.json` contract | Must include verbatim `case_id` from `/input/case.json`, **every** required `output_contract` field, plus honest `status` (`completed`/`partial`/`blocked`), `sources`, `uncertainty`, `change_records`, `human_review_items`, `missing_in_source`, `conflicts`, and `artifact_paths`. |
| Visual previews | Whenever `.docx`, `.pptx`, `.xlsx`, or `.tex` is produced as an editable artifact, render real `.pdf`/`.png` previews via `soffice`/`pdflatex`/`pdftoppm` if available; if a renderer is unavailable in the container, state so honestly in `uncertainty`. |
| Budget discipline | **64 model requests**, **900 seconds**, **16,384 tokens/response** (including reasoning). **Save an honest Stage-2 `partial` checkpoint to `/app/output/result.json` early**, then upgrade iteratively to `completed`. |

---

## 2. Canonical Honesty & Uncertainty Markers

Never silently fill missing scientific facts, error bars, sample sizes, DOIs, or figure captions. Use these exact machine-verifiable tags:

- `[MISSING_IN_SOURCE:<field>]` — Required metric, unit, sample size `n`, error bar (`± SD/CI`), hyperparameter, figure caption, bibliography DOI, or declaration (Ethics/Data Availability) is absent from `/input/`.
- `[NEEDS_CITATION]` — Background or comparative claim needs a literature reference not present in `/input/` bibliography.
- `[CONFLICT_IN_SOURCE]` — Two or more `/input/` files disagree on a number, parameter, or protocol detail (cite both locators in `conflicts` and `human_review_items`).
- `[UNVERIFIED]` — External publication metadata or full-text claim alignment could not be verified from provided files.
- `[UNREADABLE]` — A scanned PDF page, garbled CID/PUA formula, or corrupted binary could not be extracted cleanly.

---

## 3. Five-Stage Deterministic Workflow

### Stage 1 — Multi-Format Materials Intake & Conflict Discovery (Budget: ~1–2 tool calls)

Run Script 1 first on `/input` to build the complete indexed evidence base without guessing from filenames:

```bash
python3 /skills/weekly-skill/scripts/manuscript_materials_intake.py \
  --input-dir /input \
  --work-dir /app/work
```

Inspect `/app/work/case_brief.json` and `/app/work/materials_index.json`:
1. Confirm verbatim `case_id`, `required_output_fields`, `language` (`en`/`zh`/`bilingual`), `venue`, `citation_style`, `word_limit`, `target_format`, and `required_sections`.
2. Read the exact extracted `tables`, precomputed `computed_deltas`, `parameters`, `bibliography` (plus `bib_audit` duplicates & missing DOIs), `figures_and_tables`, `conflicts`, and `missing_signals`.
3. Read key raw notes/drafts directly when prose nuance matters, always cross-checking numbers against `materials_index.json`.

### Stage 2 — Early Checkpoint & IMRaD Outline Lock (Budget: 1 tool call)

Immediately initialize an honest `partial` `/app/output/result.json` before drafting, so runtime timeouts never yield a missing or invalid contract:

```bash
python3 /skills/weekly-skill/scripts/imrad_coherence_audit.py \
  --materials-index /app/work/materials_index.json \
  --case-brief /app/work/case_brief.json \
  --init-checkpoint /app/output/result.json \
  --output /app/work/imrad_audit.json
```

Load structural standards from:
- `/skills/weekly-skill/resources/imrad_writing_rubric.json`
- `/skills/weekly-skill/resources/imrad_manuscript_template.md`

Map every section (`Title -> Abstract -> Introduction Contributions -> Methods -> Results -> Discussion -> Limitations -> Conclusion -> Declarations -> References`) to exact locators in `materials_index.json`.

### Stage 3 — Grounded Manuscript Drafting / Revision & Evidence Ledger Construction

Produce the directly editable deliverable(s) under `/app/output/` (e.g., `/app/output/manuscript.md`, plus `.tex`/`.docx` if specified by `task.md`/`case.json`):

1. **写得实 (Grounded Facts)**: Copy numbers, units, sample sizes (`n`), error bars (`± SD/CI`), and `p`-values strictly from `materials_index.json` or verified `computed_deltas`. Never round away contradictions or invent missing baselines.
2. **引得对 (Accurate Citations)**: Cite ONLY entries present in `materials_index.json["bibliography"]` using uniform style (`APA`, `IEEE`, `Nature`, `GB/T 7714`, `Chicago`, or `BibTeX`). Match author surname, year, venue, and DOI verbatim; mark missing DOIs with `[MISSING_IN_SOURCE:doi_<key>]` and unsupported literature claims with `[NEEDS_CITATION]`.
3. **全得起来 (Complete IMRaD Structure)**: Cover every section, table, figure, and declaration required by `case_brief.json`. Ensure every contribution listed in Introduction is implemented in Methods and empirically evaluated in Results. Include concrete, study-specific Limitations.
4. **改得动 (Editable & Traceable)**: Preserve Markdown/LaTeX heading hierarchy, sequential Figure/Table/Equation numbering, clean editable tables, and write `/app/output/evidence_ledger.json`:
   ```json
   {
     "case_id": "<verbatim case_id>",
     "claims": [
       {
         "claim_id": "C001",
         "section": "Abstract, Results (Table 1)",
         "claim_text": "Proposed method achieved 91.2 ± 0.4% accuracy (+3.4 pp over Baseline, p = 0.002).",
         "source_locators": ["results.csv:row3", "results.csv:row3-vs-row2"],
         "evidence_type": "data",
         "verification_status": "verified"
       }
     ]
   }
   ```
5. **Rendered Previews (when Office/LaTeX requested)**: If generating `.docx` or `.tex`, run `soffice --headless --convert-to pdf` / `pdflatex` + `pdftoppm -png -r 150` into `/app/output/` and list both editable files and previews in `artifact_paths`.

### Stage 4 — Deterministic IMRaD Coherence & Prose Quality Audit

Run Script 2 on the drafted manuscript:

```bash
python3 /skills/weekly-skill/scripts/imrad_coherence_audit.py \
  --manuscript /app/output/manuscript.md \
  --materials-index /app/work/materials_index.json \
  --case-brief /app/work/case_brief.json \
  --rubric /skills/weekly-skill/resources/imrad_writing_rubric.json \
  --output /app/work/imrad_audit.json \
  --strict
```

Inspect `/app/work/imrad_audit.json` and repair EVERY error/warning:
- `abstract_results_metric_mismatch` / `conclusion_results_metric_mismatch` -> align Abstract/Conclusion verbatim with Results.
- `unsupported_contribution` -> either ground the contribution in Methods & Results from `/input/` or remove/scope down the Introduction claim.
- `dangling_cross_reference` / `orphan_figure_or_table` -> fix numbering and ensure every cited Fig/Table/Eq has a grounded caption.
- `causal_overclaim` / `superlative_overclaim` / `cliche_prose` -> replace promotional or causal language with precise observational/empirical phrasing.
- `missing_limitations` / `missing_uncertainty_reporting` / `mixed_citation_styles` -> add concrete limitations, report source error bars (or `[MISSING_IN_SOURCE:...]`), and unify citation style.

Record every edit round in `result.json["change_records"]`.

### Stage 5 — Independent Grounding & Output Contract Verification

Upgrade `/app/output/result.json` with final `status` (`"completed"` if all contract deliverables are fulfilled; `"partial"` with explicit `uncertainty` if essential source materials were genuinely missing/unreadable), verbatim `case_id`, all original `output_contract` fields, `sources`, `uncertainty`, `change_records`, `human_review_items`, `missing_in_source`, `conflicts`, and `artifact_paths`.

Run Script 3 as the final zero-fabrication gate:

```bash
python3 /skills/weekly-skill/scripts/manuscript_grounding_verify.py \
  --manuscript /app/output/manuscript.md \
  --materials-index /app/work/materials_index.json \
  --result-json /app/output/result.json \
  --case-json /input/case.json \
  --evidence-ledger /app/output/evidence_ledger.json \
  --imrad-audit /app/work/imrad_audit.json \
  --output /app/work/verification_report.json \
  --strict
```

Do NOT declare completion until `[GROUNDING VERIFY PASS]` reports `errors=0`. If an error is genuine missing source data rather than a drafting slip, replace the unsupported claim with `[MISSING_IN_SOURCE:<field>]` or `[NEEDS_CITATION]`, update `result.json["human_review_items"]`, and re-verify until `errors=0`.

---

## 4. Exception & Boundary Handling Matrix

| Condition / Failure Mode | Detection Mechanism | Mandatory Handling |
|---|---|---|
| Raw image file without caption (`fig1.png` only) | `materials_index.missing_signals` (`figure_caption_*`) | Reference filename/dimensions only; write `[MISSING_IN_SOURCE:figure_1_caption]` — NEVER invent visual curves or numbers. |
| Cross-file numeric/parameter conflict (`notes.md` vs `results.csv`) | `materials_index.conflicts[]` | Report primary tabular value, explicitly insert `[CONFLICT_IN_SOURCE]` citing both locators, and add entry to `result.json["conflicts"]` & `human_review_items`. |
| Incomplete bibliography (missing DOI/venue) or duplicate bib entries | `materials_index.bib_audit` | Deduplicate in References; NEVER fabricate a DOI — tag `[MISSING_IN_SOURCE:doi_<key>]` or `[UNVERIFIED]`. |
| Full text of cited reference unavailable (only `.bib`/abstract provided) | Intake metadata inspection | Restrict claim to title/abstract scope available in `/input/`; flag deeper claims `[UNVERIFIED]` in `human_review_items`. |
| Unrecognized / custom citation format in `task.md` | `case_brief.citation_style` | Follow explicit example in `task.md` if provided; otherwise default cleanly to APA (EN) or GB/T 7714 (ZH) and disclose choice in `uncertainty`. |
| Oversized input file (`> 200,000` chars) | `intake_warnings` (`TRUNCATED_BY_INTAKE_LIMIT`) | Re-run intake with larger `--max-file-chars` if needed or inspect targeted slices; log exact line coverage in `uncertainty`. |
| Scanned PDF or CID/PUA garbled math | `materials_index.intake_warnings` (`[UNREADABLE:...]`) | Do not guess garbled symbols; run `tesseract` if installed, else tag `[UNREADABLE:page_X]` and record in `uncertainty`. |
| Wrong domain label in `case.json` vs actual `/input/` files | Content inspection vs `case_brief.venue` | Trust actual source files as ground truth; note metadata mismatch in `uncertainty`. |
| Missing optional renderer (`soffice`/`pdflatex`/`pdftoppm`) | `materials_index.runtime_capabilities` | Deliver clean editable `.md`/`.tex`/`.docx` and explicitly document missing preview binary in `uncertainty` without fabricating preview files. |
| Approaching 64-request or 900s budget | Stage-2 early checkpoint active | Keep `/app/output/result.json` honest (`status: "partial"`), run Script 3 on current manuscript, and list unfinished sections in `uncertainty`. |
