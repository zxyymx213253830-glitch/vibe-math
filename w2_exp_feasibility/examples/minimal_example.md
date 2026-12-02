# Minimal Illustrative Example (`exp-feasibility-auditor`)

> **ILLUSTRATIVE EXAMPLE ONLY**: All inputs, contract figures, candidate plans, and outputs below are synthetic and solely demonstrate the skill interface and 3-script workflow. They are **NOT** formal competition cases, whiteboards, real lab records, or binding vendor quotes.

## 1. Illustrative Input Directory (`/input/`)

### `/input/case.json`
```json
{
  "case_id": "ILLUSTRATIVE-BIO-001",
  "title": "Enzyme Thermal Stability Assay (Versioned Candidate Review)",
  "output_contract": {
    "required": [
      "case_id",
      "overall_verdict",
      "recommended_plan_id",
      "experimental_plan",
      "evidence_and_risks",
      "confirmations_and_gates",
      "source_grounded_facts",
      "planning_assumptions",
      "missing_information_blockers"
    ]
  }
}
```

### `/input/resource_contract.json`
```json
{
  "budget_cap": 3000,
  "currency": "USD",
  "deadline_days": 14,
  "equipment_catalog": [
    {
      "equipment_id": "PCR_THERM_A",
      "name": "Thermal Cycler A",
      "state": "available",
      "hourly_rate": 25,
      "booking_wait_days": 2,
      "max_total_hours": 40,
      "backup_count": 1,
      "limits": {"max_temp_c": 99}
    }
  ],
  "material_catalog": [
    {
      "material_id": "ENZ_KIT",
      "name": "Enzyme Assay Kit",
      "state": "needs_procurement",
      "unit": "reactions",
      "stock_qty": 0,
      "pack_size": 50,
      "pack_price": 400,
      "lead_time_days": 4
    }
  ],
  "finite_parameter_domains": {
    "temperature_c": {"allowed_values": [37, 45, 55, 65], "unit": "C", "basis": "SOP-ENZ-04"}
  },
  "ethics_records": [
    {"domain": "biosafety", "required_tier": "BSL-1 Registration", "status": "approved_in_source", "approval_id": "BSL1-EXAMPLE-01"}
  ]
}
```

### `/input/candidate_plans.json`
```json
{
  "candidate_plans": [
    {
      "plan_id": "plan_v1",
      "version": "v1",
      "hypotheses": ["Thermal stability decreases monotonically above 55 C."],
      "readout_criteria": ["Half-life t1/2 >= 30 min at 45 C by absorbance at 405 nm."],
      "controls": ["negative_control", "positive_control", "qc_gate"],
      "experimental_design": {
        "factors": [{"name": "temp", "levels": 4}, {"name": "buffer", "levels": 5}, {"name": "inhibitor", "levels": 3}],
        "replicates": 3,
        "batches": 2,
        "control_runs": 12,
        "explicit_total_runs": 60,
        "per_group_n": 3
      },
      "equipment_requirements": [{"equipment_id": "PCR_THERM_A", "hours_needed": 60}],
      "material_requirements": [{"material_id": "ENZ_KIT", "qty_per_run": 1}],
      "operating_parameters": [{"param_name": "temperature_c", "value": 105, "unit": "C", "equipment_ref": "PCR_THERM_A"}],
      "steps": [{"step_id": "S1", "name": "Incubation & Readout", "equipment_id": "PCR_THERM_A", "occupancy_hours": 60, "wait_hours": 12}]
    },
    {
      "plan_id": "plan_v2",
      "version": "v2",
      "hypotheses": ["Thermal stability at 45 C exceeds 55 C baseline by Cohen d >= 1.2."],
      "readout_criteria": ["Half-life t1/2 >= 30 min at 45 C with plate CV <= 10%."],
      "controls": ["negative_control", "positive_control", "qc_gate"],
      "contingencies": ["If QC CV > 10%, re-calibrate pipettes and repeat affected batch using reserve aliquots."],
      "experimental_design": {
        "factors": [{"name": "temp", "levels": 2}, {"name": "buffer", "levels": 2}],
        "replicates": 12,
        "batches": 1,
        "control_runs": 4,
        "per_group_n": 12,
        "effect_size_d": 1.2,
        "alpha": 0.05
      },
      "equipment_requirements": [{"equipment_id": "PCR_THERM_A", "hours_needed": 16}],
      "material_requirements": [{"material_id": "ENZ_KIT", "qty_per_run": 1}],
      "operating_parameters": [{"param_name": "temperature_c", "value": 45, "unit": "C", "tolerance": "+/-0.5 C", "tolerance_basis": "SOP-ENZ-04", "equipment_ref": "PCR_THERM_A"}],
      "steps": [{"step_id": "S1", "name": "Incubation & Readout", "equipment_id": "PCR_THERM_A", "occupancy_hours": 16, "wait_hours": 6}]
    }
  ]
}
```

