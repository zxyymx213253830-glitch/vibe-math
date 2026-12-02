---
name: stat-methodology-review
description: >-
  Source-bound research methodology and statistical audit skill for peer-reviewable
  manuscript inspection across 5 core methodological facets (study design, variable
  definition, statistical methods, sample size/power, result reporting) and 6 broad
  audit facets (fact verification, citation support, method design, statistical
  reporting, inference chain, academic norms). Combines deterministic exact p-value
  recomputation (t, F, chi2, z, r), confidence interval and count/N arithmetic checks,
  anti-bias severity calibration, and automated quote/locator grounding verification.
---

# Research Methodology & Statistical Review Skill (`stat-methodology-review`)

## 1. Purpose & Strict Scope Boundaries

Use this skill to produce a reproducible, source-grounded, author-actionable **Methodology & Statistical Review Checklist** from actual scientific manuscripts and accompanying data/code files.

- **In Scope (5 Core + 6 Broad Review Facets)**:
  1. **Study Design** (`study_design`): design-to-question and causal-claim alignment, comparators/controls, randomization/blinding (only where applicable), confounding/bias control, prespecified endpoints.
  2. **Variable Definition** (`variable_definition`): operational definitions, measurement scales/units, cutoffs/transformations, variable-to-model compatibility, missing-data/outlier/exclusion handling.
  3. **Statistical Methods** (`statistical_methods`): test/model match to data structure and dependence (paired, longitudinal, clustered), distributional assumptions, multiplicity control, sensitivity checks, ML train/test leakage prevention.
  4. **Sample Size & Power** (`sample_size_power`): a priori power justification, enrolled-vs-analyzed participant flow, subgroup sum arithmetic (`sum(n_i) == N`), degrees-of-freedom coherence.
  5. **Result Reporting** (`result_reporting`): exact p-value recomputation (`t`, `F`, `chi2`, `z`, `r`), effect sizes and CI consistency, `k/N` percentage and guarded GRIM checks, table-vs-text consistency, reporting standards (CONSORT/STROBE/PRISMA/ARRIVE/TRIPOD where applicable).
  6. **Broad 6-Facet Coverage**: explicitly maps findings and passes across `fact_verification`, `citation_support`, `method_design`, `statistical_reporting`, `inference_chain`, and `academic_norms`.

- **Out of Scope (Do Not Perform)**:
  - External literature search or systematic literature review beyond provided `/input` files.
  - Full-text translation or prose/language polishing.
  - Ghostwriting editorial accept/reject verdicts or journal submission decisions.

---

## 2. Harbor Runtime Contract & Execution Discipline

When invoked inside the official evaluation harness, strictly obey these runtime rules:

1. **Read Actual Inputs First**:
   - Original task metadata and materials live at `/input/case.json`, `/input/task.md`, and source files under `/input/` (`.pdf`, `.tex`, `.md`, `.txt`, `.docx`, `.csv`, `.tsv`, `.json`, `.xml`, `.py`, `.r`).
   - Read actual file contents; **never assume scientific content from filenames or domain labels**.
   - PDF files are raw PDFs with no pre-extracted answer layer; inspect extraction warnings for scanned pages or garbled glyphs.
2. **Skill & Workspace Paths**:
   - Installed skill scripts: `/skills/weekly-skill/scripts/`
   - Reusable rubric and templates: `/skills/weekly-skill/resources/stat_review_rubric.json`, `/skills/weekly-skill/resources/review_templates.md`
   - Scratch/intermediate files: `/app/work/`
   - Final deliverables: `/app/output/result.json` and `/app/output/stat_review_report.md` (plus any case-specific artifact requested by `/input/task.md`).
3. **Output Contract**:
   - `/app/output/result.json` MUST preserve verbatim `case_id` from `/input/case.json` and populate **every required `output_contract` key**, plus honest `status`, `sources`, `uncertainty`, and `change_records`.
