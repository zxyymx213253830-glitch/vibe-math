---
name: exp-feasibility-auditor
description: >-
  Source-grounded, quantitative experimental protocol feasibility evaluation and
  versioned candidate-plan review skill. Audits protocols across all 7 constraint axes
  (hypotheses/variables, controls/power, 4-state equipment/materials, real budget and
  critical-path arithmetic, physical/finite parameter bounds, FMEA risk/fallbacks, and
  ethics/safety compliance), compares versioned candidate plans (e.g., v1/v2/v3),
  enforces strict separation of source_grounded_facts vs planning_assumptions vs
  missing_information_blockers, and verifies every locator, calculation, and output_contract
  field before delivery.
---

# Experimental Protocol Feasibility Auditor (`exp-feasibility-auditor`)

## 1. Purpose & Scope Boundaries

This skill evaluates whether one or more candidate experimental protocols (including `versioned_feasibility_review` cases with 3 versioned candidate plans, scientific sources, finite parameter domains, and prospective resource/price/booking contracts) can actually be executed under real operational constraints.

**In Scope**:
- Auditing all **7 constraint axes** (16 atomic checks in `/skills/weekly-skill/resources/feasibility_rubric.json`):
  1. `A1_hypotheses_and_variables` (假设与变量)
  2. `A2_controls_and_validation` (对照组与统计效力)
  3. `A3_equipment_and_materials` (设备材料 — strict 4-state resource mapping: `available`/`已具备`, `outsourceable`/`可外协`, `needs_procurement`/`需采购`, `unavailable`/`不具备`, plus `unspecified`/`未说明`)
  4. `A4_timeline_and_budget` (时间成本 — exact factorial run arithmetic, pack-rounded cost rollups vs budget cap, DAG critical-path schedule vs deadline)
  5. `A5_parameter_domains_and_bounds` (参数范围 — hardware limits, finite parameter domain membership, tolerance provenance)
  6. `A6_risks_and_contingency` (风险与异常 — FMEA RPN scoring, single-point failures, degradation/fallback paths, human stop-go gates)
  7. `A7_ethics_and_safety` (伦理与安全 — human/IRB, animal/IACUC, biosafety/BSL, hazardous chemicals/EHS, personal data/privacy approval paths)
- Multi-version plan comparison (`v1` / `v2` / `v3`), version-to-version quantitative diffing, calibrated 5-tier verdict assignment, and concrete quantified redesign options.

**Explicitly Out of Scope (Epistemic Non-Negotiables)**:
- Never executes physical experiments, performs statistical analysis of future outcomes, or writes full literature reviews/manuscripts.
- **NEVER** claims real laboratory approval, binding commercial vendor price quotes, institutional IRB/IACUC/biosafety sign-off, or measured future experimental responses. Organizer resource/price/booking tables are prospective planning scenarios only.
- **NEVER** treats omitted information ("方案没写") as satisfied ("已满足"). Every omitted spec must be tagged `[NOT_REPORTED]` and placed in `missing_information_blockers`.

---

## 2. Harbor Runtime Contract & Execution Budget Discipline

