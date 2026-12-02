# Minimal Illustrative End-to-End Example

> **[ILLUSTRATIVE EXAMPLE ONLY — NOT A FORMAL BENCHMARK CASE OR MEASURED LAB RESULT]**
> All inputs, prospective resource contracts, and illustrative outputs below are synthetic examples created solely to demonstrate the Skill's CLI interfaces, multi-version `generate_and_revise_plan` workflow, deterministic arithmetic, and grounding verification.

---

## 1. Illustrative Input Directory (`/input/`)

### `/input/case.json`
```json
{
  "case_id": "EXAMPLE-SYNTH-CATALYST-001",
  "mode": "generate_and_revise_plan",
  "candidate_versions_required": 3,
  "output_contract": {
    "required_fields": [
      "case_id",
      "status",
      "selected_version_id",
      "candidate_plans",
      "experimental_plan",
      "source_grounded_facts",
      "planning_assumptions",
      "expected_outcomes",
      "confirmations_required",
      "sources",
      "uncertainty",
      "change_records"
    ]
  },
  "prospective_contract": {
    "currency": "USD",
    "budget_limit": 2400,
    "time_limit_hours": 36,
    "parameter_domains": [
      {"name": "temperature_c", "levels": [40, 60, 80], "min": 40, "max": 80, "unit": "degC"},
      {"name": "catalyst_mol_pct", "levels": [0.5, 1.0, 2.0], "min": 0.5, "max": 2.0, "unit": "%"},
      {"name": "residence_min", "levels": [15, 30, 60], "min": 15, "max": 60, "unit": "min"}
    ],
    "reagents": [
      {
        "name": "Pd-Ligand Premix (Prospective Contract)",
        "unit": "mL",
        "pack_size": 50,
        "pack_price": 320,
        "stock_available": 5,
        "substitutable": false
      }
    ],
    "equipment": [
      {
        "name": "Parallel Microreactor Rig MR-12",
        "batch_capacity": 12,
        "setup_hours": 1.0,
        "hours_per_batch": 3.0,
        "teardown_hours": 1.0,
        "slot_granularity_hours": 1.0,
        "hourly_rate": 85,
        "max_bookable_hours": 24
      }
    ]
  }
}
```

### `/input/task.md`
```markdown
# Illustrative Task: Optimize Microreactor Conversion Under Prospective Budget & Booking Contracts
- Objective: Maximize conversion (%) across temperature (40, 60, 80 degC), catalyst loading (0.5, 1.0, 2.0 %), and residence time (15, 30, 60 min).
- Prior pilot note (illustrative): baseline conversion at 40 degC / 0.5% / 15 min was 42.0% with SD 5.0%.
- Safety note: Perform solvent handling inside certified chemical fume hood; EHS sign-off required prior to execution.
- Deliverable: Produce 3 versioned candidate plans (v1, v2, v3) within budget <= 2400 USD and makespan <= 36 hours.
```

---

## 2. Exact CLI Invocations

```bash
# Stage 0: Extract source-grounded constraints & numeric ledger
python3 /skills/weekly-skill/scripts/exp_intake_constraints.py \
  --input-dir /input \
  --work-dir /app/work

# Stage 2: Evaluate 3 versioned candidate plans (v1 full factorial -> v2 Taguchi L9 -> v3 Taguchi L9 + 2-block QC)
python3 /skills/weekly-skill/scripts/doe_power_optimizer.py \
  --spec /app/work/design_spec.json \
  --constraint-index /app/work/constraint_index.json \
  --out /app/work/doe_plan.json \
  --plan-csv /app/output/doe_runs.csv

# Stage 4: Run 8-gate grounding, arithmetic, anti-fabrication & contract verification
python3 /skills/weekly-skill/scripts/protocol_grounding_verify.py \
  --result /app/output/result.json \
  --case-json /input/case.json \
  --constraint-index /app/work/constraint_index.json \
  --doe-plan /app/work/doe_plan.json \
  --protocol-md /app/output/experimental_plan.md \
  --out /app/work/verification_report.json
```

---

## 3. Illustrative Multi-Version Output Excerpt (`doe_plan.json`)

> **[ILLUSTRATIVE COMPUTATION OUTPUT]**

