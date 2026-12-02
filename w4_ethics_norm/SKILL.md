---
name: academic-ethics-norm-compliance
description: >-
  Applicability-gated, evidence-bound scholarly ethics and compliance audit skill
  (学术规范与合规检查). Audits manuscripts, supplementary datasets, bibliographies,
  and author guidelines for human IRB/consent, clinical trial registration, animal
  IACUC/ARRIVE, biosafety, PII leaks, COI/funding contradictions, authorship/CRediT,
  AI disclosure, copyright/licensing, citation consistency, internal duplication,
  draft placeholders, and submission guide rules with strict anti-defamation and
  grounding verification.
---

# Academic Ethics, Integrity & Compliance Audit (`w4_ethics_norm`)

## 1. Harbor Runtime Contract & Scope Boundaries

- **Skill installation root**: `/skills/weekly-skill`
- **Inputs**: Read `/input/case.json` (`case_id`, `output_contract`), `/input/task.md`, and **all** actual manuscript, supplementary, tabular, bibliography, and guideline files under `/input/`. Never assume corpus contents or study type from domain labels alone.
- **Scratch directory**: `/app/work` (`compliance_index.json`, `case_brief.json`, `compliance_audit.json`, `draft_report.md`, `verify_report.json`).
- **Final deliverables under `/app/output/`**:
  - `/app/output/result.json`: MUST contain verbatim `case_id`, **every** required field in `/input/case.json`'s `output_contract`, plus honest `status`, `sources`, `uncertainty`, and `change_records`.
  - `/app/output/compliance_report.md`: Complete, evidence-bound human-readable compliance audit report.
  - `/app/output/compliance_findings.json`: Machine-readable list of typed findings with exact locators, quotes, severity, and remediation.
- **Execution budget discipline**: 64 model requests, 900s wall time, 16384 tokens/response. Always write a schema-valid early checkpoint at Stage 2 (`--init-checkpoint /app/output/result.json`) so honest partial results survive timeouts, then refine in Stage 3 and verify in Stage 4.
- **Explicit non-scope**: This skill does **not** perform ghostwriting, prose polishing, data re-analysis, experimental redesign, or formal legal/IRB/IACUC determinations.

---

## 2. Core Guardrails (Non-Negotiable)

1. **Zero False Misconduct Accusations (Anti-Defamation)**:
   - NEVER accuse authors of plagiarism, data fabrication, falsification, or scientific fraud unless directly proven by verifiable in-corpus evidence.
   - External bibliographic existence (CrossRef/PubMed) cannot be verified offline; mark it `[UNVERIFIED_EXTERNAL_LOOKUP_REQUIRED]` instead of claiming a reference is fabricated.
   - Phrase verified discrepancies neutrally (e.g., *"factual contradiction between 'no competing interests' at `paper.md:line_42` and commercial sponsor acknowledgment at `paper.md:line_48`"* or *"intra-manuscript duplicate prose block"*).
2. **Zero Forced or Planted Defect Bias**:
   - Clean, compliant manuscripts MUST receive `pass_no_verified_violations` and `compliant_practice` verdicts — never invent minor complaints just to look thorough.
   - Style preferences or discipline conventions MUST NOT be misclassified as ethics violations.
3. **Applicability-Gated Domain Evaluation**:
   - Evaluate human IRB/consent, clinical trial registration, animal IACUC/ARRIVE, and biosafety **ONLY** when triggered by actual body text or data tables (bibliography citations alone never trigger domain gates).
   - Pure theoretical mathematics, formal CS, or purely synthetic derivations MUST explicitly mark human IRB, clinical trial registration, animal IACUC, and biosafety as `not_applicable_to_study_type` (`[NOT_APPLICABLE]`).
4. **Strict 5-Category Verdict Taxonomy & 6-Level Severity Calibration**:
   - Categories: `verified_norm_violation` | `missing_mandatory_disclosure` | `ambiguous_needs_author_clarification` | `not_applicable_to_study_type` | `compliant_practice`.
   - Severities: `critical_blocker` | `major_disclosure_gap` | `minor_norm` | `advisory` | `compliant` | `not_applicable`.
5. **Honesty Markers**:
   - Use exact markers `[NOT_REPORTED]`, `[NOT_APPLICABLE]`, `[UNREADABLE_OR_SCANNED]`, `[MISSING_IN_SOURCE]`, `[UNVERIFIED_EXTERNAL_LOOKUP_REQUIRED]`, `[NEEDS_AUTHOR_CLARIFICATION]`.
   - Never fabricate approval numbers (`IRB-...`, `NCT...`, `IACUC-...`), grant IDs, URLs, verbatim quotes, or target journal limits (if no target guide is provided in `/input/`, report `target_journal_guide: [MISSING_IN_SOURCE]`).

---

## 3. Four-Stage Deterministic Workflow

### Stage 1 — Multi-Format Intake, Applicability Classification & Indexing

Run Script 1 first to deterministically parse `/input/case.json`, `/input/task.md`, and all corpus files (`.pdf`, `.tex`, `.md`, `.txt`, `.xml`/JATS, `.docx`, `.csv`, `.tsv`, `.json`, `.bib`):

```bash
python3 /skills/weekly-skill/scripts/compliance_intake_extract.py \
  --input-dir /input \
  --out-index /app/work/compliance_index.json \
  --out-brief /app/work/case_brief.json \
  --rubric /skills/weekly-skill/resources/ethics_compliance_rubric.json
```

