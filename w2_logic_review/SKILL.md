---
name: w2-logic-review
description: >-
  Evidence-anchored scientific paper logic and argumentation reviewer. Extracts sentence-level
  claims, epistemic attributions, method assumptions, and quantitative tables from actual
  manuscripts (PDF/LaTeX/Markdown/XML/TXT/JSON), audits RQ-to-Results alignment, inferential
  leaps, modality inflation, scope overgeneralization, and table-text contradictions without
  planting false defects, and verifies quote/locator grounding and output_contract compliance.
---

# Scientific Paper Logic & Argumentation Review Skill (`w2-logic-review`)

## 1. Mission & Explicit Scope Boundaries

This Skill performs a **source-bound, verifiable logical and argumentation audit** of scientific manuscripts across six official review dimensions (`factual_grounding` 事实核验, `citation_support` 引用支持, `method_design` 方法设计, `statistical_reporting` 统计报告, `argument_chain` 论证链, `academic_norms` 学术规范) and five core directions:

1. **Claim & Attribution Extraction**: Extract research questions, hypotheses, method assumptions, evidence items, findings, conclusions, contributions, limitations, and discourse markers with sentence-level locators while strictly separating `author_claim` from `cited_other`, `hypothetical_assumption`, `intentional_control`, and `limitation_caveat`.
2. **Evidence Support Audit**: Verify whether each claim and contribution is backed by internal results/tables or cited literature, and whether evidence strength matches claim modality.
3. **Inferential Chain Integrity**: Detect correlation-to-causation escalation, narrow-scope-to-universal overgeneralization, circular reasoning cues, dropped methodological assumptions, and missing alternative explanations.
4. **Cross-Section & Table-Text Coherence**: Verify RQ/Introduction promises against Methods/Results delivery, Abstract against Body/Conclusion claims, and Table quantitative values/directions against prose assertions across the full un-truncated manuscript.
5. **Explainable 3-Axis Severity & Sentence-Level Revisions**: Calibrate every issue on three explicit axes (`affects_main_conclusion`, `remediability`, `affects_reproducibility_or_validity`), classify into `factual_error` / `insufficient_evidence` / `normative_issue` / `advisory_suggestion`, and output concrete sentence-level edit or evidence instructions.

### Explicitly Out of Scope (Never Confuse with Logic Defects)
- Prose polishing, grammar, or stylistic language optimization
- Plagiarism detection or academic misconduct adjudication
- Reference formatting style punctuation checks (APA/IEEE/MLA)
- Raw data re-analysis or statistical recomputation from raw datasets
- Journal selection or submission strategy advice

---

## 2. Harbor Runtime Contract & Execution Budget Discipline

Follow every contract rule strictly at runtime:

- **Skill installation root**: `/skills/weekly-skill`
  - CLI scripts: `/skills/weekly-skill/scripts/argument_graph_extract.py`, `/skills/weekly-skill/scripts/logic_chain_audit.py`, `/skills/weekly-skill/scripts/logic_review_verify.py`
  - Reusable assets: `/skills/weekly-skill/resources/argument_audit_rubric.json`, `/skills/weekly-skill/resources/logic_review_template.md`
- **Inputs**: Always read actual files under `/input/` — `/input/case.json`, `/input/task.md`, and all actual manuscript/material files (`.pdf`, `.tex`, `.md`, `.txt`, `.xml`, `.html`, `.docx`, `.csv`, `.tsv`, `.json`). Never assume source content from filenames, metadata labels, or prior expectations; PDFs arrive without a pre-extracted answer layer.
- **Scratch workspace**: Write all intermediate artifacts under `/app/work/`:
  - `/app/work/case_brief.json`
  - `/app/work/argument_index.json`
  - `/app/work/logic_audit.json`
  - `/app/work/verify_report.json`
- **Final deliverables**: Write under `/app/output/`:
  - `/app/output/result.json`: MUST preserve verbatim `case_id` and EVERY required field declared in `/input/case.json`'s `output_contract`, plus honest `status`, `sources`, `uncertainty`, and `change_records`.
  - `/app/output/logic_review_report.md`: Structured human-readable review matching `result.json` verbatim.
