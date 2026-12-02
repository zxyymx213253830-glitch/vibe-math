# Minimal Illustrative Usage Example

> **[ILLUSTRATIVE EXAMPLE ONLY]** The inputs, equations, commands, and outputs below are synthetic toy illustrations created solely to demonstrate the Skill's CLI interfaces, JSON schemas, and both normal and partial-evidence workflows. They are **not** formal evaluation cases or benchmark answers.

---

## Scenario A: Publisher XML + MathML Formula Extraction, Verification & Grounding

### 1. Illustrative Input Files (`/input/`)

`/input/case.json`:
```json
{
  "case_id": "DEMO-XML-001",
  "output_contract": {
    "required_fields": ["case_id", "status", "equations", "symbol_table", "derivations", "dimensional_checks", "numerical_checks", "sources", "uncertainty", "change_records"]
  }
}
```

`/input/artifacts/publisher-source.xml` (excerpt):
```xml
<article>
  <body>
    <sec id="sec_theory">
      <title>Damped Harmonic Energy Decay</title>
      <p id="p_1">
        Consider an oscillator where m denotes the oscillator mass (kg), v is the instantaneous
        velocity (m/s), and k is the spring stiffness (kg/s^2), assuming m > 0 and k > 0.
        <disp-formula id="eq_energy">
          <label>(1)</label>
          <mml:math xmlns:mml="http://www.w3.org/1998/Math/MathML">
            <mml:mi>E</mml:mi><mml:mo>=</mml:mo>
            <mml:mfrac><mml:mn>1</mml:mn><mml:mn>2</mml:mn></mml:mfrac>
            <mml:mi>m</mml:mi><mml:msup><mml:mi>v</mml:mi><mml:mn>2</mml:mn></mml:msup>
            <mml:mo>+</mml:mo>
            <mml:mfrac><mml:mn>1</mml:mn><mml:mn>2</mml:mn></mml:mfrac>
            <mml:mi>k</mml:mi><mml:msup><mml:mi>x</mml:mi><mml:mn>2</mml:mn></mml:msup>
          </mml:math>
        </disp-formula>
        For m = 2.0 kg, v = 3.0 m/s, k = 8.0 kg/s^2, and x = 0.5 m, the total energy is E = 10.0 J.
      </p>
    </sec>
  </body>
</article>
```

### 2. Commands Executed

```bash
# Stage 1: Extract & index formulas + context
python3 /skills/weekly-skill/scripts/formula_extract_index.py \
  --input-dir /input \
  --work-dir /app/work \
  --render-crops

# Stage 2: Bootstrap verification spec
python3 /skills/weekly-skill/scripts/math_verify_engine.py \
  --formula-index /app/work/formula_index.json \
  --bootstrap-spec /app/work/verify_spec.json

# Stage 3: Run symbolic, dimensional, numerical & symbol verification
python3 /skills/weekly-skill/scripts/math_verify_engine.py \
  --spec /app/work/verify_spec.json \
  --formula-index /app/work/formula_index.json \
  --out /app/work/math_verify.json

# Stage 4: Strict grounding audit on final output
python3 /skills/weekly-skill/scripts/math_grounding_verify.py \
  --case /input/case.json \
  --formula-index /app/work/formula_index.json \
  --verify-report /app/work/math_verify.json \
  --result /app/output/result.json \
  --report /app/output/formula_report.md \
  --out /app/work/grounding_audit.json \
  --strict
```

### 3. Illustrative Verification Spec (`/app/work/verify_spec.json`, enriched)

