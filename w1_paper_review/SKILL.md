---
name: paper-quality-review
description: >-
  Evidence-bound, calibrated scientific paper quality review workflow with deterministic
  manuscript indexing, cross-section consistency auditing, and automated quote/locator/contract
  verification. Covers factual verification, citation support, methodology design, statistical
  reporting, argumentation logic, and academic norms with zero fabricated defects and explicit
  honesty tags ([NOT_REPORTED], [UNREADABLE], [NEEDS_REVIEW], [CITATION_SOURCE_UNAVAILABLE]).
---

# Scientific Paper Quality Review Skill (`paper-quality-review`)

## 1. Scope & Non-Goals

Use this Skill to conduct a rigorous, item-by-item, source-grounded quality review of scientific manuscripts and supporting materials across all six core facets:
1. **Factual Verification (`factual_verification` / 事实核验)**: Cross-section numeric consistency (Abstract vs Body vs Tables vs Figures vs Conclusion), sample size reconciliation, probability/metric bounds, table arithmetic, and terminology consistency.
2. **Citation Support (`citation_support` / 引用支持)**: In-text citation resolution against bibliography entries, uncited references, and claim-to-cited-source alignment whenever reference materials are provided (marking unbundled external citations honestly as `[CITATION_SOURCE_UNAVAILABLE]`).
3. **Methodology Design (`methodology_design` / 方法设计)**: Baselines/controls, sample size & sampling protocol, data split/leakage controls, evaluation metric validity, and ablations—strictly separating `method_flaw` from `incomplete_reporting`.
4. **Statistical Reporting (`statistical_reporting` / 统计报告)**: Uncertainty/dispersion (SD/SE/95% CI/IQR), statistical test backing for significance claims, and replication/random-seed transparency.
5. **Argumentation Logic (`argumentation_logic` / 论证链)**: Hypothesis-to-conclusion traceability, causal vs correlational claim calibration, universal/superlative overclaims, Introduction-to-Conclusion closure, and explicit limitations.
6. **Academic Norms (`academic_norms` / 学术规范)**: Section completeness, draft placeholder remnants, Table/Figure/Equation cross-reference integrity, data/code availability, ethics/IRB (when human/animal subjects apply), and conflict-of-interest disclosures—kept cleanly separated from scientific flaws.

**Explicitly Out of Scope**: Language polishing/rewriting, translation, plagiarism comparison, and journal typesetting.

---

## 2. Harbor Runtime Contract & Operational Invariants

- **Installed Skill path**: `/skills/weekly-skill` (scripts under `/skills/weekly-skill/scripts/`, rubric & template under `/skills/weekly-skill/resources/`).
- **Inputs**: Always read actual `/input/case.json`, `/input/task.md`, and every actual source file under `/input/` (`.pdf`, `.tex`, `.md`, `.txt`, `.xml`, `.json`, `.bib`, `.csv`, `.tsv`).
  - **Source-truth rule**: Actual input files and original manuscript text are the sole factual authority. Never infer or fabricate facts from filenames or potentially inaccurate domain labels (`实际输入文件和原论文是事实依据；不依据错误的领域标签补造数据`).
  - **PDF reality**: PDF inputs have no pre-extracted answer layer; rely on Script 1's multi-backend extractor (`pymupdf -> pdfplumber -> pypdf -> pdftotext -> pdftoppm+tesseract OCR`) and disclose unreadable pages honestly.
- **Working & Output directories**:
  - Scratch & intermediate artifacts go strictly in `/app/work/`.
  - Final deliverables go strictly in `/app/output/`:
    - `/app/output/result.json` containing verbatim `case_id` from `/input/case.json`, ALL fields required by `output_contract`, plus `status` (`completed` | `partial` | `blocked`), `sources`, `uncertainty`, and `change_records`.
    - `/app/output/review_report.md` following `/skills/weekly-skill/resources/review_report_template.md`.
- **Budget & Early Checkpointing**:
  - Execution budget: **64 model requests, 900 seconds, 16384 tokens/response**.
  - Save an honest `status: "partial"` checkpoint to `/app/output/result.json` immediately after Stage 2 (only 2 shell calls used!) so a contract-valid, source-grounded deliverable already exists before deep semantic review.
  - Reserve at least the last 3-5 requests for Stage 5 verification and final repair.
- **Zero Forced Defects Policy**:
  - Do NOT force or plant negative verdicts (`no forced or planted defect verdicts`).
  - If a manuscript is clean and internally consistent on a facet, report `verified_strengths` with exact locators and `0` defects for that facet.

---

## 3. Five-Stage Executable Workflow

### Stage 1 — Index Actual Inputs & Case Contract (Deterministic)