- **Budget & Early Checkpointing**: Execution budget is **64 model requests, 900 seconds, 16384 tokens per response (including reasoning)**. Run Stage 1 and Stage 2 immediately (usually <= 3 tool calls and < 15 seconds) and invoke `--init-checkpoint /app/output/result.json` in Stage 2 so a schema-valid, honest `partial` deliverable exists on disk early, then refine incrementally in Stage 3 and verify in Stage 4.
- **Zero-Planted-Defect Rule**: **Never force or plant defect verdicts when an argument chain is sound.** If a manuscript is logically coherent, report `issues: []`, set `overall_assessment: "logically_coherent_no_verified_flaws"`, and explicitly document all verified intact chains in `verified_chains` and protected non-defect contexts in `suppressed_false_positives`.

---

## 3. Four-Stage Deterministic + Semantic Review Workflow

### Stage 1 — Full-Document Ingestion & Structural Argument-Spine Extraction
Run Script 1 to inspect `/input/case.json`, `/input/task.md`, and every actual source file under `/input/` with multi-backend PDF/OCR/LaTeX/XML fallback and fine-grained sentence/table indexing:

```bash
python3 /skills/weekly-skill/scripts/argument_graph_extract.py \
  --input-dir /input \
  --work-dir /app/work \
  --case-json /input/case.json \
  --task-md /input/task.md \
  --max-ocr-pages 20 \
  --ocr-lang eng+chi_sim
```

**Inspect immediately**:
- Read `/app/work/case_brief.json` to confirm verbatim `case_id`, `required_contract_fields`, `task_checklist`, and `ingest_errors`.
- Check `coverage` in `/app/work/argument_index.json` (`is_complete_text`, `empty_or_scanned_pages`, `garbled_pages`, `truncation_detected`, `missing_core_sections`). If any page failed extraction or was truncated, you MUST NOT claim full-paper verification.

### Stage 2 — Deterministic Logic-Chain Audit & Early Checkpoint
Run Script 2 to execute deterministic cross-section alignment, modality-inflation, scope-overgeneralization, table-text contradiction, assumption-fidelity, circularity, and citation-boundary checks, while saving an honest early checkpoint to `/app/output/result.json`:

```bash
python3 /skills/weekly-skill/scripts/logic_chain_audit.py \
  --argument-index /app/work/argument_index.json \
  --case-brief /app/work/case_brief.json \
  --out /app/work/logic_audit.json \
  --rubric /skills/weekly-skill/resources/argument_audit_rubric.json \
  --init-checkpoint /app/output/result.json
```

**What Script 2 deterministically guarantees**:
- Protects `cited_other`, `hypothetical_assumption`, and `intentional_control` sentences (and control/ablation table rows) from false-positive self-contradiction flags, logging them in `suppressed_false_positives`.
- Flags verifiable logic gaps with exact `premise` and `conclusion_or_claim` verbatim quotes + sentence/table locators + 3-axis `severity_rationale` + concrete sentence-level `revision_suggestion`.
- Writes an honest `status: "partial"` checkpoint to `/app/output/result.json` preserving verbatim `case_id` and all `output_contract` fields.

### Stage 3 — Targeted Semantic Deepening & Final Deliverable Assembly
Read `/app/work/logic_audit.json`, `/app/work/argument_index.json` (sections, spine, tables), and `/skills/weekly-skill/resources/logic_review_template.md`, then perform deep domain-aware review:

1. **Adjudicate every deterministic finding from Stage 2**:
   - Confirm genuine logic defects and refine their `gap_mechanism` and `revision_suggestion` with exact manuscript context (never alter verbatim quotes or locators!).
   - If a Stage-2 finding is genuinely invalidated by subtle semantic context in the manuscript, remove it from `issues` AND record the exact evidence-based justification under `adjudicated_dismissals` (so Stage 4 verifies no finding was silently dropped).
2. **Audit subtle semantic logic gaps not reducible to lexical cues**:
   - Implicit methodological mismatches (e.g., metric operationalization does not measure the claimed construct, target leakage, invalid experimental control comparison, non-sequitur step in a multi-sentence proof/argument).
   - Every semantic issue you add MUST cite real verbatim text and exact `sentence_id`/`table_id` locators from `/app/work/argument_index.json`, specify all 3 severity axes, classify into the 4 categories & 6 dimensions, and give a concrete sentence-level revision.
   - Check every item in `case_brief.json["task_checklist"]` so no case-specific review facet is missed.
3. **Preserve Zero-Planted-Defect Calibration**:
   - If the paper is logically coherent after both Stage 2 and Stage 3 inspection, keep `issues: []`, populate `verified_chains`, and NEVER invent a minor nitpick or reject verdict to look thorough.
