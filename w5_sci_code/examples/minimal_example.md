# Minimal End-to-End Example (Illustrative Only)

> **NOTICE [ILLUSTRATIVE SYNTHETIC EXAMPLE — NOT A FORMAL CASE]**: All inputs, commands, file paths, and outputs below are fabricated synthetic illustrations showing the exact interface and workflow of this Skill. They do NOT represent formal competition test cases or formal evaluation outputs.

## 1. Synthetic Input Directory (`/input`)

Assume `/input` contains:
- `case.json`:
  ```json
  {
    "case_id": "synth_demo_001",
    "output_contract": {
      "required_fields": ["case_id", "status", "summary_metrics", "cleaning_rules", "artifacts", "sources", "uncertainty", "change_records"],
      "expected_artifacts": ["cleaned_data.csv", "analysis_metrics.json", "regression_plot.png"]
    }
  }
  ```
- `task.md`: Requests cleaning `measurements.csv` (handle missing values without zero-filling, audit exact duplicates), querying baseline metadata from `lab_meta.sqlite` read-only, fitting OLS `y ~ x`, verifying normal-equation orthogonality, and saving a rendered PNG scatter plot.
- `measurements.csv`: 12 rows (`x`, `y`), including 1 missing sentinel (`NA`) and 1 exact duplicate row.
- `lab_meta.sqlite`: Read-only SQLite database with table `batches(batch_id, unit_x, unit_y)`.

## 2. Stage 1 — Environment & Data Intake

```bash
python3 -B /skills/weekly-skill/scripts/sci_env_data_intake.py \
  --input-dir /input \
  --out-dir /app/work
```

Illustrative stdout:
```text
[INTAKE OK] case_id=synth_demo_001 files=4 alerts=2 index=/app/work/env_data_index.json brief=/app/work/case_brief.json
```

`/app/work/case_brief.json` immediately surfaces:
- `EXACT_DUPLICATE_ROWS: 1 duplicate rows detected`
- `TOTAL_MISSING_CELLS: 1 (do NOT silently fill with 0)`
- SQLite table `batches` schema, row count, and available Python packages (`numpy`, `scipy`, `matplotlib`, `sqlite3`).

## 3. Stage 2 — Early Checkpoint

```bash
python3 -B /skills/weekly-skill/scripts/repro_exec_runner.py \
  --init-checkpoint /app/output/result.json \
  --case-brief /app/work/case_brief.json
```

Illustrative stdout:
```text
[CHECKPOINT OK] wrote /app/output/result.json case_id=synth_demo_001 fields=8
```

## 4. Stage 3 & 4 — Author Script & Execute with Dual-Run Determinism Check

Copy `/skills/weekly-skill/resources/analysis_script_template.py` to `/app/work/analyze.py`, adapt column names and read-only SQLite unit lookup, then run:

```bash
python3 -B /skills/weekly-skill/scripts/repro_exec_runner.py \
  --script /app/work/analyze.py \
  --script-args "--input-dir /input --output-dir /app/output --csv-name measurements.csv --x-col x --y-col y --deduplicate-exact --seed 42" \
  --input-index /app/work/env_data_index.json \
  --watch-dir /app/output \
  --manifest /app/work/exec_manifest.json \
  --seed 42 \
  --timeout 180 \
  --check-determinism
```

Illustrative stdout:
```text
[EXEC PASS] script=analyze.py static_ok=True exit_code=0 det=True artifacts=3 manifest=/app/work/exec_manifest.json
```

`/app/work/exec_manifest.json` records:
- `static_audit.passed = true` (zero syntax errors, zero `plt.show()`, verified `/input` reads, seeded RNG)
- `input_immutability_check.passed = true` (every `/input` SHA-256 unchanged)
- `determinism.passed = true` (`cleaned_data.csv`, `analysis_metrics.json`, and `regression_plot.png` bit-identical across Run 1 and Run 2)
- Verified PNG header dimensions (e.g., `960x630`, valid IHDR).

## 5. Stage 5 — Final `result.json`, Report & Independent Strict Verification

Write `/app/output/report.md` and final `/app/output/result.json` using the exact values from `/app/output/analysis_metrics.json`:

```json
{
  "case_id": "synth_demo_001",
  "status": "completed",
  "summary_metrics": {
    "n": 10,
    "slope": 2.0,
    "intercept": 1.0,
    "r2": 1.0,
    "normal_eq_rel_err": 0.0
  },
  "cleaning_rules": {
    "raw_row_count": 12,
    "exact_duplicate_rows_detected": 1,
    "deduplicate_exact_applied": true,
    "dropped_missing_or_nonfinite_rows": 1,
    "retained_row_count": 10,
    "missing_policy": "listwise_drop_never_zero_fill"
  },
  "artifacts": [
    "cleaned_data.csv",
    "analysis_metrics.json",
    "regression_plot.png"
  ],
  "sources": [
    {"path": "measurements.csv", "sha256": "<recorded_from_env_data_index>"},
    {"path": "lab_meta.sqlite", "sha256": "<recorded_from_env_data_index>"}
  ],
  "uncertainty": [
    "Illustrative synthetic dataset; exact duplicate row dropped per deduplication rule."
  ],
  "change_records": [
    {"timestamp_utc": "2026-01-01T00:00:00Z", "action": "finalize_verified_result", "summary": "All metrics grounded to executed outputs."}
  ]
}
```

Run the independent strict verifier:

```bash
python3 -B /skills/weekly-skill/scripts/sci_code_grounding_verify.py \
  --case-json /input/case.json \
  --input-index /app/work/env_data_index.json \
  --exec-manifest /app/work/exec_manifest.json \
  --result-json /app/output/result.json \
  --output-dir /app/output \
  --report /app/output/report.md \
  --out-report /app/work/verify_report.json \
  --require-determinism \
  --strict
```

Illustrative stdout:
```text
[VERIFY PASS] errors=0 warnings=0 grounded_json=10 grounded_report=4 previews=1 report=/app/work/verify_report.json
```