Follow every clause of the Harbor Runtime Contract verbatim:
- **Installed Skill Root**: `/skills/weekly-skill` (scripts under `/skills/weekly-skill/scripts/`, reusable assets under `/skills/weekly-skill/resources/`).
- **Inputs**: Always read actual files from `/input/case.json`, `/input/task.md`, and all actual source files under `/input/` (PDFs, Markdown, text, TeX, JSON, YAML, CSV, TSV). Never infer file contents from filenames or labels; PDF parsing reads the actual PDF without any pre-extracted answer layer.
- **Scratch Workspace**: Perform all intermediate extraction, overrides, and diagnostics under `/app/work`.
- **Final Deliverables**: Write final editable artifacts (e.g., `/app/output/feasibility_report.md`) and `/app/output/result.json` under `/app/output`.
- **Mandatory `result.json` Fields**: Must carry exact verbatim `case_id`, **all** original `output_contract` fields from `/input/case.json`, plus honest `status`, `sources`, `uncertainty`, `change_records`, and explicit separation of `source_grounded_facts`, `planning_assumptions`, and `missing_information_blockers`.
- **Rendered Previews**: If the case requires editable Office/slide/diagram files, also render real PDF/PNG previews for visual inspection.
- **Budget Discipline (64 model requests / 900 seconds / 16384 tokens per response)**:
  - Run deterministic CLI scripts first to compress large multi-file inputs into `/app/work/case_brief.json` and `/app/work/feasibility_audit.json` instead of burning model turns on manual arithmetic.
  - **Stage-2 Early Checkpointing**: Immediately emit an honest schema-valid partial checkpoint to `/app/output/result.json` right after Stage 2 (`--init-checkpoint /app/output/result.json --checkpoint-status partial_checkpoint`), then refine narratives/overrides incrementally and finalize `status` (`completed` or `partial_with_limits`) before Stage 4 verification.
  - Never invent benchmark scores, hidden tests, or synthetic lab data.

---

## 3. Calibrated Feasibility Verdicts & Honesty Tags

Use ONLY one of these 5 calibrated verdict enums (defined in `/skills/weekly-skill/resources/feasibility_rubric.json`):
1. `feasible` — Zero hard blockers, zero blocking solvable constraints, all 7 axes grounded within verified contracts; only routine pre-run checks remain.
2. `feasible_with_modifications` — Zero unsolvable hard blockers, but concrete numbered modifications (controls/QC, parameter tweaks, minor procurement/scheduling adjustments) are required. **Never leave vague "建议进一步确认" without executable conditions.**
3. `high_risk_conditional` — Severe operational/compliance stop-go gates (e.g., pending/unfiled IRB/IACUC/BSL clearance, severe statistical underpower `<0.50`, near-threshold overrun `<=15%`, or `>=2` high-RPN single-point failures) requiring major redesign and explicit sign-off before Day 0.
4. `infeasible` — One or more unmitigable `hard_blocker`s violating physical/instrument limits, finite parameter domains, unavailable irreplaceable equipment, or severe (`>15%`) hard budget/deadline/sample overrun under the plan as written.
5. `insufficient_information` — Essential baseline inputs (`>=3` of: run matrix, pricing/budget cap, step durations/deadline, operating parameters, resource list) are absent from `/input/` so feasibility cannot be determined without fabrication.

Mandatory inline epistemic tags:
- `[NOT_REPORTED]` — Required fact missing from all `/input/` files.
- `[ASSUMED_FOR_ESTIMATE]` — Transparent planning assumption used solely to produce a bounded estimate (e.g., `alpha=0.05`, `8h/day` shift conversion).
- `[NEEDS_LAB_VERIFICATION]` — Item requiring real human/PI/EHS/instrument custodian verification before execution.
- `[UNREADABLE]` — Blank/scanned/corrupted/garbled PDF page or unsupported binary file.
- `[CONFLICT_IN_SOURCE]` — Contradictory figures across or within `/input/` files (e.g., two different budget caps).

---

## 4. Concrete Four-Stage Execution Workflow

### Stage 1 — Deterministic Multi-Format Intake & Provenance Indexing (Turns 1–2)

Run Script 1 to inspect `/input/case.json`, `/input/task.md`, and every actual source file under `/input/`:

```bash
python3 /skills/weekly-skill/scripts/feasibility_intake.py \
  --input-dir /input \
  --case-json /input/case.json \
  --task-md /input/task.md \
  --out-index /app/work/feasibility_index.json \
  --out-brief /app/work/case_brief.json
```

