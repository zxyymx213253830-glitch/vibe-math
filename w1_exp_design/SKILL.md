---
name: experiment-design-optimization
description: >-
  Source-grounded experimental design, optimization, and revision workflow. Converts fixed
  research objectives, actual scientific inputs, finite parameter domains, and prospective
  resource/price/booking contracts into schedulable, verifiable experimental plans (single or
  multi-version v1/v2/v3) with deterministic DOE matrices, exact power/sample-size math,
  real cost/booking/critical-path arithmetic, control rationale, FMEA contingencies, and
  automated grounding and anti-fabrication auditing.
---

# Experiment Design & Optimization Skill (`w1_exp_design`)

## 1. Purpose, Scope & Hard Epistemic Boundaries

Use this skill whenever tasked with **generating, comparing, revising, or optimizing an experimental plan** from fixed research objectives, actual scientific files, finite parameter domains, and prospective resource/price/booking constraints.

**In scope (6 mandatory scientific elements):**
1. **Hypotheses & Operational Variables**: Falsifiable `H0`/`H1`, operational definitions of independent (`IV`), dependent (`DV` + measurement method, instrument, unit, LOD/LOQ), controlled (`CV`), and confounding/nuisance variables.
2. **Controls & Confounder Elimination**: Blank, negative, positive, vehicle/sham, dose/calibration gradient, and replicate controls—each mapped explicitly to the confounder or failure mode it rules out.
3. **Equipment & Materials Binding**: Exact source-grounded equipment models, operating ranges, booking contracts, reagent/consumable specs, overage/pack sizing, and `substitutable` vs `non_substitutable` tags.
4. **Time, Cost & Booking Arithmetic**: Deterministic run/unit counts, pack rounding, booking hours, DAG parallel critical-path makespan, and total cost vs budget ceilings.
5. **Finite Parameter Domains & Provenance**: Allowed levels/ranges, units, out-of-range handling, and source provenance (`equipment_manual` / `pilot_data` / `literature_source` / `[ASSUMED_FOR_PLANNING]`).
6. **FMEA Risks, Stop-Loss & Expert Confirmations**: Quantitative failure triggers, abort criteria, mitigations, fallback paths, and explicit handoff of safety/ethics/availability confirmations.

**Out of scope / Strictly Forbidden:**
- Do **not** write generic textbook checklists ("prepare samples -> set controls -> measure -> analyze", "be careful") without concrete parameters, arithmetic, and triggers.
- Do **not** fabricate observed lab measurements, future experimental responses, formal vendor quotes, granted IRB/IACUC/EHS/biosafety approvals, missing PDF contents, or self-invented benchmark scores.
- Do **not** perform full literature-review essays or post-hoc statistical analysis of measured external datasets unless directly needed to extract baseline planning parameters from `/input/`.
- Planning scenarios with organizer prospective price/booking contracts are **not** actual lab runs, binding vendor quotes, or granted safety approvals.

---

## 2. Harbor Runtime Contract & Execution Budget Discipline

- **Installed skill root**: `/skills/weekly-skill`
  - Scripts: `/skills/weekly-skill/scripts/exp_intake_constraints.py`, `/skills/weekly-skill/scripts/doe_power_optimizer.py`, `/skills/weekly-skill/scripts/protocol_grounding_verify.py`
  - Reusable resources: `/skills/weekly-skill/resources/exp_design_checklist.json`, `/skills/weekly-skill/resources/protocol_template.md`
- **Actual runtime inputs**: `/input/case.json`, `/input/task.md`, and all actual scientific/contract files under `/input/` (`.pdf`, `.json`, `.yaml`, `.csv`, `.md`, `.txt`, `.tex`, `.docx`, `.xlsx`). **Always read actual files—never assume content from filenames or domain labels.**
- **Scratch directory**: `/app/work/` (all intermediate JSON/CSV/specs/verification logs go here).
- **Final deliverables**: `/app/output/`
  - `/app/output/result.json` — MUST preserve verbatim `case_id` and **every** field declared in `/input/case.json` -> `output_contract`, plus honest `status`, `sources`, `uncertainty`, `change_records`, and explicit epistemic separation (`source_grounded_facts`, `planning_assumptions`, `expected_outcomes`, `confirmations_required`).
  - `/app/output/experimental_plan.md` — Editable human-readable protocol (following `/skills/weekly-skill/resources/protocol_template.md`).
  - `/app/output/doe_runs.csv` — Randomized, reproducible DOE run schedule exported by Script 2.
  - If any Office/slide/diagram artifact (`.docx`, `.pptx`, `.xlsx`, `.svg`) is also requested by `output_contract`, render real PDF/PNG inspection previews using the environment's preinstalled renderer and inspect them before finalizing.
