---
name: grant-writing-grounded-proposal
description: >-
  Source-grounded academic grant proposal authoring, alignment auditing, and citation/fact
  verification for NSFC, NIH, NSF, Horizon Europe, and organizer-workorder scientific writing
  cases (基金申请书写作). Enforces the four core standards (立得住 grounded rationale, 说得准
  contrastive innovation without hype, 对得上 1-to-1 Aim->WP->Method->Milestone->Deliverable->Budget
  alignment across all seven elements, and 查得到 three-level Paragraph->Element->Source traceability),
  exact Decimal budget/timeline arithmetic verification, External-Author vs Applicant attribution
  protection, and Harbor output_contract verification.
---

# Grounded Academic Grant Proposal Skill (`w2_grant_writing`)

## 1. Purpose, Scope & Non-Negotiable Grounding Rules

Use this skill whenever asked to draft, revise, align, or verify an academic grant proposal or grant chapter (立项依据, 科学问题, 研究目标, 研究内容, 特色与创新点, 技术路线与研究方案, 研究基础与可行性, 经费预算) from source papers, workorders, or project notes.

### Core Deliverable Standard
- Deliver **submission-ready prose chapters plus an explicit Element-to-Evidence Traceability Matrix** ("可直接进入申请书的章节稿＋要素对照说明") in `/app/output/`, NEVER high-level writing advice, bare bullet outlines, or generic boilerplate.
- Satisfy the **Four Core Pillars** verified across all **Seven Elements (`E1`..`E7`)**:
  1. **立得住 (Grounded Rationale)**: Argue why the scientific problem matters and why now from verified bottlenecks and quantitative observations in `/input/`, never from empty policy slogan stacking.
  2. **说得准 (Contrastive Innovation)**: Define exact technical differences against named prior works (`[SRC-xxxx]`)—what is new, why it is hard, and why it is feasible. Never use unverifiable superlatives (`首次提出`, `国际领先`, `填补空白`, `颠覆性`, `first ever`, `world-leading`, `revolutionary`, `paradigm shift`).
  3. **对得上 (1-to-1 End-to-End Alignment)**: Close the traceability graph across `Hypothesis/SQ -> Specific Aim (AIM-k) -> Work Package (WP-k) -> Method (MTD-k) -> Milestone (MS-k) -> Quantifiable Deliverable (DEL-k) -> Budget Item (BUD-k) -> Risk/Fallback (RSK-k)`. Never leave 3 Aims with 2 Routes or unlinked deliverables/budget items.
  4. **查得到 (Three-Level Provenance & Strict Attribution)**: Every claim, metric, citation, prior achievement, and budget number maps via `Paragraph -> Grant Element -> Exact Source Locator (SRC-xxxx, file:line/page)`.

### Absolute Anti-Fabrication & Attribution Guards
- **Actual files override labels**: Read actual files in `/input/` (including raw PDFs without pre-extracted text layers, `/input/case.json`, `/input/task.md`, and `/input/organizer-workorder.json`). Never fabricate domain data to match a misleading metadata label.
- **External Authors vs Applicant/PI**: If `/input/` contains external papers and NO verified applicant CV/preliminary-data record (including organizer-workorder cases stating external authorship), **NEVER attribute external papers or results to the applicant/PI**. Clearly mark external evidence as `[COMPLETED / EXTERNAL_WORK]` and proposed work as `[PROPOSED]`.
- **Organizer Workorder != Real Agency Policy**: When `/input/organizer-workorder.json` defines writing/seven-element constraints as a non-agency workorder, follow its rules verbatim without fabricating statutory NSFC/NIH/NSF regulations.
- **Explicit Honesty Tags**: NEVER invent preliminary experimental results, PI publications, H-index, prior grants, institutional approvals, IRB/IACUC numbers, or reviewer commitments. Tag every absent item explicitly using:
  - `[MISSING_IN_SOURCE:<field>]` (e.g., `[MISSING_IN_SOURCE:applicant_prior_publications]`, `[MISSING_IN_SOURCE:applicant_preliminary_data]`, `[MISSING_IN_SOURCE:ethics_approval_number]`, `[MISSING_IN_SOURCE:budget_table]`)
  - `[TO_BE_CONFIRMED_BY_PI]`
  - `[UNVERIFIED_CITATION:<ref>]` (only if explicitly flagging a gap)
  - `[UNREADABLE_SOURCE:<locator>]` (for scanned/garbled PDF regions)