Run Script 1 to hash and parse all files under `/input/`, extract sections/paragraphs/metrics/claims/tables/figures/citations/statements with stable locators, and inspect `case.json` + `task.md`:

```bash
python3 /skills/weekly-skill/scripts/manuscript_evidence_index.py \
  --input-dir /input \
  --out-index /app/work/paper_index.json \
  --out-brief /app/work/case_brief.json \
  --max-ocr-pages 15
```

Immediately inspect `/app/work/case_brief.json` to confirm:
1. Exact verbatim `case_id` and every required field in `required_output_fields` / `output_contract_raw`.
2. Any `label_warnings` or `parse_warnings` (low-text pages, garbled glyphs, failed PDF reads).
3. Specific task facets or custom rubric requirements stated in `/input/task.md`.

### Stage 2 — Deterministic Consistency Audit & Early Checkpoint

Run Script 2 using the bundled rubric to detect cross-section numeric contradictions, impossible bounds, table arithmetic mismatches, dangling Table/Figure/Equation/Citation references, unsupported significance/causal overclaims, placeholders, and missing disclosures—and emit an honest early partial checkpoint:

```bash
python3 /skills/weekly-skill/scripts/paper_consistency_audit.py \
  --index /app/work/paper_index.json \
  --brief /app/work/case_brief.json \
  --rubric /skills/weekly-skill/resources/peer_review_rubric.json \
  --out-json /app/work/consistency_audit.json \
  --out-md /app/work/consistency_audit.md \
  --init-checkpoint /app/output/result.json
```

Read `/app/work/consistency_audit.md` and `/app/work/consistency_audit.json`.

### Stage 3 — Deep Semantic Source-Bound Reading (All Six Facets)

Read the indexed paragraphs/sections in `/app/work/paper_index.json` (and raw source text or rendered page PNGs via `pdftoppm` if any figure/table page had `LOW_TEXT_PAGE` or `GARBLED_GLYPHS`) to perform deep domain-level review beyond deterministic checks:
1. **Verify or dismiss every deterministic finding** from `consistency_audit.json`:
   - Confirm each `verified_defects` item in full context. If a deterministic flag is genuinely explained elsewhere in the text (e.g., weighted average or attrition), remove it from defects and log the exact justification in `change_records`.
2. **Audit deep scientific substance across all 6 facets**:
   - **Factual Verification**: Verify formulas, units, experimental conditions, table-to-text interpretations, and terminology consistency.
   - **Citation Support**: If reference sources are bundled under `/input/`, compare the cited work's actual claim against the manuscript's claim side-by-side (pairing `evidence_locator` + `secondary_locator`). If cited full text is absent, keep `[CITATION_SOURCE_UNAVAILABLE]` in `verification_gaps` and do NOT invent what the cited paper says.
   - **Methodology Design**: Inspect control validity, leakage risks, confounding, metric suitability, and baseline fairness—explicitly labeling `method_flaw` vs `incomplete_reporting`.
   - **Statistical Reporting**: Inspect test assumptions, multiple-testing corrections, sample power, and uncertainty interpretation.
   - **Argumentation Logic**: Trace assumptions -> methods -> results -> discussion -> conclusion; flag circularity, non-sequiturs, or extrapolation beyond data scope.
   - **Academic Norms**: Keep disclosure/formatting/norm items cleanly tagged `norm_compliance` so they never inflate scientific severity.
3. **Apply False-Positive Guardrails** (from `/skills/weekly-skill/resources/peer_review_rubric.json`):
   - Do NOT penalize theoretical/math papers for lacking datasets, random seeds, or train/test splits.
   - Do NOT penalize non-human/non-animal studies for lacking IRB approval.
   - Do NOT penalize venue formatting style differences or explicit author scope choices.

### Stage 4 — Draft Final Structured Deliverables

1. Write `/app/output/result.json` with:
   - Verbatim `case_id` and ALL keys required by `/input/case.json`'s `output_contract`.
   - `status`: `"completed"` (or `"partial"` if critical pages/tables were `[UNREADABLE]`, or `"blocked"` if primary source failed extraction).
   - `overall_assessment`: calibrated decision (`accept_or_minor_edits`, `minor_revision`, `major_revision`, `reject_or_major_rework`, or `blocked_or_partial`), exact counts, and neutral rationale.
   - `facet_coverage`: explicit status (`passed`, `issues_found`, `needs_review`, `not_applicable`) for all 6 facets plus any task-specific facets.
   - `verified_strengths`: positive evidence-backed items with `evidence_locator` and `verbatim_quote`.
   - `findings`: structured defect items, each containing `id`, `facet`, `issue_type` (`factual_error` | `insufficient_evidence` | `method_flaw` | `incomplete_reporting` | `logic_gap` | `norm_compliance` | `advisory_suggestion`), `severity` (`critical` | `major` | `minor` | `advisory`), `title`, `description`, `evidence_locator`, `verbatim_quote` (copied verbatim from `paper_index.json` OR explicit `[NOT_REPORTED]` justification for omissions), optional `secondary_locator`/`secondary_quote`, and concrete `actionable_fix`.
   - `verification_gaps`: every unverifiable/unreadable/unbundled item tagged with `[NEEDS_REVIEW]`, `[UNREADABLE]`, `[NOT_REPORTED]`, or `[CITATION_SOURCE_UNAVAILABLE]`.
   - `sources`, `uncertainty`, and `change_records`.