4. **Write finalized deliverables**:
   - Update `/app/output/result.json` with `status: "completed"` (or `"partial"` / `"needs_review"` if coverage gaps or unresolved external refs restrict completeness), verbatim `case_id`, all `output_contract` fields, updated `uncertainty`, and an appended `change_records` entry.
   - Write `/app/output/logic_review_report.md` following `/skills/weekly-skill/resources/logic_review_template.md`, ensuring every `issue_id`, locator, and verbatim blockquote matches `/app/output/result.json` and `/app/work/argument_index.json`.

### Stage 4 — Strict Grounding, Anti-Hallucination & Contract Verification
Run Script 3 in `--strict` mode before concluding:

```bash
python3 /skills/weekly-skill/scripts/logic_review_verify.py \
  --argument-index /app/work/argument_index.json \
  --logic-audit /app/work/logic_audit.json \
  --result-json /app/output/result.json \
  --report-md /app/output/logic_review_report.md \
  --case-json /input/case.json \
  --out /app/work/verify_report.json \
  --strict
```

- **If exit code != 0**: Read `/app/work/verify_report.json`, fix every reported `ERROR` (and `WARN` in strict mode) — such as quote mismatch, wrong page/section locator, coarse section-only locator, fabricated number, vague revision text, false-positive attribution misread, forced reject on clean paper, or missing `output_contract` field — update `change_records`, and re-run Stage 4 until `verdict == "PASS"`.

---

## 4. Honest Uncertainty & Status Tagging Rules

Use these standardized tags whenever information is missing, unreadable, or externally bounded — never guess or invent content:

| Marker | Meaning & Required Action |
|---|---|
| `[NOT_REPORTED]` | Information absent from all files in `/input/`. Record verbatim instead of guessing. |
| `[UNVERIFIED_EXTERNAL_REF]` | Claim depends on an external cited paper not provided in `/input/`. Place in `needs_review_items`, NOT `factual_error`. |
| `[UNREADABLE]` | PDF page is image-only without OCR, file is corrupted, or CID/PUA glyphs are garbled. Place in `unchecked_items` and `uncertainty`. |
| `[NEEDS_VERIFICATION]` | Derived metric or cross-section ambiguity cannot be confirmed solely from extracted text/tables. Place in `needs_review_items`. |

---

## 5. Exception & Boundary Handling Matrix

| Condition / Failure Mode | Detection Signal | Required Honest Handling |
|---|---|---|
| **Scanned PDF / Image-Only Pages** | `coverage.empty_or_scanned_pages` non-empty after OCR fallback | Mark affected pages `[UNREADABLE]` in `unchecked_items`; set `status: "partial"` or `"needs_review"`; never claim full-paper audit. |
| **Garbled Math / CID / PUA Glyphs** | `coverage.garbled_pages` non-empty | Flag affected pages `[UNREADABLE]` in `unchecked_items` and avoid making numerical contradiction claims from garbled equations. |
| **Truncated Long Manuscript** | `coverage.truncation_detected == true` or `missing_core_sections` | Explicitly state truncated/missing scope in `unchecked_items` and `uncertainty`; bound cross-section gap verdicts to observed sections only. |
| **Corrupted / Unreadable File** | `ingest_errors` non-empty | Do not crash; record exact filename and error in `unchecked_items`; if zero text across all files, set `status: "failed"` and `overall_assessment: "unreviewable_no_extracted_text"`. |
| **External Citation Full Text Absent** | Claim relies solely on `[k]` / `(Author, Year)` not in `/input/` | Report under `needs_review_items` with `[UNVERIFIED_EXTERNAL_REF]`; only flag `factual_error` if manuscript contradicts itself or reference is unresolved. |
| **Cited Third-Party View / Intentional Control / Hypothetical** | `attribution` in `{cited_other, intentional_control, hypothetical_assumption}` | Exclude from author self-contradiction checks and log transparently under `suppressed_false_positives`. |
| **Clean, Logically Coherent Manuscript** | 0 confirmed defects across Stage 2 & Stage 3 | Report `issues: []`, `overall_assessment: "logically_coherent_no_verified_flaws"`, and list all intact chains in `verified_chains`. Never invent flaws. |
| **Custom `output_contract` Schema** | `case_brief.json["required_contract_fields"]` | Populate every declared contract key in `/app/output/result.json` (use `[NOT_REPORTED]` if genuinely unavailable) and verify with Stage 4. |