---

## 2. Harbor Runtime Contract & Execution Budget Discipline

| Contract Item | Mandatory Runtime Path / Rule |
|---|---|
| Installed Skill Root | `/skills/weekly-skill` (scripts in `/skills/weekly-skill/scripts/`, resources in `/skills/weekly-skill/resources/`) |
| Authoritative Inputs | `/input/case.json` (`case_id`, `output_contract`), `/input/task.md`, optional `/input/organizer-workorder.json`, and all source files under `/input/` |
| Scratch Working Dir | `/app/work/` (`grant_index.json`, `case_brief.json`, `grant_plan.json`, `grant_alignment.json`, `grounding_report.json`) |
| Final Output Dir | `/app/output/` (editable proposal draft e.g. `/app/output/grant_proposal.md` or contract-specified filename, optional rendered PDF/PNG previews for Office/LaTeX/diagram outputs, and `/app/output/result.json`) |
| `result.json` Schema | Must include verbatim `case_id`, **every original `output_contract` field**, plus honest `status`, `sources`, `uncertainty`, and `change_records` (and `limits` if `status == "partial"`) |
| Execution Budget | **64 model requests**, **900 seconds**, **16,384 tokens/response**. Save an honest Stage-2 early checkpoint to `/app/output/result.json` before full prose drafting, then upgrade to `status: "completed"` after Stage-4 verification passes. |

---

## 3. Four-Stage Deterministic Workflow

### Stage 1: Intake, Source Indexing, Attribution & Constraint Extraction
Run Script 1 immediately to parse `/input/case.json`, `/input/task.md`, optional `/input/organizer-workorder.json`, and every document (`.pdf`, `.md`, `.txt`, `.tex`, `.bib`, `.json`, `.yaml`, `.csv`, `.tsv`, `.docx`) under `/input/`:

```bash
python3 /skills/weekly-skill/scripts/grant_intake_extract.py \
  --input-dir /input \
  --work-dir /app/work \
  --out-index /app/work/grant_index.json \
  --out-brief /app/work/case_brief.json
```

**Inspect `/app/work/case_brief.json` first** (token-efficient summary):
1. Record verbatim `case_id`, `output_contract_required_keys`, and `output_contract_artifact_hints`.
2. Check `attribution_guard.missing_applicant_evidence` and `funding_call_constraints.is_simulated_workorder`.
3. Check `domain_label_audit.label_mismatch_warning`; if `true`, rely strictly on actual source document contents.
4. Review `missing_fields` and every PDF/DOCX extraction warning. Read targeted sections of `/app/work/grant_index.json` (by `source_id`) for verbatim quotes, metrics, and citations.

### Stage 2: Structured 7-Element Plan, Alignment/Budget Audit & Early Checkpoint
Synthesize `/app/work/grant_plan.json` mapping every `Aim -> WP -> Method -> Milestone -> Deliverable -> Budget -> Risk/Fallback` and `seven_elements` (`E1_rationale` .. `E7_foundation_and_feasibility`) strictly grounded in `SRC-xxxx` IDs from `grant_index.json`.

Required keys in `/app/work/grant_plan.json`:
- `project_duration_months` (from `grant_index.json` or explicitly marked null)
- `seven_elements`: `{E1_rationale, E2_scientific_questions, E3_objectives, E4_research_contents, E5_innovation, E6_methodology_and_plan, E7_foundation_and_feasibility}`
- `aims`: `[{"id": "AIM-1", "title": "...", "high_risk": true/false, "source_ids": ["SRC-0001"]}]`
- `work_packages`: `[{"id": "WP-1", "aim_id": "AIM-1", "title": "..."}]`
- `methods`: `[{"id": "MTD-1", "wp_id": "WP-1", "aim_id": "AIM-1", "description": "..."}]`
- `milestones`: `[{"id": "MS-1", "wp_id": "WP-1", "aim_id": "AIM-1", "start_month": 1, "end_month": 12, "description": "..."}]`
- `deliverables`: `[{"id": "DEL-1", "wp_id": "WP-1", "aim_id": "AIM-1", "metric": "..."}]`
- `risks`: `[{"id": "RSK-1", "aim_id": "AIM-1", "wp_id": "WP-1", "failure_mode": "...", "trigger": "...", "fallback_plan": "..."}]`
- `budget` (when budget data is provided or requested): `{"funding_cap": ..., "indirect_rate_max": ..., "indirect_rate_basis": "direct", "declared_direct_total": ..., "declared_indirect_total": ..., "declared_grand_total": ..., "categories": [{"name": "...", "is_indirect": false, "declared_subtotal": ..., "items": [{"id": "BUD-1", "description": "...", "amount": ..., "wp_id": "WP-1"}]}], "personnel": [{"name": "...", "person_months": ..., "annual_person_months": ...}], "declared_total_person_months": ...}`

