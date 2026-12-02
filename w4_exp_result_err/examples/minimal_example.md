# Minimal End-to-End Illustrative Walkthrough

> **IMPORTANT NOTICE**: This document is a **synthetic illustrative example** constructed solely to
> demonstrate the CLI interface, deterministic calculations, dual-track sensitivity reporting,
> differential root-cause ranking, and strict verification workflow of `exp-result-err-diagnosis`.
> **It is NOT a formal competition case and NOT a pre-baked benchmark answer.**

---

## 1. Synthetic Input Directory (`/tmp/demo_input`)

### `/tmp/demo_input/case.json`
```json
{
  "case_id": "SYNTH-DEMO-001",
  "title": "Illustrative Two-Batch Catalytic Efficiency Assay",
  "output_contract": {
    "required_fields": [
      "case_id", "status", "summary", "trends", "anomalies",
      "sensitivity_comparisons", "differential_hypotheses",
      "verification_checklist", "followup_experimental_plan",
      "confirmation_items", "sources", "uncertainty", "change_records"
    ]
  }
}
```

### `/tmp/demo_input/assay_readings.csv` (Excerpt)
```csv
sample_id,group,batch,run_order,concentration_mg_L,efficiency_pct
BLK-01,Blank,B1,1,0.12,0.5
BLK-02,Blank,B1,2,0.15,0.6
BLK-03,Blank,B2,9,18.40,19.2
TRT-01,CatalystA,B1,3,48.2,82.1
TRT-02,CatalystA,B1,4,49.5,83.4
TRT-03,CatalystA,B1,5,50.8,84.9
TRT-04,CatalystA,B1,6,52.1,86.0
TRT-05,CatalystA,B2,10,53.4,87.5
TRT-06,CatalystA,B2,11,548.0,112.4
TRT-07,CatalystA,B2,12,56.2,89.1
```

*(Notice four embedded synthetic anomalies: (1) `TRT-06` has `concentration_mg_L = 548.0` ~10x peer
median `51.45`; (2) `TRT-06` has physically impossible `efficiency_pct = 112.4 > 100%`; (3) `BLK-03`
is elevated to `18.40 mg/L` > 10% of test signal; (4) `CatalystA` readings drift monotonically upward
across `run_order` 3..12 from `48.2 -> 56.2 mg/L`.)*

---

## 2. Exact Four-Stage CLI Invocation

```bash
# Stage 1: Ingest all input files and build locator-grounded index
python3 scripts/exp_data_ingest.py \
  --input-dir /tmp/demo_input \
  --out-dir /tmp/demo_work \
  --summary-stdout

# Stage 2: Deterministic statistical anomaly, QC, sensitivity & differential diagnosis + checkpoint
python3 scripts/anomaly_diagnosis_engine.py \
  --index /tmp/demo_work/exp_data_index.json \
  --out /tmp/demo_work/anomaly_report.json \
  --markdown-out /tmp/demo_work/anomaly_summary.md \
  --init-checkpoint /tmp/demo_out/result.json \
  --case-json /tmp/demo_input/case.json

# Stage 3: Copy/refine Markdown report & upgrade /tmp/demo_out/result.json status to "completed"
cp /tmp/demo_work/anomaly_summary.md /tmp/demo_out/experiment_diagnosis_report.md

# Stage 4: Strict independent grounding, arithmetic & anti-fabrication audit
python3 scripts/diagnosis_grounding_verify.py \
  --index /tmp/demo_work/exp_data_index.json \
  --diagnosis /tmp/demo_work/anomaly_report.json \
  --result-json /tmp/demo_out/result.json \
  --case-json /tmp/demo_input/case.json \
  --report-md /tmp/demo_out/experiment_diagnosis_report.md \
  --out /tmp/demo_work/verification_report.json \
  --strict
```

---

## 3. Illustrative Output Highlights (Synthetic Example)