4. **Budget & Early Checkpointing**:
   - Execution budget: **64 model requests, 900 seconds, 16,384 tokens/response**.
   - Run Stages 1 and 2 immediately (2 tool calls) to emit an honest, source-grounded checkpoint at `/app/output/stat_review_report.md` and `/app/output/result.json` before spending requests on deep qualitative review.
   - Never fabricate missing software state, benchmark scores, citations, or scientific data.
5. **No Forced or Planted Defect Verdicts**:
   - Sound manuscripts must receive `pass` or `pass_with_minor_notes` with `0` `verified_error` items and explicit `sound_practice` documentation.
   - Never conflate "author did not report X" (`insufficient_evidence`, `[NOT_REPORTED]`) with "author made a mathematical/methodological error" (`verified_error`).

---

## 3. Four-Stage Executable Workflow

### Stage 1: Deterministic Intake & Source Indexing
Read `/input/case.json`, `/input/task.md`, and all actual source files under `/input/`, producing `/app/work/case_brief.json` and `/app/work/stat_index.json` with stable locators (`source_id`, `page`, `section_id`, `paragraph_id`, `table_id`, `line_start`):

```bash
python3 /skills/weekly-skill/scripts/stat_intake_extract.py \
  --input-dir /input \
  --work-dir /app/work
```

Inspect `/app/work/case_brief.json` immediately to verify:
- Exact `case_id` and all required `output_contract` fields.
- Case-specific review facets in `/input/task.md`.
- `extraction_health` and any `[UNREADABLE]` / OCR / garbled-glyph warnings.

### Stage 2: Deterministic Statistical Recomputation & Early Checkpoint
Run exact statistical recomputation (`t`, `F`, `chi2`, `z`, `r` with rounding-interval feasibility), CI consistency, `k/N` percentages, subgroup `N`/df arithmetic, guarded GRIM, table-vs-text cross-checks, and study-design-aware rubric evaluation — while emitting an early checkpoint to `/app/output/`:

```bash
python3 /skills/weekly-skill/scripts/stat_audit_engine.py \
  --work-dir /app/work \
  --rubric /skills/weekly-skill/resources/stat_review_rubric.json \
  --emit-draft-report /app/output/stat_review_report.md \
  --emit-draft-result /app/output/result.json
```

### Stage 3: Deep Source-Bound Qualitative Review & Schema Refinement
Using `/app/work/case_brief.json`, `/app/work/stat_index.json`, `/app/work/stat_audit.json`, and `/skills/weekly-skill/resources/review_templates.md`:
1. Read the full extracted sections/paragraphs and tables directly — do **not** rely solely on regex hits.
2. Verify every deterministic finding in `stat_audit.json` against surrounding prose context (e.g., confirm whether an apparent subgroup gap is explained two paragraphs later, or whether an apparently unadjusted test was pre-specified as the single primary endpoint). Log any adjustment in `change_records`.
3. Add domain-deep qualitative findings that regex cannot catch (e.g., mismatched outcome scale vs linear model, immortal-time bias, unmodeled clustering, selective outcome reporting between Methods and Results, logical gaps in the inference chain, or nuanced methodological strengths as `sound_practice`).
4. Ensure every single finding carries:
   - Exact `core_facet` and `broad_facet`
   - Calibrated `category` and `severity` (Section 4 below)
   - Valid `locator` (`source_id`, `page`/`section_id`/`paragraph_id`/`table_id`, `line_start`) and verbatim `quote` copied from the actual source
   - Concrete reasoning (`evidence`) and author-actionable `revision`
5. Ensure `/app/output/result.json` matches every custom field and structure specified in `/input/case.json`'s `output_contract` and `/input/task.md`, and update `/app/output/stat_review_report.md` consistently.

### Stage 4: Mandatory Grounding, Calibration & Contract Verification Gate
Before finishing, run the verification gate against the final `/app/output/result.json` and `/app/output/stat_review_report.md`:

```bash
python3 /skills/weekly-skill/scripts/review_grounding_verify.py \
  --result-json /app/output/result.json \
  --report-md /app/output/stat_review_report.md \
  --work-dir /app/work \
  --case-json /input/case.json \
  --out /app/work/grounding_audit.json
```

