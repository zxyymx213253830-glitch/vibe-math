---
name: thesis-proposal-research-plan
description: >-
  Deterministic, source-grounded workflow for authoring, restructuring, auditing, and verifying
  thesis opening reports and research plans (开题报告与研究计划书 / PhD & Master's proposals /
  grant research plans). Enforces the seven mandatory proposal elements, Known-Unknown-To-Be-Verified
  gap synthesis, closed-loop traceability (Gap -> RQ -> Objective -> Chapter -> Technical Route ->
  Validation -> Schedule/Gantt -> Expected Outcome), DAG dependency & budget arithmetic, 4-category
  risk contingency tables, and strict anti-fabrication citation/fact grounding against /input/.
---

# Thesis Proposal & Research Plan Skill (开题报告与研究计划书)

## 1. Purpose, Trigger Conditions & Core Quality Pillars

Activate this Skill whenever tasked with writing, revising, restructuring, auditing, or formatting a **thesis opening report (学位论文开题报告)**, **research plan (研究计划书)**, or **grant/PhD proposal** grounded in fixed input materials.

Every deliverable produced by this Skill must satisfy the **Four Core Pillars** and **Seven Mandatory Elements (七要素)**:

1. **立得住 (Grounded & Falsifiable)**: Open directly with domain facts from `/input/` (zero cliché filler). Synthesize a **Known — Unknown — To-Be-Verified (`已知—未知—待验证`)** gap statement converging into **1–3 specific, falsifiable Research Questions (RQs)** plus explicit **Key Scientific/Technical Problems (`关键科学问题`)** and **Innovation Boundaries (Non-Goals)**.
2. **对得上 (Closed-Loop Alignment)**: Enforce strict 1-to-1 traceability across `Gap -> RQ -> Measurable Objective (metric, threshold, sample, baseline, timepoint) -> Research Content/Chapter -> Technical Route Step (inputs, outputs, dependencies) -> Validation Plan -> Schedule Phase/Milestone -> Expected Outcome (with assessment criteria)`.
3. **排得开 (Feasible Schedule & Resource Fit)**: Every technical step maps to a valid monthly/quarterly phase strictly inside the given degree/project horizon; DAG dependencies have zero cycles and zero chronological inversions; critical path, parallel tracks, deliverables, acceptance criteria, and budget allocations reconcile arithmetically.
4. **说得清 (Traceable Risk & Citation Rigor)**: Risk register covers all 4 mandatory categories — `data_acquisition` (数据获取), `method_feasibility` (方法可行性), `schedule_progress` (进度), and `ethics_compliance` (伦理与合规) — each with **Trigger Signal**, **Impact Scope**, **Fallback Plan**, and **in-horizon Decision Timepoint**. Every claim, citation, metric, and source locator traces back to `/input/`.

---

## 2. Harbor Runtime Contract & Budget Discipline (Non-Negotiable)

- **Skill location**: Installed under `/skills/weekly-skill/` (`scripts/` and `resources/` live inside this directory).
- **Inputs**: Read `/input/case.json` (`case_id`, `output_contract`), `/input/task.md`, and **all actual source files** under `/input/` (`.pdf`, `.md`, `.txt`, `.tex`, `.bib`, `.ris`, `.json`, `.yaml`, `.csv`, `.docx`). Never infer scientific facts from filenames or domain labels; actual input files are the sole source of truth.
- **Scratch directory**: Store all intermediate indices, blueprints, and audit reports under `/app/work/`.
- **Final deliverables**: Write editable artifacts (e.g., `/app/output/proposal.md`, or `.tex`/`.docx` if specified by `case.json`/`task.md`) AND `/app/output/result.json` under `/app/output/`.
- **Required fields in `/app/output/result.json`**:
  - Verbatim `case_id` copied from `/input/case.json`.
  - Every field declared in `/input/case.json`'s `output_contract` (non-empty, with no leftover placeholders).
  - Honest metadata: `status`, `sources` (with locators), `uncertainty` (strictly separated into `missing_material`, `undeterminable`, and `execution_failure`), and `change_records`.