```json
{
  "mode": "multi_version",
  "recommended_version_id": "v3",
  "version_comparison": [
    {
      "version_id": "v1",
      "label": "Naive 3^3 full factorial (3 reps + 6 controls)",
      "design_type": "full_factorial",
      "base_conditions": 27,
      "total_units": 87,
      "total_cost": 3665.0,
      "budget_feasible": false,
      "makespan_hours": 28.0,
      "time_feasible": true,
      "violation_count": 2,
      "overall_feasible": false
    },
    {
      "version_id": "v2",
      "label": "Taguchi L9 screening (3 reps + 6 controls)",
      "design_type": "taguchi",
      "base_conditions": 9,
      "total_units": 33,
      "total_cost": 1615.0,
      "budget_feasible": true,
      "makespan_hours": 15.0,
      "time_feasible": true,
      "violation_count": 0,
      "overall_feasible": true
    },
    {
      "version_id": "v3",
      "label": "Taguchi L9 + 3-block QC hardened (3 reps + 9 controls)",
      "design_type": "taguchi",
      "base_conditions": 9,
      "total_units": 36,
      "total_cost": 1645.0,
      "budget_feasible": true,
      "makespan_hours": 15.0,
      "time_feasible": true,
      "violation_count": 0,
      "overall_feasible": true
    }
  ]
}
```

---

## 4. Illustrative `result.json` Structure & Verification Verdict

> **[ILLUSTRATIVE OUTPUT EXCERPT — NOT ACTUAL LAB MEASUREMENTS]**

```json
{
  "case_id": "EXAMPLE-SYNTH-CATALYST-001",
  "status": "completed",
  "selected_version_id": "v3",
  "experimental_plan": {
    "total_experimental_units": 36,
    "total_cost": 1645.0,
    "makespan_hours": 15.0,
    "controls": [
      {
        "name": "No-Catalyst Negative Control",
        "control_type": "negative",
        "units": 3,
        "confounder_addressed": "Rules out non-catalytic thermal background conversion",
        "expected_behavior": "Conversion < 5% [EXPECTED_OUTCOME_NOT_MEASURED]"
      },
      {
        "name": "Reference Baseline Positive Control",
        "control_type": "positive",
        "units": 3,
        "confounder_addressed": "Confirms microreactor heat transfer and catalyst activity",
        "expected_behavior": "Conversion near pilot 42.0% (+/- 10%) [EXPECTED_OUTCOME_NOT_MEASURED]"
      },
      {
        "name": "Solvent Blank",
        "control_type": "blank",
        "units": 3,
        "confounder_addressed": "Detects GC carryover or baseline drift across batches",
        "expected_behavior": "Peak area below LOD [EXPECTED_OUTCOME_NOT_MEASURED]"
      }
    ]
  },
  "source_grounded_facts": [
    {
      "fact": "Prospective budget limit is 2400 USD [ORGANIZER_PROSPECTIVE_CONTRACT]",
      "source_id": "SRC-01",
      "locator": "case.json#prospective_contract.budget_limit"
    },
    {
      "fact": "Illustrative prior pilot baseline conversion 42.0% with SD 5.0% [SOURCE_GROUNDED]",
      "source_id": "SRC-02",
      "locator": "task.md:L3-L3"
    }
  ],
  "planning_assumptions": [
    "Minimum clinically/practically meaningful improvement delta = +15% conversion assumed for planning [ASSUMED_FOR_PLANNING].",
    "10% reagent dead-volume overage factor assumed for manifold priming [ASSUMED_FOR_PLANNING]."
  ],
  "expected_outcomes": [
    "Expected optimal Taguchi L9 factor combination to improve conversion by >= 15 percentage points relative to baseline [EXPECTED_OUTCOME_NOT_MEASURED]."
  ],
  "confirmations_required": [
    "Chemical fume hood certification and institutional EHS protocol review [REQUIRES_EXPERT_CONFIRMATION].",
    "Live MR-12 booking availability and real supplier reagent pricing before procurement [REQUIRES_EXPERT_CONFIRMATION]."
  ],
  "sources": [
    {"source_id": "SRC-01", "rel_path": "case.json"},
    {"source_id": "SRC-02", "rel_path": "task.md"}
  ],
  "uncertainty": [
    "Taguchi L9 aliases two-factor interactions; a Phase 2 confirmation run is required before claiming global optimality."
  ],
  "change_records": [
    {
      "from_version": "v1",
      "to_version": "v2",
      "summary": "Replaced 3^3 full factorial (87 units, 3665 USD, BUDGET_OVERFLOW & BOOKING_OVERFLOW) with Taguchi L9 (33 units, 1615 USD, feasible)."
    },
    {
      "from_version": "v2",
      "to_version": "v3",
      "summary": "Added 3 per-batch solvent blanks (36 units = exact 3x12 MR-12 batches, 1645 USD) to guard against GC carryover with zero extra booking hours."
    }
  ]
}
```

Expected stdout from Script 3 on the complete illustrative bundle:
```text
[VERIFY_PASS] errors=0 | warnings=0 | report=/app/work/verification_report.json
  gate1_contract_and_case_id: PASS
  gate2_epistemic_separation: PASS
  gate3_source_and_numeric_grounding: PASS
  gate4_constraints_and_arithmetic: PASS
  gate5_control_completeness: PASS
  gate6_anti_fabrication: PASS
  gate7_six_elements_and_fmea: PASS
  gate8_versioning_and_changes: PASS
```