## 2. Exact CLI Invocation

```bash
python3 /skills/weekly-skill/scripts/feasibility_intake.py \
  --input-dir /input \
  --case-json /input/case.json \
  --task-md /input/task.md \
  --out-index /app/work/feasibility_index.json \
  --out-brief /app/work/case_brief.json

python3 /skills/weekly-skill/scripts/feasibility_audit_engine.py \
  --index /app/work/feasibility_index.json \
  --rubric /skills/weekly-skill/resources/feasibility_rubric.json \
  --template /skills/weekly-skill/resources/feasibility_report_template.md \
  --out-audit /app/work/feasibility_audit.json \
  --out-md /app/output/feasibility_report.md \
  --init-checkpoint /app/output/result.json \
  --checkpoint-status completed

python3 /skills/weekly-skill/scripts/feasibility_grounding_verify.py \
  --result-json /app/output/result.json \
  --index /app/work/feasibility_index.json \
  --audit /app/work/feasibility_audit.json \
  --case-json /input/case.json \
  --report-md /app/output/feasibility_report.md \
  --out-json /app/work/verification_report.json \
  --strict
```

## 3. Illustrative Console & Structured Output Excerpt

```text
[INTAKE OK] case_id=ILLUSTRATIVE-BIO-001 | sources=3 | plans=2 (plan_v1, plan_v2) | eq=1 | mat=1 | domains=1 | contradictions=0
[AUDIT OK] case_id=ILLUSTRATIVE-BIO-001 | plans=2 | recommended=plan_v2 | verdict=feasible_with_modifications | hard_blockers=0 | solvable=1 | missing_gaps=1
[VERIFY PASS] case_id=ILLUSTRATIVE-BIO-001 | errors=0 | warnings=0 | locators=18 | axes=7/7
```

**Why `plan_v1` is rejected (`infeasible`) while `plan_v2` is selected (`feasible_with_modifications`)**:
- `plan_v1` claims `60` runs in metadata, but exact factorial arithmetic expands to `(4 * 5 * 3) * 3 * 2 + 12 = 372` runs (`hard_blocker`), costing `8 packs * $400 + 60h * $25 = $4,700 > $3,000` budget cap (`hard_blocker`), exceeding `PCR_THERM_A` allocation (`60h > 40h`), exceeding hardware/domain temperature limits (`105 C > 99 C` and outside `{37, 45, 55, 65}`), and achieving severe underpower at `n=3`.
- `plan_v2` uses `2 * 2 * 12 + 4 = 52` runs (`2 packs * $400 + 16h * $25 = $1,200 <= $3,000`), fits within the `14`-day deadline (`4d reagent lead + 2.25d active/wait = 6.25d`), meets hardware & finite domain bounds (`45 C`), achieves `>80%` statistical power at `n=12, d=1.2`, and only requires initiating kit procurement (`4d` lead time) and documenting sample supply/storage (`[NOT_REPORTED]`).