- If `verdict == "FAIL"`, inspect `/app/work/grounding_audit.json`, fix every ungrounded quote, invalid locator, ungrounded reported number, calibration violation, or missing `output_contract` key, and re-run Stage 4 until `PASS` (or `PASS_WITH_WARNINGS` only for justified non-fatal notes).

---

## 4. Calibrated Finding Taxonomy & Anti-Bias Rules

| Category (`category`) | Meaning | Allowed Severities | Mandatory Marker / Rule |
|---|---|---|---|
| `verified_error` | Mathematically, arithmetically, or logically contradicted by the source text itself | `critical`, `major`, `minor` | Must have verified locator + verbatim quote + concrete contradiction; **never** use for `[NOT_REPORTED]` omissions |
| `insufficient_evidence` | Required detail omitted from manuscript; prevents verification but does **not** prove error | `major`, `minor`, `info` | Must include `[NOT_REPORTED]` and explicitly distinguish omission from error |
| `reporting_standard` | Format or guideline gap (e.g., `p = 0.000`, missing df, missing software/effect size) | `major`, `minor`, `info` | Calibrate `p = 0.000` or minor omissions as `minor` |
| `advisory_suggestion` | Acceptable current practice that could optionally be strengthened | `minor`, `info` | **Never** `critical` or `major` |
| `needs_verification` | Ambiguous sidedness, scanned/garbled region, raw-data-dependent check, external citation | `minor`, `info` | Must include `[NEEDS_VERIFICATION]` or `[UNREADABLE]` |
| `sound_practice` | Verified methodological or statistical strength | `info` only | Document verified safeguards explicitly, especially on clean papers |

**Study-Design Applicability Rule**:
- Interventional RCT checks (randomization, allocation concealment, blinding) are `[NOT_APPLICABLE]` for observational cohorts, cross-sectional studies, meta-analyses, and ML benchmarks.
- ML train/test split and leakage checks apply to predictive/ML studies; clinical a priori power checks are `[NOT_APPLICABLE]` for pure ML benchmarks or meta-analyses.

---

## 5. Exception & Boundary Handling Matrix

| Condition / Edge Case | Detection Signal | Required Action & Honesty Tag |
|---|---|---|
| Scanned PDF pages or missing PDF/OCR backends | `<30` chars/page or no PDF parser in `available_backends` | Mark source `partial`/`unreadable`, tag `[UNREADABLE]`, propagate into `result.json["uncertainty"]`, never guess unseen values |
| Garbled formulas / CID / PUA glyphs | `(cid:N)`, PUA range `U+E000..F8FF`, or `U+FFFD` in `stat_index.json` | Tag affected equations/tables `[UNREADABLE]` or `[NEEDS_VERIFICATION]` |
| Missing pages or truncated/corrupted source files | Missing section/page jumps or 0-byte / binary files | Report exact readable span and set `status` to `partial_unreadable` or `partial_with_minor_notes` |
| Missing test `df`, missing SD/CI, or unreported methods | Extracted stat lacks `df` or check absent | Tag `[NOT_REPORTED]` as `reporting_standard` or `insufficient_evidence`; do **not** invent missing parameters |
| External citations not supplied in `/input/` | In-text citations without external PDFs | Tag `[NEEDS_VERIFICATION]` under `citation_support`; do **not** fabricate external paper claims |
| Mixed languages (e.g., Chinese + English manuscript) | Bilingual headings/terms | Handle seamlessly via UTF-8 bilingual patterns; match report language to `/input/task.md` |
| Missing optional Python libraries (`scipy`, `fitz`, etc.) | `available_backends` flags `false` | Pure-Python stdlib math (`reg_inc_beta`, `reg_inc_gamma_upper`, `erfc`) runs automatically with `<1e-9` accuracy; record backend in `stat_audit.json` |
| Clean, sound manuscript with no genuine defects | 0 `verified_error` findings | Report `status: "pass"` (or `pass_with_minor_notes`), enumerate `sound_practices`, and **never** invent defects |