- **Budget & Early Checkpointing (`64 requests / 900 seconds / 16384 tokens per response`)**:
  - Complete Stage 0 (Intake) and Stage 2 (DOE + Arithmetic) within the first **10–15 model calls**.
  - Write an honest, schema-valid **early checkpoint** of `/app/output/result.json` (passing Script 3 or explicitly listing open items under `status: "partial"`) before **request 25 or 350 seconds**, then iteratively optimize (`v1 -> v2 -> v3`) and re-verify. Never risk timeout with zero `/app/output/result.json`.

---

## 3. Epistemic Honesty Tagging Standard

Use these exact tags consistently in `result.json` and `experimental_plan.md`:

| Tag | Meaning & Required Usage |
|---|---|
| `[SOURCE_GROUNDED]` | Directly extracted from an actual file in `/input/` with exact `source_id` and `locator`. |
| `[ORGANIZER_PROSPECTIVE_CONTRACT]` | Prospective price, pack size, hourly rate, booking window, or ceiling stated in `/input/` contracts (not a real vendor quote). |
| `[ASSUMED_FOR_PLANNING]` | Assumed effect size, SD, attrition, overage, or step duration absent from `/input/`; must include rationale and sensitivity impact. |
| `[EXPECTED_OUTCOME_NOT_MEASURED]` | Predicted control response, hypothesis acceptance target, or projected yield—never presented as observed lab data. |
| `[MISSING_IN_SOURCE]` | Required parameter (budget, range, pilot SD, safety rule) absent from `/input/`; state impact and confirmation needed. |
| `[UNREADABLE]` | Scanned/garbled PDF page or unsupported file that could not be extracted cleanly; do not guess contents. |
| `[REQUIRES_EXPERT_CONFIRMATION]` | Safety/EHS/IRB/IACUC approval, real instrument booking confirmation, live reagent stock check, or domain-expert sign-off. |

---

## 4. Five-Stage Deterministic Workflow

### Stage 0 — Source Intake & Constraint Indexing (Mandatory First Action)

Run Script 1 to parse `/input/case.json`, `/input/task.md`, and every actual file under `/input/`:

```bash
python3 /skills/weekly-skill/scripts/exp_intake_constraints.py \
  --input-dir /input \
  --work-dir /app/work
```

Inspect `/app/work/case_brief.json` first (compact executive summary), then read specific locators in `/app/work/constraint_index.json` and the raw `/input/task.md` / `/input/case.json` so you know:
- Exact verbatim `case_id` and every required `output_contract` key.
- Whether `plan_version_requirement` calls for **multiple versioned candidate plans** (e.g., 3 versioned candidate plans `v1` / `v2` / `v3` for `generate_and_revise_plan`).
- Every finite parameter domain, hardware range, budget ceiling, time ceiling, prospective price/booking item, baseline metric, and `[MISSING_IN_SOURCE]` gap.

Optional: generate a pre-populated starter spec skeleton directly from `constraint_index.json`:

```bash
python3 /skills/weekly-skill/scripts/doe_power_optimizer.py \
  --constraint-index /app/work/constraint_index.json \
  --template /app/work/design_spec.json
```

### Stage 1 — Scientific Problem Framing & Candidate Spec Construction