- **Office / Diagram Preview Rule**: If an editable `.docx`, `.tex`, slide deck, or standalone chart/diagram is produced, render real PDF/PNG inspection previews using available system tools (`soffice --headless --convert-to pdf` + `pdftoppm -png` / `pymupdf`, `xelatex`/`pdflatex`, or `matplotlib`) and record preview paths. If a rendering binary is absent, log it honestly under `uncertainty.execution_failure` — never fabricate preview artifacts.
- **Execution Budget Discipline (64 requests / 900s / 16,384 tokens per response)**:
  - **Requests 1–3 (Stage 1)**: Run Script 1 once to index all `/input/` files deterministically; inspect `/app/work/case_brief.json` and relevant blocks of `/app/work/proposal_index.json`.
  - **Requests 4–12 (Stage 2 — Early Checkpoint)**: Author `/app/work/proposal_plan.json` and run Script 2 with `--init-checkpoint /app/output/result.json` so a valid, honest partial result exists on disk early.
  - **Requests 13–35 (Stage 3)**: Draft the full editable proposal and finalize `/app/output/result.json`.
  - **Requests 36–55 (Stage 4)**: Run Script 3 (`--strict`), fix every reported error, re-verify until `[PASS]`. Keep >= 8 requests in reserve for cleanup/rendering.
- **Strict Grounding & Anti-Fabrication Iron Laws**:
  - **NEVER** fabricate literature citations, DOIs, preliminary/pilot experimental results, accuracy/F1 metrics, advisor approvals, IRB approvals, available datasets/hardware, or completed thesis chapters.
  - **ALWAYS** mark absent input constraints explicitly with `[MISSING_IN_SOURCE:<field>]`, conflicting inputs with `[SOURCE_CONFLICT:<field>]`, items requiring advisor/committee sign-off with `[TO_BE_CONFIRMED]`, and unverified proposed target metrics with `[PROPOSED_TARGET]`.
  - **Ambiguous Request Handling**: In interactive human chat, if guidelines, horizon, funding, or data conditions are omitted, ask the user for those constraints before drafting. In non-interactive Harbor execution (`/input/`), do not stall — emit explicit `[MISSING_IN_SOURCE:<field>]` and `[TO_BE_CONFIRMED]` disclosures and deliver the most rigorous grounded plan possible.

---

## 3. Deterministic 4-Stage Execution Workflow

### Stage 1 — Intake Extraction, Constraint & Bibliography Indexing

Run Script 1 first on every case before reading raw PDFs manually or writing any prose:

```bash
python3 /skills/weekly-skill/scripts/proposal_intake_extract.py \
  --input-dir /input \
  --work-dir /app/work
```

Outputs:
- `/app/work/case_brief.json`: compact summary of `case_id`, `output_contract` required fields, detected language, canonical horizon/budget constraints, literature pool summary, `missing_in_source_tags`, `source_conflict_tags`, and unreadable/degraded files.
- `/app/work/proposal_index.json`: full line-/page-indexed text blocks (`source_id`, `file:Lstart-Lend` or `file:pN`), deduplicated `literature_pool`, `bibliography_audit` (duplicates, year spread, incomplete metadata, dangling keys), `grounded_facts` (numeric ledger), and extracted constraints.

**Action**: Inspect `/app/work/case_brief.json` and read the domain blocks in `/app/work/proposal_index.json` (plus `/input/task.md` verbatim) to lock down exact audience, genre, deliverable format, constraints, and verified literature entries.

---

### Stage 2 — Structured Blueprint, Closed-Loop & Schedule Audit + Early Checkpoint

Design the complete proposal architecture first as `/app/work/proposal_plan.json` (see schema in `/skills/weekly-skill/resources/proposal_templates.md` Template C), covering all 7 elements (`background_and_gaps`, `research_questions`, `key_scientific_problems`, `innovation_boundaries`, `objectives`, `research_contents`, `technical_route`, `schedule_milestones`, `risks`, `expected_outcomes`).

Run Script 2 to audit closed-loop traceability, DAG dependencies, critical path, parallel tracks, horizon/budget arithmetic, 4-category risks, and academic rigor — AND emit an honest Stage-2 early checkpoint to `/app/output/result.json`:

```bash
python3 /skills/weekly-skill/scripts/proposal_structure_audit.py \
  --index /app/work/proposal_index.json \
  --plan /app/work/proposal_plan.json \
  --case-json /input/case.json \
  --rubric /skills/weekly-skill/resources/proposal_defense_rubric.json \
  --out /app/work/proposal_audit.json \
  --init-checkpoint /app/output/result.json \
  --strict
```

**Repair loop**: If exit code != 0, fix every `ERROR` in `/app/work/proposal_plan.json` (e.g., `UNMAPPED_RQ_*`, `TIMELINE_EXCEEDS_HORIZON`, `DEPENDENCY_TIMELINE_INVERSION`, `BUDGET_EXCEEDS_CAP`, `MISSING_RISK_CATEGORY:*`, `GENERIC_BOILERPLATE_OPENING`, `OVERLY_BROAD_TITLE`) and re-run until `[PASS]` with `closed_loop=1.00`.

---

### Stage 3 — Draft Editable Proposal Manuscript & Finalize `/app/output/result.json`

Using `/skills/weekly-skill/resources/proposal_templates.md` (Template A for Chinese 开题报告/研究计划书, Template B for English proposals) and the verified tables/diagrams in `/app/work/proposal_audit.json["generated_artifacts"]`:

1. Write the editable manuscript to `/app/output/proposal.md` (or exact filename/format mandated by `/input/case.json` or `/input/task.md`):
   - Include clean section numbering across all 7 elements + Defense Committee Q&A Prep Sheet + Source-to-Claim Mapping Table + Version/Uncertainty Boundary Table + References.
   - Embed the verified `markdown_traceability_table`, `mermaid_technical_route`, and `markdown_schedule_table` from `proposal_audit.json`.
   - Cite **ONLY** entries present in `proposal_index.json["literature_pool"]` using consistent numeric `[N]` (matching Section 10 References), LaTeX `\cite{key}`, or `(Author, Year)` style.
   - Cite **ONLY** preliminary results present in `proposal_index.json["constraints"]["preliminary_progress"]`. If absent, state `[MISSING_IN_SOURCE:preliminary_progress]` explicitly and clearly distinguish proposed targets (`[PROPOSED_TARGET]`) from observed facts.
   - Disclose every tag from `case_brief.json["missing_in_source_tags"]` and `case_brief.json["source_conflict_tags"]`.
2. (If requested by task) Export `.docx` or `.tex` AND render PDF/PNG previews (`soffice --headless --convert-to pdf`, `xelatex`, `pdftoppm`, or `matplotlib`) to `/app/output/` for visual inspection.
3. Update `/app/output/result.json` replacing all Stage-2 checkpoint placeholders with final content, verbatim `case_id`, all `output_contract` required fields, `status: "completed"` (or `"partial"` with explicit `limitations` if blocked), `sources`, categorized `uncertainty` (`missing_material`, `undeterminable`, `execution_failure`), and `change_records`.

---

### Stage 4 — Strict Grounding, Anti-Fabrication & Harbor Contract Verification

Run Script 3 in `--strict` mode before concluding:

```bash
python3 /skills/weekly-skill/scripts/proposal_grounding_verify.py \
  --index /app/work/proposal_index.json \
  --audit /app/work/proposal_audit.json \
  --draft /app/output/proposal.md \
  --result-json /app/output/result.json \
  --case-json /input/case.json \
  --out /app/work/grounding_report.json \
  --strict
```

Also re-run Script 2 with `--draft-md /app/output/proposal.md` if prose edits touched the opening background or structure:

```bash
python3 /skills/weekly-skill/scripts/proposal_structure_audit.py \
  --index /app/work/proposal_index.json \
  --plan /app/work/proposal_plan.json \
  --draft-md /app/output/proposal.md \
  --case-json /input/case.json \
  --rubric /skills/weekly-skill/resources/proposal_defense_rubric.json \
  --out /app/work/proposal_audit.json \
  --strict
```

**Gate**: Do NOT finish while `grounding_report.json["error_count"] > 0` or `proposal_audit.json["error_count"] > 0`. Apply every `repair_actions` item, record the revision in `result.json["change_records"]`, and re-run until both scripts exit `0` (`[PASS]`).