Read `/app/work/case_brief.json` and `/input/task.md` completely:
- Verify verbatim `case_id` and every field in `required_output_fields` (`output_contract`).
- Inspect `source_inventory` (file hashes, roles, parse status), `candidate_plan_ids` (check whether there are 3 versioned candidate plans or 1 plan), and `immediate_red_flags` (`internal_contradictions`, `unreadable_files`, `missing_or_blank_pages`, `garbled_pages`).
- Read the actual key sections of any PDFs/Markdown/JSON protocols whose prose nuances (e.g., implicit factorial grids, conditional dependencies, or prose-embedded instrument caps) need structured refinement before Stage 2.

### Stage 2 — Quantitative 7-Axis Audit, Multi-Version Comparison & Early Checkpoint (Turns 3–6)

If complex prose/PDF protocols contained parameters or step dependencies not automatically structured by Script 1, write a clean `/app/work/plan_overrides.json` where EVERY extracted entry cites its exact verified source locator (`file:L12`, `paper.pdf#p3`, `table.csv:row4`) and never fabricates missing values.

Run Script 2 to execute exact arithmetic, bounds/domain checking, statistical power/MDE analysis, FMEA scoring, version diffing, draft report generation, AND Stage-2 early checkpointing:

```bash
python3 /skills/weekly-skill/scripts/feasibility_audit_engine.py \
  --index /app/work/feasibility_index.json \
  --rubric /skills/weekly-skill/resources/feasibility_rubric.json \
  --template /skills/weekly-skill/resources/feasibility_report_template.md \
  --out-audit /app/work/feasibility_audit.json \
  --out-md /app/output/feasibility_report.md \
  --init-checkpoint /app/output/result.json \
  --checkpoint-status partial_checkpoint
```

(Pass `--overrides /app/work/plan_overrides.json` if you created an overrides file.)

Inspect `/app/work/feasibility_audit.json`:
- Verify factorial run expansion (`factors * levels * replicates * batches + controls`) vs any stated run count in prose.
- Verify itemized reagent/pack rounding & equipment booking cost rollup vs `budget_cap`.
- Verify critical-path DAG duration (including reagent lead times, booking waits, and uncleared ethics lead times) vs `deadline_days`.
- Verify every physical/hardware bound (`temp`, `rpm`, `VRAM`, `walltime`, `LOD`) and `finite_parameter_domains` check.
- Verify statistical power & MDE at proposed per-group `n`.
- Inspect multi-version comparison and version-to-version deltas (`v1 -> v2 -> v3`).

### Stage 3 — Agent Domain Synthesis & Contract Finalization (Turns 7–14)

Refine `/app/output/feasibility_report.md` and `/app/output/result.json`:
1. Populate any case-specific `output_contract` fields that remained `[PENDING_AGENT_SYNTHESIS_FROM_AUDIT]` using grounded facts from `feasibility_index.json`, `feasibility_audit.json`, and your reading of `/input/task.md` and source papers.
2. Ensure all 3 substantive pillars required by the rubric are concrete and directly executable:
   - **`experimental_plan`**: hypotheses, variables, controls, steps, parameters, resources, readout criteria, exact arithmetic, and concrete numbered modifications/redesign options.
   - **`evidence_and_risks`**: every claim linked to exact source locators (`SRC-NN`, `file:L10-L15`, `file.pdf#p2`, `file.csv:row5`), FMEA table with fallback/degradation paths, and human stop-go escalation triggers.
   - **`confirmations_and_gates`**: explicit safety, ethics, equipment availability, and expert confirmation items — clearly separating `source_grounded_facts`, `planning_assumptions`, and `missing_information_blockers`.
3. Update `status` from `"partial_checkpoint"` to `"completed"` (or `"partial_with_limits"` if unreadable files or missing inputs prevented full evaluation) and append a concise entry to `change_records`.

### Stage 4 — Strict Grounding, Arithmetic & Anti-Fabrication Verification (Final Turns)

Run Script 3 in `--strict` mode before concluding:

```bash
python3 /skills/weekly-skill/scripts/feasibility_grounding_verify.py \
  --result-json /app/output/result.json \
  --index /app/work/feasibility_index.json \
  --audit /app/work/feasibility_audit.json \
  --case-json /input/case.json \
  --report-md /app/output/feasibility_report.md \
  --out-json /app/work/verification_report.json \
  --strict
```

If Script 3 reports ANY error (`CASE_ID_MISMATCH`, `MISSING_OUTPUT_CONTRACT_FIELD`, `UNRESOLVED_PLACEHOLDER_FIELD`, `FABRICATED_OR_INVALID_LOCATOR`, `UNGROUNDED_QUOTE`, `ARITHMETIC_MISMATCH_*`, `VERDICT_CONTRADICTS_BLOCKERS`, `NON_ACTIONABLE_CONDITIONAL_VERDICT`, `FABRICATED_REGULATORY_APPROVAL`, `FABRICATED_VENDOR_QUOTE`, `FABRICATED_LAB_RESULT`, `INCOMPLETE_SEVEN_AXIS_COVERAGE`, `MISSING_VERSIONED_PLAN_COMPARISON`), fix the defect immediately and re-run Script 3 until `[VERIFY PASS]` with `errors=0`.

---

## 5. Exception & Boundary Handling Matrix

| Condition / Edge Case | Detection Signal | Required Action |
|---|---|---|
| **Missing / blank PDF pages or scanned image PDF** | `anomalies.missing_or_blank_pages` or `unreadable_files` in Script 1 | Never guess missing page text. Record `[UNREADABLE]` with exact `source_id` and page number in `uncertainty` and `missing_information_blockers`. Use `ocr-tool` only if available and record OCR provenance. |
| **Garbled PDF glyphs / CID / PUA font corruption** | `anomalies.garbled_pages` (`garble_ratio > 0.05`) | Flag affected parameters `[UNREADABLE]` / `[NEEDS_LAB_VERIFICATION]`; inspect rendered page image if critical before asserting numeric thresholds. |
| **Missing budget cap, prices, equipment specs, or deadlines** | `missing_info_gap` in Script 2 (`missing_core_signals >= 3`) | Tag `[NOT_REPORTED]`. Never invent default lab equipment or vendor prices. Assign `insufficient_information` when core feasibility cannot be decided. |
| **Unknown equipment / reagent availability** | Resource state = `unspecified` (`未说明`) | Never assume "in stock" or "available". Classify as `missing_info_gap` and add to `confirmations_and_gates`. |
| **Pending or unsubmitted IRB / IACUC / BSL / EHS approval** | `documented_status` in `not_submitted`, `expired`, `pending`, `not_reported` | Never claim approved. Mark as blocking stop-go gate (`hard_blocker` or `high_risk_conditional`), map exact approval tier & required filings, and factor documented approval lead time into critical path. |
| **Source internal contradictions** (e.g., two budget caps or prose run count != factorial product) | `anomalies.internal_contradictions` or `run_matrix.arithmetic_mismatch` | Tag `[CONFLICT_IN_SOURCE]` citing BOTH conflicting locators; use exact mathematical expansion for cost/schedule audit and flag reconciliation as mandatory pre-run condition. |
| **Oversized documents (>120 KB text or many pages)** | `anomalies.large_files_chunked` | Rely on Script 1 section index & table extraction first; inspect only relevant sections by line/page range to stay well inside 64 requests / 900s. |
| **Optional Python libraries missing** (`fitz`/`scipy`/`yaml`) | Graceful fallback built into Scripts 1 & 2 | Scripts automatically degrade to stdlib (`pdftotext`, pure-Python YAML parser, pure-Python Acklam/Cornish-Fisher power engine) without crashing. |
| **Runtime failure / budget nearing limit** | Tool error or approaching 64 calls / 900s | Keep honest Stage-2 checkpoint at `/app/output/result.json` with `status: "partial_with_limits"`, explicitly listing completed vs uncompleted checks in `uncertainty` and `change_records`. |
