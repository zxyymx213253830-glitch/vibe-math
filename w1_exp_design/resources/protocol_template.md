# Executable Experimental Plan & Contingency Protocol Template

> **Epistemic Boundary Notice**: This document is a prospective experimental design plan. Prospective resource/price/booking figures reflect organizer contracts (`[ORGANIZER_PROSPECTIVE_CONTRACT]`) or tagged estimates (`[ASSUMED_FOR_PLANNING]`)—not formal vendor quotes, executed lab measurements, or granted EHS/IRB/IACUC approvals.

## 1. Metadata, Input Provenance & Version Summary

- **Case ID**: `<verbatim case_id from /input/case.json>`
- **Plan Status**: `<completed | partial | constraint_conflict | infeasible>`
- **Selected Plan Version**: `<v3 / v2 / v1>`
- **Primary Sources Indexed**:
  - `SRC-01`: `<rel_path>` (`<status>`, `<backend>`)

### Candidate Plan Version Comparison (for `generate_and_revise_plan` workflows)

| Version | DOE Type | Total Units | Planned Power | Prospective Cost | Critical-Path Makespan | Violations | Feasible? | Key Revision Rationale |
|---|---|---:|---:|---:|---:|---:|---|---|
| `v1` | `<e.g. full_factorial>` | `<N1>` | `<p1>` | `<C1>` | `<T1 h>` | `<V1>` | `<No/Yes>` | Initial unoptimized baseline |
| `v2` | `<e.g. taguchi L9>` | `<N2>` | `<p2>` | `<C2>` | `<T2 h>` | `<V2>` | `<Yes>` | Constraint-optimized DOE & batching |
| `v3` | `<e.g. taguchi L9 + RCBD>` | `<N3>` | `<p3>` | `<C3>` | `<T3 h>` | `<V3>` | `<Yes>` | Risk-hardened blocking & QC gates |

---

## 2. Research Objective, Testable Hypotheses & Decision Rules

- **Research Objective** (`[SOURCE_GROUNDED]` `<locator>`): `<concise objective>`
- **Null Hypothesis (`H0`)**: `<falsifiable H0>`
- **Alternative Hypothesis (`H1`)**: `<falsifiable H1>`
- **Primary Endpoint & Quantitative Acceptance Rule** (`[EXPECTED_OUTCOME_NOT_MEASURED]`): `<metric, direction, threshold, alpha>`

---

## 3. Operational Variable Definitions & Finite Parameter Domains

| Role (`IV`/`DV`/`CV`/`Confounder`) | Variable Name | Operational Definition & Measurement Method | Unit | Planned Levels / Allowed Domain | Hard Bound & Out-of-Range Action | Provenance Tag & Locator |
|---|---|---|---|---|---|---|
| `IV` | `<factor_1>` | `<how set/verified>` | `<unit>` | `<levels>` | `<min–max; abort/clamp action>` | `[SOURCE_GROUNDED]` `<loc>` |
| `DV` | `<response_1>` | `<assay/instrument, LOD/LOQ>` | `<unit>` | `<measurement range>` | `<re-dilute/re-run if out of range>` | `[SOURCE_GROUNDED]` `<loc>` |
| `CV` | `<controlled_1>` | `<setpoint +/- tolerance>` | `<unit>` | `<target>` | `<log deviation & flag batch>` | `[ASSUMED_FOR_PLANNING]` |
| `Confounder` | `<nuisance_1>` | `<batch/day/operator drift>` | `—` | `<blocked / randomized>` | `<include block covariate>` | `[ASSUMED_FOR_PLANNING]` |

---

## 4. Control Matrix & Randomization Design

| Control Name | Control Type | Units / Replicates | Confounder / Failure Mode Ruled Out | Expected Acceptance Behavior (`[EXPECTED_OUTCOME_NOT_MEASURED]`) |
|---|---|---:|---|---|
| `<Blank>` | `blank` | `<n>` | Background signal, reagent contamination, baseline drift | Signal below LOD / baseline cutoff |
| `<Negative / Vehicle>` | `negative` | `<n>` | Solvent/matrix/sham effect without active treatment | Within baseline reference window |
| `<Positive Benchmark>` | `positive` | `<n>` | False-negative assay or dead reagent failure | Clear positive response above QC threshold |

- **Randomization & Blocking Scheme**: `<DOE type, deterministic seed, block structure, run-order drift correlation diagnostics from doe_plan.json>`

