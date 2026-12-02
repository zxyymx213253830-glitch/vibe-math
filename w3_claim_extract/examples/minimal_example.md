# Illustrative Minimal Example (Synthetic Walkthrough — NOT a Formal Evaluation Case)

> **Notice**: Everything below is a purely **synthetic, illustrative example** demonstrating the Skill's exact input/output contract, CLI invocations, attribution separation, conflict tagging, figure-only honesty, and grounding verification. It does not contain any formal benchmark case or pre-baked evaluation answer.

## 1. Illustrative Input Bundle (`/input/`)

- `/input/case.json`:
  ```json
  {
    "case_id": "synthetic-demo-001",
    "output_contract": {
      "required_fields": ["case_id", "status", "field_results", "claims", "data_records", "conflicts", "sources", "uncertainty", "change_records"]
    }
  }
  ```
- `/input/target-fields.json`:
  ```json
  [
    {"field_id": "primary_accuracy", "description": "Proposed model top-1 accuracy on SyntheticBench-10 test set", "expected_unit": "%"},
    {"field_id": "prior_baseline_accuracy", "description": "Prior work (Lee et al., 2023) baseline accuracy", "expected_unit": "%"},
    {"field_id": "inference_energy_mj", "description": "Energy per query in mJ (not reported in paper)", "expected_unit": "mJ"},
    {"field_id": "ablation_curve_depth8", "description": "Accuracy at depth=8 shown only in Fig. 2 curve", "expected_unit": "%"}
  ]
  ```
- `/input/paper.md` (illustrative non-PDF excerpt — therefore `page` MUST be `null`!):
  - **Abstract**: "On SyntheticBench-10 test split (n = 500 samples), our proposed AeroNet achieves 92.5% top-1 accuracy."
  - **Results**: "Table 1 summarizes main results on SyntheticBench-10 test split (n = 500, batch size 32). AeroNet reaches 92.1 ± 0.4% (SD) accuracy, outperforming the ResBase baseline (87.3 ± 0.5% SD, p < 0.001). Previously, Lee et al. (2023) reported 85.0% accuracy on the same benchmark [4]. The depth ablation curve is plotted in Fig. 2 without printed table values. These gains may generalize to low-power edge accelerators, though we only evaluated on desktop GPUs."

## 2. Exact CLI Invocation Sequence

```bash
# Stage 1: Index source files & match target fields
python3 /skills/weekly-skill/scripts/claim_data_index.py \
  --input-dir /input \
  --out-index /app/work/source_index.json \
  --out-brief /app/work/case_brief.json

# Stage 2: Early Harbor checkpoint + draft skeleton
python3 /skills/weekly-skill/scripts/claim_record_builder.py \
  --source-index /app/work/source_index.json \
  --case-brief /app/work/case_brief.json \
  --init-checkpoint /app/output/result.json \
  --auto-seed /app/work/extraction_draft.json

# Stage 4: Build final JSON, CSV, Markdown report, and Harbor result.json
python3 /skills/weekly-skill/scripts/claim_record_builder.py \
  --source-index /app/work/source_index.json \
  --case-brief /app/work/case_brief.json \
  --draft /app/work/extraction_draft.json \
  --out-json /app/output/claims_and_data.json \
  --out-csv /app/output/extracted_data.csv \
  --out-md /app/output/extraction_report.md \
  --out-result /app/output/result.json

# Stage 5: Independent strict verification
python3 /skills/weekly-skill/scripts/extraction_grounding_verify.py \
  --source-index /app/work/source_index.json \
  --case-json /input/case.json \
  --claims-json /app/output/claims_and_data.json \
  --csv /app/output/extracted_data.csv \
  --result-json /app/output/result.json \
  --out-audit /app/work/verification_audit.json
```

## 3. Illustrative Output Highlights (Synthetic Demo Output)

- **Target Field `primary_accuracy`**: `status: "source_conflict"`, `raw_value: "92.1 ± 0.4%"`, `scalar: 92.1`, `units: "%"`, `experimental_condition: "SyntheticBench-10 test split, batch size 32"`, `comparator: "ResBase (87.3 ± 0.5%)"`, `source_locator: {"source_file": "paper.md", "page": null, "table_id": "D1_T1", "row_index": 1, "col_index": 1}`, `conflict_details: "Abstract reports 92.5% (D1_P1) vs. Table 1 reports 92.1 ± 0.4% (D1_T1:r1:c1) [CONFLICT_IN_SOURCE]"`.
- **Target Field `prior_baseline_accuracy`**: `status: "reported"`, `scalar: 85.0`, `units: "%"`, `attribution: "cited_prior_work"` (`[CITED_PRIOR_WORK]`, never promoted to `author_own`).
- **Target Field `inference_energy_mj`**: `status: "not_reported"`, `scalar: null` (NEVER `0`!), `raw_value: "[NOT_REPORTED]"`.
- **Target Field `ablation_curve_depth8`**: `status: "extraction_failed"`, `scalar: null`, `raw_value: "[FIGURE_ONLY_UNREADABLE]"`, citing `D1_F1` + referencing paragraph.
- **Claims Separation**:
  - `CLM_001` (`author_finding`, `definitive`): AeroNet achieves higher accuracy than ResBase on SyntheticBench-10 test split (n = 500, p < 0.001).
  - `CLM_002` (`speculative_hypothesis`, `speculative`): Gains *may* generalize to low-power edge accelerators (hedging preserved).
  - `CLM_003` (`limitation`, `qualified`): Evaluation was restricted to desktop GPUs.
  - `CLM_004` (`cited_prior_work`, `qualified`): Lee et al. (2023) reported 85.0% accuracy on SyntheticBench-10.
- **Verifier Output**: `[extraction_grounding_verify] PASS | errors=0 warnings=0 (fields=4/4, claims=4, records=3)`
