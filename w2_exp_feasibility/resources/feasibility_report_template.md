# Experimental Protocol Feasibility Assessment Report

> **Epistemic Scope Notice**: This assessment is a source-grounded prospective feasibility audit based strictly on the provided `/input/` protocol documents, scientific sources, and organizer resource/price/booking contracts. It does **not** constitute real laboratory approval, binding vendor price quotes, institutional IRB/IACUC/biosafety sign-off, or measured future experimental outcomes.

## 1. Case Metadata & Document Provenance

| Field | Value |
|---|---|
| `case_id` | `{{case_id}}` |
| Run Status | `{{status}}` |
| Recommended Plan / Version | `{{recommended_plan_id}}` |
| Overall Calibrated Verdict | `{{overall_verdict}}` |
| Source Files Indexed | `{{source_count}}` (with SHA-256 provenance hashes below) |

### Source Provenance & Version Fingerprint

| Source ID | Relative Path | Detected Role | SHA-256 (12-char) | Pages / Lines | Parse Status |
|---|---|---|---|---|---|
{{provenance_rows}}

## 2. Executive Feasibility Verdict & Actionable Conditions

- **Calibrated Verdict**: `{{overall_verdict}}`
- **Summary Decision**: {{executive_summary}}
- **Mandatory Pre-Execution Conditions / Stop-Go Gates**:
{{mandatory_conditions_list}}

## 3. Multi-Version Candidate Plan Comparison (Versioned Feasibility Review)

| Plan / Version ID | Total Runs / Samples | Estimated Cost vs Cap | Critical Path vs Deadline | Bounds / Domain Violations | Statistical Power (est.) | Hard Blockers | Solvable Constraints | Missing Gaps | Verdict |
|---|---|---|---|---|---|---|---|---|---|
{{version_comparison_rows}}

### Version-to-Version Diff & Selection Rationale
{{version_diff_notes}}

## 4. Seven-Axis Constraint-vs-Requirement Ledger

| Axis | Check ID | Requirement from Plan | Contract / Source Evidence (Locator) | Resource State / Status | Classification | Action / Condition |
|---|---|---|---|---|---|---|
{{seven_axis_rows}}

## 5. Quantitative Arithmetic, Bounds & Power Audit

### 5.1 Sample / Run Matrix Arithmetic
{{run_matrix_block}}

### 5.2 Itemized Cost Rollup vs Budget Cap
| Item | Category | Qty / Units | Pack / Unit Pricing (Locator) | Line Total | Availability State | Basis |
|---|---|---|---|---|---|---|
{{budget_rows}}

### 5.3 Critical-Path Timeline vs Deadline
| Step ID | Description | Occupancy / Labor / Wait / Lead Time | Dependencies | Cumulative End | Bottleneck? | Locator |
|---|---|---|---|---|---|---|
{{timeline_rows}}

### 5.4 Physical, Instrumental & Finite Parameter Domain Checks
| Parameter | Proposed Value | Allowed Domain / Instrument Limit | Tolerance Basis | Status | Locator |
|---|---|---|---|---|---|
{{parameter_bounds_rows}}

### 5.5 Statistical Power & Minimum Detectable Effect (MDE) Check
{{statistical_power_block}}

## 6. Bottleneck FMEA Risk Matrix & Contingency Paths

| Risk ID | Axis | Failure Mode & Trigger | S | L | D | RPN | Degradation / Fallback Path | Human Escalation Stop-Go Gate | Locator |
|---|---|---|---|---|---|---|---|---|---|
{{fmea_rows}}

## 7. Actionable Redesign & Mitigation Options

{{redesign_options_block}}

## 8. Epistemic Boundary & Confirmation Checklist

### 8.1 Source-Grounded Facts (`source_grounded_facts`)
{{source_grounded_facts_block}}

### 8.2 Planning Assumptions (`planning_assumptions` — `[ASSUMED_FOR_ESTIMATE]`)
{{planning_assumptions_block}}

### 8.3 Missing Information Blockers (`missing_information_blockers` — `[NOT_REPORTED]`)
{{missing_information_blockers_block}}

### 8.4 Mandatory Safety, Ethics, Equipment & Expert Confirmation Items (`[NEEDS_LAB_VERIFICATION]`)
{{confirmation_items_block}}

## 9. Change Records & Uncertainty Summary
{{change_records_and_uncertainty_block}}