### Dual-Track Sensitivity Table (Anti-Silent-Deletion Enforced)
| Metric & Group | All Data (Unfiltered) | Excl. Flagged Outliers | Delta | Conclusion Stability | Locator |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `concentration_mg_L` (`CatalystA`) | `n=7`, `122.60 +/- 187.60`, med=`52.10` | `n=6`, `51.70 +/- 2.87`, med=`51.45` | `-70.90 (-57.8%)`, SD red `98.5%` | `QUANTITATIVELY_SENSITIVE` | `assay_readings.csv:rows5-11::concentration_mg_L` |
| `efficiency_pct` (`CatalystA`) | `n=7`, `89.34 +/- 10.44`, med=`86.00` | `n=6`, `85.50 +/- 2.59`, med=`85.45` | `-3.84 (-4.3%)`, SD red `75.2%` | `QUANTITATIVELY_SENSITIVE` | `assay_readings.csv:rows5-11::efficiency_pct` |

### Localized Anomalies (Excerpt)
- **`ANOM-001`** (`assay_readings.csv:row10:col5`, `sample_id=TRT-06`, `batch=B2`, `run_order=11`):
  `concentration_mg_L = 548.0` vs peer median `52.10` (`TUKEY_EXTREME_3IQR`, `MODIFIED_Z_MAD`,
  `GRUBBS_ESD`, `POWER10_SHIFT_10X`, severity=`CRITICAL`).
- **`ANOM-002`** (`assay_readings.csv:row10:col6`, `sample_id=TRT-06`, `batch=B2`, `run_order=11`):
  `efficiency_pct = 112.4` vs peer median `86.00` (`TUKEY_EXTREME_3IQR`, `MODIFIED_Z_MAD`,
  `GRUBBS_ESD`, `BOUND_EXCEEDED_PCT`, severity=`CRITICAL`).
- **Control QC Failure** (`assay_readings.csv:row4:col5`, `sample_id=BLK-03`, `batch=B2`):
  Blank reaches `18.40 mg/L` (`35.8%` of test median `51.45 mg/L` > `10%` warning limit).
- **Run-Order Drift** (`CatalystA` excluding `TRT-06`): Spearman $\rho = 1.000$ across `run_order`
  3..12 (confounded with `batch` B1 -> B2 `[CORRELATION_NOT_CAUSATION]`).

### Ranked Differential Root-Cause Hypotheses (Excerpt)
1. **`data_entry_or_unit_error`** (`PRIMARY_CANDIDATE`, `[HYPOTHESIS_UNCONFIRMED]`):
   - *Evidence FOR*: ~10x magnitude jump (`548.0` vs `52.10`) and impossible `112.4%` efficiency on the same row `assay_readings.csv:row10`.
   - *Evidence AGAINST*: Cannot explain continuous monotonic rise (`48.2 -> 56.2`) across other rows or elevated `BLK-03`.
   - *Discriminating Check*: Audit raw instrument export file for `TRT-06` and verify decimal/formula scaling `[NEEDS_DIAGNOSTIC_RUN]`.
2. **`control_failure`** / **`sample_contamination_or_degradation`** (`PRIMARY_CANDIDATE`, `[HYPOTHESIS_UNCONFIRMED]`):
   - *Evidence FOR*: `BLK-03` in `B2` jumped to `18.40 mg/L` (`35.8%` of test signal).
   - *Evidence AGAINST*: `BLK-01` and `BLK-02` in `B1` stayed clean (`0.12`, `0.15 mg/L`).
   - *Discriminating Check*: Run fresh solvent blank + Batch B2 reagent blank prior to repeating assay `[NEEDS_DIAGNOSTIC_RUN]`.
3. **`instrument_drift_or_calibration`** vs **`batch_or_operator_effect`** (`PRIMARY_CANDIDATE`, `[HYPOTHESIS_UNCONFIRMED]`):
   - *Evidence FOR*: Monotonic upward trend across `run_order` 3..12 AND Batch B2 higher than Batch B1.
   - *Evidence AGAINST*: Batch B1 (`run_order 1..6`) and Batch B2 (`run_order 9..12`) do not overlap in time (`[CORRELATION_NOT_CAUSATION]`).
   - *Discriminating Check*: Run randomized interleaved QC standards bridging B1 and B2 `[NEEDS_DIAGNOSTIC_RUN]`.

### Stage 4 Verifier Result (Illustrative)
```text
[diagnosis_grounding_verify] PASS | errors=0 | warnings=0 | locators_checked=14 -> /tmp/demo_work/verification_report.json
```