Run Script 2 to audit alignment & budget arithmetic AND save an **honest early partial checkpoint** to `/app/output/result.json`:

```bash
python3 /skills/weekly-skill/scripts/grant_alignment_audit.py \
  --index /app/work/grant_index.json \
  --plan /app/work/grant_plan.json \
  --out /app/work/grant_alignment.json \
  --init-checkpoint /app/output/result.json \
  --allow-partial
```

Fix any `ORPHAN_AIM`, `BUDGET_*_MISMATCH`, `BUDGET_EXCEEDS_FUNDING_CAP`, `MILESTONE_OUT_OF_WINDOW`, `MISSING_RISK_CONTINGENCY`, or `HYPE_CLICHE_DETECTED` errors in `/app/work/grant_plan.json` before drafting full prose.

### Stage 3: Submission-Ready Proposal Drafting
Consult `/skills/weekly-skill/resources/grant_templates.md` and `/skills/weekly-skill/resources/grant_review_rubric.json`.
Write the complete, editable, submission-ready proposal to `/app/output/grant_proposal.md` (or the exact filename/format requested in `/input/case.json` `output_contract` / `/input/task.md`):
1. Cover all requested chapters / **Seven Elements (`E1`..`E7`)** at publication-grade depth matching the input language (`zh`, `en`, or `bilingual`) and length limits.
2. Embed exact `[SRC-xxxx]` source anchors inline for every factual statement, literature baseline, quantitative figure, and budget item.
3. Explicitly tag `[COMPLETED / EXTERNAL_WORK]` vs `[PROPOSED]` and preserve all `[MISSING_IN_SOURCE:<field>]` / `[TO_BE_CONFIRMED_BY_PI]` notices for absent applicant/ethics/budget evidence.
4. Include the four verification tables from `resources/grant_templates.md`:
   - Aim -> Content -> Method -> Milestone -> Deliverable -> Budget Traceability Matrix
   - Risk & Contingency Table
   - Three-Level Traceability Table (`Paragraph -> Grant Element -> Source ID & Locator + Attribution + Temporal Status`)
   - Research Foundation Evidence Chain (`Capability -> Evidence -> Relevance -> PI Confirmation`)
5. If `/input/task.md` or `output_contract` requires `.docx`, `.tex`, or diagrams, generate the editable file in `/app/output/` AND render a real PDF/PNG preview (e.g., via LibreOffice/XeLaTeX + `pdftoppm`) for visual inspection.

### Stage 4: Final Alignment Gate, Result Packaging & Strict Grounding Verification
1. Re-run Script 2 on **both** `/app/work/grant_plan.json` and the finished draft (WITHOUT `--allow-partial` so any blocking error exits `1`):

```bash
python3 /skills/weekly-skill/scripts/grant_alignment_audit.py \
  --index /app/work/grant_index.json \
  --plan /app/work/grant_plan.json \
  --draft /app/output/grant_proposal.md \
  --out /app/work/grant_alignment.json
```

