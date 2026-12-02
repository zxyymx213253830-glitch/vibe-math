---
name: w6-tech-transfer
description: >-
  Deterministic, evidence-preserving scientific knowledge transfer and
  translational writing workflow (科研成果转化写作). Ingests actual source papers,
  reports, and case constraints; profiles target audience and genre; triages
  P0/P1/P2 content retention; locks terminology and first-use acronym
  expansions; calibrates epistemic claim strength; delivers an editable target
  manuscript plus paragraph-level source traceability, rationale-backed change
  log, and boundary flags; and passes strict 8-gate verification before
  finalizing Harbor /app/output/result.json.
---

# Scientific Knowledge Transfer & Translational Writing (`w6-tech-transfer`)

Core principle: **Translate for the target reader without dropping evidence, inflating claims, or breaking author traceability.** Execute the chain **Audience Profile -> Retention Triage (`P0/P1/P2`) -> Epistemic & Boundary Tagging -> Multi-Genre Mapping -> Independent 8-Gate Verification** to satisfy all four translational quality pillars:

1. **读得懂 (Comprehensible)**: Target readers grasp core findings and mechanisms without external lookup; zero unexpanded technical acronyms, zero unexplained formulas in non-expert genres, bounded analogies only.
2. **留得住 (Evidence-Retaining)**: Key conclusions, numbers, units, baselines, sample sizes (`n`), statistical indicators, applicability qualifiers, and figure/table references stay intact; only redundancy and audience-irrelevant boilerplate are trimmed.
3. **说得准 (Calibrated & Consistent)**: Claim strength never exceeds source evidence ceiling (no correlation-to-causation or preliminary/preclinical-to-definitive/clinical escalation); locked glossary enforces one canonical expression per concept across all paragraphs.
4. **接得住 (Editable & Traceable Handoff)**: Deliver a complete, directly usable editable manuscript (never an outline or writing advice), backed by paragraph-to-source traceability, a rationale-bearing change log, and explicit author-confirmation items.

---

## 1. Harbor Runtime Contract & Execution Budget

- **Installed Skill Root**: `/skills/weekly-skill`
  - CLI Scripts:
    - `/skills/weekly-skill/scripts/transfer_intake.py`
    - `/skills/weekly-skill/scripts/transfer_planner.py`
    - `/skills/weekly-skill/scripts/transfer_verify.py`
  - Reusable Resources:
    - `/skills/weekly-skill/resources/genre_profiles.json`
    - `/skills/weekly-skill/resources/claim_calibration_ladder.json`
    - `/skills/weekly-skill/resources/retention_and_handoff_templates.md`
- **Inputs (Ground Truth Only)**:
  - Read `/input/case.json`, `/input/task.md`, and **all actual source files** under `/input/` (`.pdf`, `.docx`, `.md`, `.txt`, `.tex`, `.csv`, `.tsv`, `.json`, `.jsonl`).
  - Never assume source facts from filenames, metadata tags, or prior memory. PDF files are raw documents with no pre-extracted answer layer.
- **Working & Output Directories**:
  - Intermediate work: `/app/work/` (`case_brief.json`, `source_ledger.json`, `transfer_plan.json`, `verify_report.json`).
  - Final deliverables in `/app/output/`:
    1. **Editable target manuscript** matching requested genre, audience, language, format, and length budget (default `/app/output/translational_draft.md`; if `task.md`/`case.json` explicitly requests `.docx`/`.tex`/`.pptx`, generate that editable file AND render real PDF/PNG inspection previews via `libreoffice`/`pdflatex`/`pdftoppm` when available).
    2. **Locked Terminology & Acronym Table**: `/app/output/locked_glossary.json` + `/app/output/locked_glossary.md`.
    3. **Paragraph-Level Traceability Map**: `/app/output/paragraph_traceability.json` + `/app/output/paragraph_traceability.md`.
    4. **Structured Change Log with Rationale**: `/app/output/change_log.json` + `/app/output/change_log.md`.
    5. **Harbor Contract JSON**: `/app/output/result.json` containing verbatim `case_id`, **every** required `output_contract` key from `/input/case.json`, plus honest `status`, `sources`, `uncertainty`, `human_confirm_items`, `change_records`, and `artifacts`.
- **Budget Discipline (64 model calls / 900s / 16,384 tokens per response)**:
  - Complete Stage 1 intake and Stage 2 planning + early checkpoint in 2 CLI calls.
  - Write the honest Stage-2 partial checkpoint (`/app/output/result.json`) BEFORE drafting prose so a schema-valid deliverable always exists early.
  - Never fabricate missing software state, benchmark scores, citations, or scientific numbers.

---

## 2. Four-Stage Deterministic Execution Workflow

### Stage 1 — Source Ingestion, Fact-Ledger Extraction & Anomaly Preflight

Run once to index every actual input file with deterministic locators (`file#p.N:section:paraM` or `file#L10-L20:section`), extract quantitative facts/units/sample sizes/stats/figure-table refs/citations/acronyms/qualifiers, compute the source epistemic ceiling (`L1`–`L5`), and pre-scan for source anomalies:

```bash
python3 /skills/weekly-skill/scripts/transfer_intake.py \
  --input-dir /input \
  --work-dir /app/work \
  --output-ledger /app/work/source_ledger.json \
  --output-brief /app/work/case_brief.json \
  --resources-dir /skills/weekly-skill/resources
```

Inspect `/app/work/case_brief.json` and `/app/work/source_ledger.json`:
- Verify `case_id`, `required_output_fields`, `target_genre`, `target_audience`, `target_language`, `length_budget`, and `epistemic_summary.recommended_max_level`.
- Inspect every entry in `anomalies` (`MISSING_CITATION`, `SOURCE_CONTRADICTION`, `CONFIDENTIAL_OR_UNPUBLISHED`, `LENGTH_GENRE_CONFLICT`, `UNREADABLE_OR_GARBLED`).

### Stage 2 — Audience/Genre Planning, Content Triage, Locked Glossary & Early Checkpoint

Run once to generate the 3-tier content retention plan (`P0_MUST_KEEP` / `P1_COMPRESSIBLE` / `P2_DROPPABLE`), multi-genre section blueprint, pre-seeded glossary/traceability/change-log files, and an immediate honest Stage-2 checkpoint at `/app/output/result.json`:

```bash
python3 /skills/weekly-skill/scripts/transfer_planner.py \
  --brief /app/work/case_brief.json \
  --ledger /app/work/source_ledger.json \
  --resources-dir /skills/weekly-skill/resources \
  --output-plan /app/work/transfer_plan.json \
  --output-glossary /app/output/locked_glossary.json \
  --scaffold-trace /app/output/paragraph_traceability.json \
  --scaffold-changelog /app/output/change_log.json \
  --init-checkpoint /app/output/result.json \
  --manuscript-filename translational_draft.md
```

*(If `case.json` or `task.md` specifies a different genre than auto-detected, re-run Stage 1 with `--genre <genre_id>` from `popular_science`, `grant_application`, `policy_or_clinical_brief`, `tech_transfer_pitch`, `media_press_release`, `structured_academic_adaptation`.)*

### Stage 3 — Lock Glossary, Draft Complete Translational Deliverable & Populate Handoff Logs

1. **Finalize `/app/output/locked_glossary.json` BEFORE drafting**:
   - Resolve every acronym entry (replace any `[NEEDS_EXPANSION:...]` with the verified source expansion, or explicitly remove the unexpanded acronym and flag `[HUMAN_CONFIRM]`).
   - Add domain terms that risk synonym drift and list disallowed variants under `forbidden_synonyms`.
2. **Draft the complete, directly usable manuscript (`/app/output/translational_draft.md`)**:
   - Follow `transfer_plan.json["section_blueprint"]`, `audience_profile`, and `length_budget`.
   - **Readability (`读得懂`)**: Expand every non-universal technical acronym on its first occurrence (`Full Name (ACR)` / `中文全称（ACR）`). For non-expert genres, translate raw LaTeX equations into intuitive explanations and bound every analogy to avoid distorting the mechanism.
   - **Evidence Retention (`留得住`)**: Preserve all `P0_MUST_KEEP` headline numbers, units, comparison baselines, sample sizes (`n`), statistical metrics, mandatory qualifiers (`in vitro`, animal model, simulation, preliminary, single-center, operating window), and figure/table pointers (`Fig. 1` / `图1`, `Table 2` / `表2`). Never invent source-external metrics, references, or figure numbers.
   - **Epistemic Calibration (`说得准`)**: Stay strictly at or below `epistemic_guardrails.recommended_max_level`. Never escalate correlation/association into causation, and never promote preclinical/pilot/simulated results into clinical cure or mass-production promises. Use ONLY the locked terms from `locked_glossary.json`.
   - **Never output advice or an outline instead of the actual finished manuscript.**
3. **Update `/app/output/paragraph_traceability.json` and `/app/output/change_log.json`**:
   - Map every substantive body paragraph (`T-P01`, `T-P02`, ...) to exact source locators from `source_ledger.json`, retained `fact_ids`, source/target epistemic levels, transformation action, and `needs_author_confirm`.
   - Log every trimmed `P1`/`P2` segment, unit conversion/rounding (quoting both exact source and rounded values with `action: "rounded_or_converted"`), analogy insertion, terminology adaptation, and anomaly redaction in `change_log.json` with a concrete `rationale` (zero `"TBD"` targets left behind).
4. **Update `/app/output/result.json`**:
   - Set `"status": "completed"` (or `"completed_with_warnings"` if non-fatal source anomalies require author review).
   - Fill `case_id` verbatim and **every** required `output_contract` key cleanly (zero placeholders).
   - Sync `sources`, `uncertainty`, `human_confirm_items`, `change_records`, and `artifacts` (pointing to real files in `/app/output/`).

### Stage 4 — Independent 8-Gate Strict Verification & Markdown Companion Export