Read `/skills/weekly-skill/resources/exp_design_checklist.json` and construct `/app/work/design_spec.json` directly from the grounded facts in `constraint_index.json`:
1. **Decompose Objective -> Testable Hypotheses**: Define `H0`, `H1`, primary quantitative endpoint, decision rule, and minimum practically meaningful effect.
2. **Operationalize Variables**: Assign each factor's finite domain (`levels` or `min`/`max`/`step`/`hard_min`/`hard_max` matching `/input/`), measurement unit, instrument, and confounders.
3. **Design Controls**: Include negative/blank/vehicle AND positive/benchmark/standard controls (plus calibration/dose gradients where relevant), documenting `confounder_addressed` and `[EXPECTED_OUTCOME_NOT_MEASURED]` acceptance criteria.
4. **Bind Resources & Workflow DAG**: Populate `resources` (`budget_limit`, `time_limit_hours`, `reagents` with `qty_per_unit`, `overage_factor`, `pack_size`, `pack_price`, `stock_available`, `substitutable`; `equipment_bookings` with `batch_capacity`, `setup_hours`, `hours_per_batch`, `teardown_hours`, `slot_granularity_hours`, `hourly_rate`, `max_bookable_hours`) and `workflow_steps` (`step_id`, `duration_hours`, `depends_on`) strictly from `/input/` locators.
5. **Specify Power & FMEA**: Configure `power_analysis` (`two_sample_t`, `paired_t`, `one_way_anova`, or `two_proportion_z`) with explicit `parameter_sources` locators (anything ungrounded is auto-tagged `[ASSUMED_FOR_PLANNING]`) and build concrete `risks` (severity, likelihood, detectability, `trigger_metric`, `mitigation`, `abort_criteria`, `fallback_path`).
6. **Multi-Version Candidate Plans (`generate_and_revise_plan`)**: Whenever the task requests multiple candidate plans (e.g., 3 versions) or the initial design violates budget/time/booking/power constraints, use a top-level `{"versions": [v1, v2, v3]}` spec:
   - **`v1`**: Initial comprehensive/naive baseline design (e.g., full factorial or unbatched schedule) to expose exact constraint bottlenecks transparently.
   - **`v2`**: Constraint-revised optimization (e.g., Taguchi `L8`/`L9`/`L16`, fractional factorial, Box-Behnken, face-centered CCD, maximin LHS, or parallelized/batched schedule) resolving budget/time/booking/domain violations while auditing power tradeoffs.
   - **`v3`**: Final risk-hardened & confirmation-ready plan (adding blocking/crossover or QC/control balance, go/no-go staging, and FMEA contingencies with verified margin).

### Stage 2 — Deterministic DOE, Power, Schedule & Contract Arithmetic

Run Script 2 to generate the exact DOE run matrix, statistical power/sample-size tables, reagent pack/booking/budget arithmetic, critical-path makespan, and FMEA scores:

```bash
python3 /skills/weekly-skill/scripts/doe_power_optimizer.py \
  --spec /app/work/design_spec.json \
  --constraint-index /app/work/constraint_index.json \
  --out /app/work/doe_plan.json \
  --plan-csv /app/output/doe_runs.csv
```

Review `/app/work/doe_plan.json`:
- Verify `overall_feasible == true` and `violation_count == 0` for the recommended version (if infeasible due to genuine contradictory input constraints, inspect `tradeoff_recommendations`, attempt a revised version, and if mathematically impossible under hard constraints, report `status: "infeasible"` honestly with the exact proof of conflict!).
- Never manually hand-calculate totals that contradict `doe_plan.json`; copy exact arithmetic (`total_experimental_units`, `cost_breakdown`, `critical_path_makespan_hours`, `achieved_power_at_planned_n`) directly from `doe_plan.json`.

### Stage 3 — Draft Deliverable & Early Checkpoint

1. Populate `/app/output/experimental_plan.md` following `/skills/weekly-skill/resources/protocol_template.md`, including all 6 elements, version comparison table (when multi-version), run schedule summary, FMEA table, epistemic separation table, and confirmation sign-off sheet.
2. Write `/app/output/result.json` satisfying:
   - Verbatim `case_id` from `/input/case.json`.
   - Every key mandated by `/input/case.json` -> `output_contract`.
   - Top-level Harbor fields: `status`, `sources`, `uncertainty`, `change_records`.
   - Explicit epistemic separation keys: `source_grounded_facts` (each with exact `source_id` + `locator`), `planning_assumptions`, `expected_outcomes`, `confirmations_required`.
   - Full structured experimental plan (hypotheses, operational variables, controls, equipment/materials with substitutability, DOE summary & parameters, exact cost/booking/critical-path arithmetic copied from `doe_plan.json`, FMEA risk matrix, and `candidate_plans` if multi-version).