2. Write the final `/app/output/result.json` replacing the Stage-2 partial checkpoint:
   - Exact verbatim `case_id` from `/input/case.json`
   - Every required field from `case.json["output_contract"]` completely populated (zero `[PARTIAL_CHECKPOINT]` leftovers)
   - `status`: `"completed"` (or `"partial"` with explicit `limits` if blocked by missing unreadable source)
   - `sources`: verified list of `source_id`, `rel_path`, `locator`, `attribution`, `temporal_status`
   - `uncertainty`: explicit list of all `[MISSING_IN_SOURCE:<field>]` / `[TO_BE_CONFIRMED_BY_PI]` items and source conflicts
   - `change_records`: chronological record of Stage 1–4 actions, fixes applied from alignment/grounding audits, and any unresolved PI confirmations
   - `artifact_path`: `"/app/output/grant_proposal.md"` (plus any additional rendered outputs)

3. Run Script 3 (strict grounding, attribution, anti-hallucination, and output-contract gate):

```bash
python3 /skills/weekly-skill/scripts/grant_grounding_verify.py \
  --index /app/work/grant_index.json \
  --case /input/case.json \
  --draft /app/output/grant_proposal.md \
  --result /app/output/result.json \
  --alignment /app/work/grant_alignment.json \
  --out /app/work/grounding_report.json
```

4. If exit code is `1` (`FAIL`), inspect `/app/work/grounding_report.json`, remediate every `ERROR` in the draft / `result.json`, record the edit in `change_records`, and re-run Stage 4 until both Script 2 and Script 3 return `[PASS]` (exit `0`).

---

## 4. Exception & Boundary Handling Matrix

| Condition / Failure Mode | Detection Signal | Required Remediation |
|---|---|---|
| **Missing applicant/PI evidence** (external papers only, incl. organizer workorder v1) | `case_brief.json` sets `missing_applicant_evidence: true` | Attribute all source papers strictly to external authors; never claim them as PI work; mark PI pubs/preliminary data/platform as `[MISSING_IN_SOURCE:...]` and `[TO_BE_CONFIRMED_BY_PI]`. |
| **Organizer workorder vs real agency call** | `funding_call_constraints.is_simulated_workorder: true` | Follow `organizer-workorder.json` constraints verbatim; explicitly note non-statutory workorder status; do not invent NSFC/NIH statutory clauses. |
| **Misleading domain label in `case.json`** | `domain_label_audit.label_mismatch_warning: true` | Ground every scientific claim solely in the actual source documents; log the label discrepancy in `result.json["uncertainty"]`; never fabricate data for the wrong domain. |
| **Scanned or CID-garbled PDF** | `SCANNED_OR_EMPTY_PDF` or `GARBLED_TEXT_DETECTED` in `case_brief.json` | Rely on OCR fallback output if clean; tag illegible formulas/numbers `[UNREADABLE_SOURCE:<file:page>]`; never guess unreadable digits. |
| **Missing funding cap / duration / budget / IRB code** | Listed in `case_brief.json["missing_fields"]` | Never fabricate amounts, caps, or IRB/IACUC numbers; use `[MISSING_IN_SOURCE:<field>]` and `[TO_BE_CONFIRMED_BY_PI]`. |
| **Ultra-long multi-document inputs** | Large `source_unit_count` in `grant_index.json` | Triage via `case_brief.json` first; retrieve only relevant `source_id` units from `grant_index.json` so responses stay well inside the 16,384-token limit. |
| **Unverified citation or external paper requested** | `FABRICATED_CITATION` in `grounding_report.json` | Remove ungrounded reference or flag `[UNVERIFIED_CITATION:<ref>]` with `[TO_BE_CONFIRMED_BY_PI]`; never fabricate DOIs, venues, or author-years. |
| **Aim/Route/Milestone/Budget mismatch** | `ORPHAN_AIM`, `BUDGET_*_MISMATCH`, `MILESTONE_OUT_OF_WINDOW` in `grant_alignment.json` | Repair `grant_plan.json` and draft tables so 100% of aims trace end-to-end and exact Decimal subtotals reconcile within cap and duration. |
| **Format conflict or Office/LaTeX deliverable** | `case.json` / `task.md` requests `.tex` or `.docx` | Match exact required format, keep `/app/output/result.json` synchronized, and render PDF/PNG previews when Office/LaTeX/diagrams are produced. |
| **Approaching 64-request or 900s budget limit** | Stage 2 checkpoint already saved | Preserve honest `status: "partial"` in `/app/output/result.json` with explicit `limits` and all verified artifacts rather than rushing unverified fabrications. |