---

## 5. Statistical Power & Sample-Size Justification

- **Statistical Test**: `<two_sample_t | paired_t | one_way_anova | two_proportion_z>`
- **Assumed/Grounded Inputs**: `<effect size, SD/proportions, alpha, target_power, attrition_rate — each tagged [SOURCE_GROUNDED] or [ASSUMED_FOR_PLANNING]>`
- **Exact Deterministic Output (`doe_plan.json`)**:
  - Required evaluable sample size: `<n_req>` (enrolled after attrition: `<n_enroll>`)
  - Planned sample size & achieved power: `<n_plan>` -> `<achieved_power>`
  - Sensitivity sweep (`0.8x / 1.0x / 1.25x` effect size): `<table or summary>`

---

## 6. Equipment, Materials & Substitutability Binding

| Category | Item / Model | Operating Range / Spec | Quantity Needed (w/ Overage) | Pack / Slot Sizing | Prospective Cost (`[ORGANIZER_PROSPECTIVE_CONTRACT]` / `[ASSUMED_FOR_PLANNING]`) | Substitutable? | Fallback Alternative | Source Locator |
|---|---|---|---:|---|---:|---|---|---|
| Equipment | `<model>` | `<range>` | `<hours / batches>` | `<slot rounding>` | `<cost>` | `No` / `Yes` | `<fallback>` | `<loc>` |
| Reagent | `<name>` | `<grade/conc>` | `<qty>` | `<packs>` | `<cost>` | `Yes` / `No` | `<fallback>` | `<loc>` |

---

## 7. Resource Arithmetic, Critical-Path Schedule & Go/No-Go Milestones

- **Total Experimental Units**: `<treatment_units>` treatments + `<control_units>` controls = **`<total_units>`**
- **Prospective Cost Breakdown**: Per-unit `<A>` + Fixed `<B>` + Reagents `<C>` + Equipment `<D>` = **`<Total>`** vs Budget Ceiling `<Limit>` (Margin: `<Margin>`, Utilization: `<Pct>%`)
- **Critical-Path Schedule**: Sequential Sum `<Seq h>` -> Parallel Makespan **`<Makespan h>`** (Critical Path: `<S1 -> S2 -> ...>`) vs Time Limit `<TimeLimit h>`

| Step ID | Procedure Step | Equipment | Duration (h) | Depends On | Earliest Start–Finish | Go / No-Go QC Gate |
|---|---|---|---:|---|---|---|
| `S1` | `<prep & calibration>` | `<eq>` | `<h>` | `—` | `0.0–...` | Calibration & blank QC pass |

---

## 8. FMEA Risk Register & Abnormal Handling

| Risk ID | Category | Failure Mode | S | L | D | RPN | Quantitative Trigger Metric | Preventive Mitigation | Stop-Loss / Abort Criterion | Fallback Path |
|---|---|---|---:|---:|---:|---:|---|---|---|---|
| `R01` | `<category>` | `<failure mode>` | `5` | `2` | `1` | `10` | `<threshold>` | `<preventive control>` | `<hard stop condition>` | `<alternative protocol>` |

---

## 9. Epistemic Ledger & Mandatory Expert Confirmations

### A. Source-Grounded Facts (`[SOURCE_GROUNDED]` / `[ORGANIZER_PROSPECTIVE_CONTRACT]`)
- `<fact>` (`<source_id>`, `<locator>`)

### B. Planning Assumptions (`[ASSUMED_FOR_PLANNING]`) & Uncertainties (`[MISSING_IN_SOURCE]`)
- `<assumption, sensitivity impact, and how to validate>`

### C. Mandatory Pre-Execution Confirmations (`[REQUIRES_EXPERT_CONFIRMATION]`)
- [ ] **Safety / EHS / Biosafety**: `<specific chemical/biological/electrical review required before lab start>`
- [ ] **Ethics / Regulatory (IRB / IACUC / Data Governance)**: `<if applicable or N/A verification>`
- [ ] **Equipment Availability & Calibration**: `<confirm live facility booking calendar and calibration certificate>`
- [ ] **Reagent Lot & Live Inventory / Procurement**: `<confirm live stock and real supplier quote before purchase>`
- [ ] **Domain Expert / Principal Investigator Sign-Off**: `<confirm assumed effect size, abort thresholds, and primary endpoint>`