---

## 4. Exception & Boundary Handling Matrix

| Condition / Failure Mode | Detection Mechanism | Mandatory Action & Honest Tagging |
|---|---|---|
| Missing constraints (horizon, budget, datasets, equipment, IRB, preliminary results) | Script 1 `missing_in_source` | Never invent values; insert `[MISSING_IN_SOURCE:<field>]` and `[TO_BE_CONFIRMED]` in manuscript and `result.json["uncertainty"]["missing_material"]`. |
| Contradictory inputs (e.g., two files specify 24 vs 36 months or different funding caps) | Script 1 `source_conflicts` | Cite both locators verbatim, tag `[SOURCE_CONFLICT:<field>]`, adopt the stricter/conservative bound as working baseline, and log in `uncertainty.undeterminable`. |
| Scanned PDF or garbled glyphs (`(cid:...)` / PUA) | Script 1 `[UNREADABLE:...]` / `[GARBLED_GLYPHS:...]` | Do NOT guess obscured equations/numbers; if OCR (`tesseract`/`ocrmypdf`) is available, run and verify; otherwise preserve `[UNREADABLE:file:pN]` in `uncertainty.execution_failure`. |
| Empty or insufficient literature pool in `/input/` | Script 1 `literature_pool == []` | Tag `[MISSING_IN_SOURCE:literature_pool]`; NEVER invent references from parametric memory; list needed search queries under `[TO_BE_CONFIRMED]`. |
| Schedule horizon too short for scope / dependency inversion | Script 2 `TIMELINE_EXCEEDS_HORIZON`, `DEPENDENCY_TIMELINE_INVERSION`, `DEPENDENCY_CYCLE` | Narrow RQ scope, parallelize independent steps, or trim secondary deliverables until DAG & horizon pass; explicitly document scope cuts in `innovation_boundaries`. |
| Unreachable metric thresholds or missing baselines | Script 2 `INCOMPLETE_OBJECTIVE_CRITERIA`, `UNMAPPED_RQ_NO_VALIDATION` | Ground baselines in `/input/` literature; mark proposed thresholds explicitly as `[PROPOSED_TARGET]` + `[TO_BE_CONFIRMED]` rather than claiming empirical certainty. |
| Discipline or formatting norm conflict (e.g., GB/T 7714 vs APA, thesis vs grant) | Script 1 `institutional_requirements` vs `task.md` | Follow `case.json`/`task.md` precedence; log conflict in `uncertainty.undeterminable` and keep editable Markdown/LaTeX clean for easy style switching. |
| Optional rendering tool missing (`soffice`, `xelatex`, `pdftoppm`) | CLI exit status / `shutil.which` | Deliver clean editable `.md`/`.tex`/`.docx` source, report missing tool honestly in `uncertainty.execution_failure`, never fake rendered files. |
| Approaching 64-request or 900s Harbor budget | Stage-2 early checkpoint | Stop refining prose, ensure `/app/output/result.json` has `status: "partial"` with explicit `limitations` and all `output_contract` fields, and run Script 3 before exiting. |

---

## 5. Bundled Scripts & Reusable Resources

- `scripts/proposal_intake_extract.py`: Zero-dependency stdlib baseline + optional PDF/DOCX/YAML accelerators; builds `proposal_index.json` and `case_brief.json`.
- `scripts/proposal_structure_audit.py`: Deterministic 7-element, closed-loop traceability, DAG/critical-path/Gantt, budget-fit, 4-category risk, and rigor auditor + Stage-2 early checkpoint generator.
- `scripts/proposal_grounding_verify.py`: Citation, preliminary-metric, approval/completion, locator-bounds, missingness-disclosure, and Harbor `output_contract` verification gatekeeper.
- `resources/proposal_defense_rubric.json`: 6-dimension defense committee evaluation rubric mapped to automated check codes.
- `resources/proposal_templates.md`: Bilingual Chinese (`开题报告/研究计划书`) & English proposal templates + `proposal_plan.json` blueprint schema.
- `examples/minimal_example.md`: Clearly labeled illustrative end-to-end walkthrough (not a formal benchmark case).