Inspect `/app/work/case_brief.json` to confirm `case_id`, `output_contract_keys`, detected `study_profile_summary`, file parse statuses, and unreadable/uninspected items.

### Stage 2 — Applicability-Gated Audit & Early Checkpoint

Run Script 2 to execute all deterministic compliance checks (PII scan, applicability-gated IRB/consent/trial/IACUC/biosafety, COI-vs-funding contradiction, placeholder URLs, third-party figure attribution, citation-reference cross-check, internal duplication, draft placeholders, and target guide/double-blind checks) and save an immediate honest checkpoint:

```bash
python3 /skills/weekly-skill/scripts/ethics_norm_audit.py \
  --index /app/work/compliance_index.json \
  --out-audit /app/work/compliance_audit.json \
  --out-draft-md /app/work/draft_report.md \
  --rubric /skills/weekly-skill/resources/ethics_compliance_rubric.json \
  --init-checkpoint /app/output/result.json
```

### Stage 3 — Contextual Synthesis & Bespoke Task Facet Review

Read `/app/work/case_brief.json`, `/app/work/compliance_audit.json`, `/input/task.md`, and targeted segments in `/app/work/compliance_index.json` (by locator) to perform nuanced contextual checks that require semantic reading:
1. Check every specific review facet or question requested in `/input/task.md`.
2. Verify risk-benefit statements against actual methods/design (for human/animal studies).
3. Inspect subtle citation-to-claim alignment (e.g., over-claiming or citing a secondary reference for a primary statistic) — classify unverifiable external claims as `ambiguous_needs_author_clarification` rather than misconduct.
4. Inspect nuanced third-party figure/table captions, dataset licensing terms, or CRediT/AI disclosure nuances.
5. Follow `/skills/weekly-skill/resources/compliance_report_template.md` to write:
   - `/app/output/compliance_report.md` (include tailored `[AUTHOR_TO_FILL: ...]` declaration templates ONLY for actual gaps found)
   - `/app/output/compliance_findings.json` (complete typed findings array)
   - `/app/output/result.json` (update `status` from `"partial_checkpoint"` to `"completed"` or `"partial"`, populate ALL `output_contract` fields verbatim, record every Stage-3 change in `change_records`, and preserve honest `sources` and `uncertainty`).

### Stage 4 — Strict Independent Grounding & Anti-Defamation Verification

Run Script 3 with `--strict` before finishing:

```bash
python3 /skills/weekly-skill/scripts/compliance_grounding_verify.py \
  --index /app/work/compliance_index.json \
  --audit /app/work/compliance_audit.json \
  --report-md /app/output/compliance_report.md \
  --result-json /app/output/result.json \
  --findings-json /app/output/compliance_findings.json \
  --case-json /input/case.json \
  --rubric /skills/weekly-skill/resources/ethics_compliance_rubric.json \
  --out-verify /app/work/verify_report.json \
  --strict
```

If exit code is non-zero, read `/app/work/verify_report.json`, fix **only** the flagged errors (e.g., `INVALID_LOCATOR`, `UNGROUNDED_QUOTE`, `UNSUPPORTED_MISCONDUCT_ACCUSATION`, `FALSE_APPLICABILITY_VIOLATION`, `HALLUCINATED_IDENTIFIER`, `CONTRADICTS_CORPUS_DISCLOSURE`, `MISSING_OUTPUT_CONTRACT_KEY`), and re-run Stage 4 until `[VERIFY PASS]` with `errors=0`.

---

## 4. Exception & Boundary Handling Matrix

| Condition / Failure Mode | Required Handling |
|---|---|
| Scanned PDF page / failed PDF extraction | Script 1 tries `pymupdf -> fitz -> pdfplumber -> pypdf -> PyPDF2 -> pdftotext -> pdftoppm+tesseract`; remaining unreadable pages are flagged `[UNREADABLE_OR_SCANNED]` in `uncertainty` and `status` reflects partial inspection. |
| Binary image assets (`.png`/`.jpg`/`.tif`) | Indexed as `binary_image_uninspected`; report explicitly flags visual check required for image duplication or unredacted clinical faces without guessing image contents. |
| Missing target journal / conference guide | Record `target_journal_guide: [MISSING_IN_SOURCE]`; audit universal COPE/ICMJE/EQUATOR/NSFC norms only; NEVER fabricate word/page/reference limits. |
| Offline environment (no CrossRef/PubMed lookup) | Audit intra-document citation numbering, BibTeX keys, mixed styles, and metadata completeness; mark external reference existence `[UNVERIFIED_EXTERNAL_LOOKUP_REQUIRED]`. |
| Pure mathematics / theory / simulation paper | Trigger gate sets `human_ethics`, `clinical_trial_reg`, `animal_welfare`, `biosafety_dual_use` to `not_applicable_to_study_type` (`[NOT_APPLICABLE]`). |
| Clean, fully compliant manuscript | Report verified `compliant_practice` items with locators and overall verdict `pass_no_verified_violations`; do NOT force defects. |
| Restricted / sensitive PII found in dataset | Mask values in public summaries (`al***@mail.com`), cite exact `file:row:col` locator, classify as `verified_norm_violation` (`critical_blocker`), and provide de-identification remediation. |
| Corrupted or 0-byte input file | Log cleanly in `file_inventory` and `uncertainty`; continue auditing all readable files without crashing. |