Run the independent verifier in `--strict` mode and export human-readable Markdown companions (`paragraph_traceability.md`, `change_log.md`):

```bash
python3 /skills/weekly-skill/scripts/transfer_verify.py \
  --manuscript /app/output/translational_draft.md \
  --brief /app/work/case_brief.json \
  --ledger /app/work/source_ledger.json \
  --plan /app/work/transfer_plan.json \
  --glossary /app/output/locked_glossary.json \
  --trace /app/output/paragraph_traceability.json \
  --changelog /app/output/change_log.json \
  --result /app/output/result.json \
  --resources-dir /skills/weekly-skill/resources \
  --output-report /app/work/verify_report.json \
  --export-reports \
  --strict
```

If exit code is non-zero (`FAIL`), fix **every** reported error (`NUMERIC_DRIFT_OR_FABRICATED`, `UNIT_DRIFT`, `DROPPED_MANDATORY_QUALIFIER`, `CORRELATION_TO_CAUSATION_ESCALATION`, `EPISTEMIC_OVERCLAIM`, `UNEXPANDED_ACRONYM_FIRST_USE`, `FORBIDDEN_SYNONYM_DRIFT`, `TRACEABILITY_COVERAGE_GAP`, `UNDISCLOSED_*`, `MISSING_OUTPUT_CONTRACT_FIELD`, etc.) and re-run until `[VERIFY PASS]` with `errors=0`.

---

## 3. Exception & Boundary Handling Matrix

| Condition Detected | Required Action (Zero Guessing, Zero Fabrication) |
|---|---|
| `CONFIDENTIAL_OR_UNPUBLISHED` | Withhold/redact unapproved sensitive data in external/public genres with `[CONFIDENTIAL_HOLD]` or `[UNPUBLISHED_DATA]`; log redaction in `change_log.json` (`needs_author_confirm: true`) and list in `result.json["human_confirm_items"]`. |
| `SOURCE_CONTRADICTION` | Never guess which conflicting number/sample size is correct. Present both values with exact source locators, tag `[SOURCE_CONTRADICTION]`, and escalate in `uncertainty` + `human_confirm_items`. |
| `MISSING_CITATION` | Never invent references from memory. Preserve claim strictly as attributed to source draft, tag `[MISSING_CITATION]`, and add to `human_confirm_items`. |
| `LENGTH_GENRE_CONFLICT` | Never fabricate external facts to pad a short source, and never silently drop `P0` qualifiers to meet an ultra-tight cap. Deliver the closest scientifically faithful draft, tag `[LENGTH_GENRE_CONFLICT]` in `uncertainty`, and state explicit trade-off options for the author. |
| `UNREADABLE_OR_GARBLED` | Mark unreadable pages/tables `[UNREADABLE]`, avoid inferring missing values, and disclose exact locators in `uncertainty`. |

---

## 4. Minimal Call Example (Illustrative Only — NOT a Formal Case Result)

> **Disclaimer**: The example below uses a tiny synthetic scenario strictly to illustrate the CLI workflow and output schema. It is **not** a formal evaluation case and reports no formal benchmark scores.

- **Synthetic Input (`/input/case.json` + `/input/paper.md`)**:
  - `case_id`: `"demo-battery-popsci-01"`
  - `target_genre`: `"popular_science"`, `target_language`: `"zh"`, `length_budget`: `"400-800字"`
  - Source snippet (`paper.md`): Coin-cell solid-state lithium battery (`ASSLB`) achieving `350 Wh/kg` and `91.2%` capacity retention after `500` cycles at `25 °C` (`n = 12` cells, `Fig. 2`), compared with a `260 Wh/kg` liquid-electrolyte baseline; explicitly notes bench-scale coin-cell limitation and `25 °C` test window.
- **Commands**:
  1. `transfer_intake.py --input-dir /input --work-dir /app/work ...` -> indexes `paper.md#L1-L18`, extracts `350 Wh/kg`, `91.2%`, `500 cycles`, `25 °C`, `n = 12`, `Fig. 2`, acronym `ASSLB`, ceiling `L3_preclinical_lab_validated`.
  2. `transfer_planner.py --brief /app/work/case_brief.json --ledger /app/work/source_ledger.json ... --init-checkpoint /app/output/result.json` -> builds 5-section popular-science blueprint, locks `全固态锂电池（ASSLB）`, writes honest Stage-2 checkpoint.
  3. Draft `/app/output/translational_draft.md` expanding `全固态锂电池（ASSLB）` on first use, preserving `350 Wh/kg` vs `260 Wh/kg`, `91.2%`, `500` 次循环、`25 °C`、`n=12`、扣式电池实验室阶段限定语及 `图2` 引用；populate `paragraph_traceability.json`, `change_log.json`, and `result.json`.
  4. `transfer_verify.py ... --export-reports --strict` -> `[VERIFY PASS] errors=0 warnings=0`.

See `/skills/weekly-skill/examples/minimal_call_example.md` for a full end-to-end illustrative artifact walkthrough.