### Stage 4 — Automated Grounding, Arithmetic & Anti-Fabrication Audit

Run Script 3 against your drafted `/app/output/result.json` and `/app/output/experimental_plan.md`:

```bash
python3 /skills/weekly-skill/scripts/protocol_grounding_verify.py \
  --result /app/output/result.json \
  --case-json /input/case.json \
  --constraint-index /app/work/constraint_index.json \
  --doe-plan /app/work/doe_plan.json \
  --protocol-md /app/output/experimental_plan.md \
  --out /app/work/verification_report.json
```

- **Exit code `0` (`PASS`)**: Zero critical errors across all 8 audit gates. Inspect any warnings; resolve if actionable, or document honestly in `uncertainty`.
- **Exit code `2` (`FAIL`)**: Read every `ERROR` entry in `/app/work/verification_report.json` (`code`, `path`, `remediation`), fix the root cause in `design_spec.json` / `result.json` / `experimental_plan.md`, re-run Script 2 if parameters/arithmetic changed, and re-run Script 3 until `[VERIFY_PASS]`!

---

## 5. Exception & Boundary Handling Matrix

| Condition | Detection Signal | Mandatory Action |
|---|---|---|
| **Missing budget, pricing, or equipment specs** | `missing_critical_inputs` in `case_brief.json` | Do **not** invent vendor prices or model numbers. Mark `[MISSING_IN_SOURCE]`, present relative run-count/time scaling, and list procurement/equipment confirmation under `confirmations_required`. |
| **Missing pilot SD / effect size** | `baseline_metrics` empty in `constraint_index.json` | Tag power inputs `[ASSUMED_FOR_PLANNING]`, report Script 2's `sensitivity_sweep` (`0.8x / 1.0x / 1.25x`), and recommend a small pilot sizing gate before committing full budget. |
| **Constraint conflict (budget vs sample size or time window vs runs)** | `BUDGET_OVERFLOW`, `TIME_LIMIT_OVERFLOW`, or `EQUIPMENT_BOOKING_OVERFLOW` in `doe_plan.json` | Apply deterministic revision (`v1 -> v2 -> v3`: Taguchi/LHS/Box-Behnken, batching, parallel DAG, or staged screening+confirmation). If no feasible design satisfies minimum statistical & control floors simultaneously, set `status: "constraint_conflict"` and quantify the exact deficit. |
| **Factor level outside hardware or finite domain** | `HARD_MIN/MAX_VIOLATION` or `SOURCE_DISCRETE_VIOLATION` | Restrict DOE strictly to `/input/` finite domains (`face_centered` CCD or `box_behnken` instead of out-of-bounds rotatable star points). |
| **Reagent stockout or booking window full** | `REAGENT_STOCK_SHORTAGE` or `EQUIPMENT_BOOKING_OVERFLOW` | Check `substitutable` flag; propose verified substitute or split-batch fallback in `v2`/`v3`, and flag live inventory/booking verification in `confirmations_required`. |
| **Scanned or garbled PDF in `/input/`** | `[UNREADABLE_PDF]` or `[UNREADABLE_OR_SCANNED_PAGE]` warning from Script 1 | Use preinstalled `pdftoppm` + OCR tool if available to inspect actual pages; if still unreadable, mark `[UNREADABLE]` in `uncertainty`—never fabricate numbers from filenames. |
| **Missing optional Python libraries** | Optional lib absent at runtime | Scripts 1–3 run natively on Python 3.8+ stdlib (`stdlib_exact_series`, `stdlib_yaml_fallback`, `pdftotext` fallback) with zero crashes. |
| **Approaching 64-call / 900s limit** | Remaining budget `< 12 calls` or elapsed `> 700s` | Emit best verified checkpoint immediately to `/app/output/result.json`, run Script 3 once, set honest `status: "partial"` if refinements remain, and list remaining work in `uncertainty`. |