2. Write `/app/output/review_report.md` following `/skills/weekly-skill/resources/review_report_template.md`, ensuring every finding ID and locator aligns identically with `/app/output/result.json`.

### Stage 5 — Mandatory Grounding, Calibration & Contract Verification Gate

Run Script 3 to audit both `/app/output/result.json` and `/app/output/review_report.md` before finishing:

```bash
python3 /skills/weekly-skill/scripts/peer_review_verify.py \
  --result /app/output/result.json \
  --report-md /app/output/review_report.md \
  --index /app/work/paper_index.json \
  --audit /app/work/consistency_audit.json \
  --case /input/case.json \
  --out /app/work/verify_report.json
```

- If Script 3 exits with code `1`, inspect `/app/work/verify_report.json`, repair every blocking error (`HALLUCINATED_QUOTE`, `LOCATOR_MISMATCH`, `UNGROUNDED_METRIC_NUMBER`, `MISSING_CONTRACT_FIELD`, `CASE_ID_MISMATCH`, `SEVERITY_DECISION_MISCALIBRATION`, `HIDDEN_PARSE_LIMITATION`), and re-run Script 3 until `[PASS]` with `0` errors.

---

## 4. Exception, Boundary & Recovery Matrix

| Boundary / Failure Mode | Detection Signal | Required Handling |
|---|---|---|
| Scanned / image-only PDF page | `LOW_TEXT_PAGE` in `paper_index.json` | Script 1 attempts `pdftoppm + tesseract` OCR automatically; if OCR unavailable or poor, record `[UNREADABLE]` in `verification_gaps` & `uncertainty`, set `status: "partial"` if core results are unreadable. |
| Garbled math / CID / PUA glyphs | `GARBLED_GLYPHS` in `parse_warnings` | Do NOT guess formula symbols or digits; render page PNG if needed or tag affected equation/table as `[UNREADABLE]` / `[NEEDS_REVIEW]`. |
| Unbundled cited external papers | `reference_materials_available == []` | Audit structural citation resolution and internal consistency only; log `[CITATION_SOURCE_UNAVAILABLE]` in `verification_gaps` instead of fabricating cited paper claims. |
| Missing References section | `MISSING_REFERENCES_SECTION` | Flag major `insufficient_evidence` defect with locator of first in-text citation; do not fabricate bibliography entries. |
| Clean manuscript (zero major defects) | `major_defect_count == 0` | Report verified strengths with exact locators, `findings: []` (or only verified minor/advisory notes), and calibrated `accept_or_minor_edits` decision. Never invent defects. |
| Long manuscript (>30 pages) | High paragraph/token count | Rely on `paper_index.json` section/metric/claim index + `consistency_audit.json` to prioritize Abstract, Methods, Tables/Results, Discussion/Limitations, and Conclusion within the 64-request budget. |
| Custom `output_contract` keys | Non-standard keys in `/input/case.json` | Script 1 & 2 expose `required_output_fields`; preserve ALL required keys verbatim in `result.json` alongside canonical evidence fields, verified by Script 3. |
| Inaccurate domain label in `case.json` | Content diverges from label/filename | Trust actual parsed text in `paper_index.json`; note label discrepancy in `uncertainty` / `change_records` without fabricating domain data. |

---

## 5. Honesty & Uncertainty Tags

Use these standardized tags consistently across `result.json` and `review_report.md`:
- `[NOT_REPORTED]`: Information genuinely absent from the inspected manuscript (e.g., random seeds, limitations, data availability).
- `[MISSING_IN_SOURCE]`: Referenced artifact (table, figure, citation, appendix) missing from the provided source files.
- `[UNREADABLE]`: Page, scanned image, figure, or garbled equation that could not be reliably parsed.
- `[NEEDS_REVIEW]`: Ambiguous wording, attrition-adjusted count, or domain judgment requiring author/editor confirmation.
- `[CITATION_SOURCE_UNAVAILABLE]`: Cited external publication's full text was not supplied in `/input/`, preventing external claim verification.