```json
{
  "case_id": "DEMO-XML-001",
  "equations": [
    {"eq_id": "EQ-001", "latex": "E = \\frac{1}{2} m v^{2} + \\frac{1}{2} k x^{2}", "assumptions": ["m > 0", "k > 0"]}
  ],
  "symbol_table": [
    {"symbol": "E", "definition": "total mechanical energy", "units": "J", "provenance_tier": "context_inferred", "locator": {"source_id": "SRC-01", "section_id": "sec_theory", "paragraph_id": "p_1"}},
    {"symbol": "m", "definition": "oscillator mass", "units": "kg", "provenance_tier": "explicit_in_source", "locator": {"source_id": "SRC-01", "section_id": "sec_theory", "paragraph_id": "p_1"}},
    {"symbol": "v", "definition": "instantaneous velocity", "units": "m/s", "provenance_tier": "explicit_in_source", "locator": {"source_id": "SRC-01", "section_id": "sec_theory", "paragraph_id": "p_1"}},
    {"symbol": "k", "definition": "spring stiffness", "units": "kg/s^2", "provenance_tier": "explicit_in_source", "locator": {"source_id": "SRC-01", "section_id": "sec_theory", "paragraph_id": "p_1"}},
    {"symbol": "x", "definition": "displacement from equilibrium", "units": "m", "provenance_tier": "context_inferred", "locator": {"source_id": "SRC-01", "section_id": "sec_theory", "paragraph_id": "p_1"}}
  ],
  "derivations": [
    {
      "derivation_id": "DERIV-01",
      "assumptions": ["m > 0", "k > 0"],
      "steps": [
        {"step_id": "S0", "expression": "E = \\frac{1}{2} m v^2 + \\frac{1}{2} k x^2", "operation": "initial", "depends_on": ["EQ-001"]},
        {"step_id": "S1", "expression": "v = \\sqrt{\\frac{2 E - k x^2}{m}}", "operation": "rearrange", "depends_on": ["EQ-001"], "assumptions": ["2*E - k*x^2 >= 0", "m > 0"]}
      ]
    }
  ],
  "dimensional_checks": [
    {"id": "DIM-01", "eq_id": "EQ-001", "expression": "E = \\frac{1}{2} m v^2 + \\frac{1}{2} k x^2"}
  ],
  "numerical_checks": [
    {"id": "NUM-01", "eq_id": "EQ-001", "expression": "E = \\frac{1}{2} m v^2 + \\frac{1}{2} k x^2", "inputs": {"m": 2.0, "v": 3.0, "k": 8.0, "x": 0.5}, "expected_value": 10.0, "units": "J"}
  ],
  "limiting_checks": [
    {"id": "LIM-01", "eq_id": "EQ-001", "expression": "\\frac{1}{2} m v^2 + \\frac{1}{2} k x^2", "variable": "v", "point": "0", "expected_limit": "\\frac{1}{2} k x^2"}
  ]
}
```

### 4. Illustrative Output (`/app/output/result.json`, excerpt)

```json
{
  "case_id": "DEMO-XML-001",
  "status": "success",
  "equations": [
    {
      "eq_id": "EQ-001",
      "equation_number": "(1)",
      "xml_id": "eq_energy",
      "latex": "E = \\frac{1}{2} m v^2 + \\frac{1}{2} k x^2",
      "readability": "clean",
      "locator": {"source_id": "SRC-01", "path": "artifacts/publisher-source.xml", "section_id": "sec_theory", "paragraph_id": "p_1", "xml_id": "eq_energy"}
    }
  ],
  "symbol_table": [
    {
      "symbol": "m",
      "definition": "oscillator mass",
      "units": "kg",
      "provenance_tier": "explicit_in_source",
      "locator": {"source_id": "SRC-01", "section_id": "sec_theory", "paragraph_id": "p_1"},
      "quote": "where m denotes the oscillator mass (kg)"
    }
  ],
  "derivations": [{"derivation_id": "DERIV-01", "status": "PASS"}],
  "dimensional_checks": [{"id": "DIM-01", "status": "PASS", "lhs_dimension": "M L^2 T^-2", "rhs_dimension": "M L^2 T^-2"}],
  "numerical_checks": [{"id": "NUM-01", "status": "PASS", "computed_value": 10.0, "expected_value": 10.0}],
  "sources": ["artifacts/publisher-source.xml"],
  "uncertainty": ["Displacement x is not explicitly defined in prose; marked context_inferred."],
  "change_records": ["Extracted via formula_extract_index.py, verified via math_verify_engine.py, audited via math_grounding_verify.py --strict (PASS)."]
}
```

---

## Scenario B: Missing-Object Snapshot (Honest `insufficient_evidence` / `partial` Branch)

When `/input/` contains only a clinical/benchmark summary prose document reporting aggregate metrics (e.g., `AUROC = 0.89`, `n = 420`) with **zero** explicit mathematical formulas and **zero** per-item predictions/raw data:

1. Script 1 reports `evidence_sufficiency.status_guidance = "partial_or_insufficient_evidence_required"` and `missing_objects = ["explicit_formulas", "recomputable_raw_data_or_per_item_predictions"]`.
2. The Agent verifies and cites the explicitly reported summary metrics (`AUROC = 0.89`, `n = 420`) with exact locators, sets `status: "partial"` (or `"insufficient_evidence"`), leaves `equations: []`, and documents in `uncertainty` that formula derivation and metric recomputation cannot be performed (`[MISSING_IN_SOURCE]`, `[INSUFFICIENT_EVIDENCE]`) without fabricating equations or zero-filling unknown inputs.
3. Script 3 (`math_grounding_verify.py --strict`) verifies that `status` does not overclaim `"success"` and that zero ungrounded formulas were fabricated, returning `[PASS]`.
