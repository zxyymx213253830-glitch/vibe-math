# Experimental Result Interpretation & Anomaly Diagnosis Report

> **Case ID**: `<verbatim case_id from /input/case.json>`
> **Run Status**: `<completed | partial>`
> **Primary Evidence Basis**: `<list ingested files with exact relative paths and SHA-256/row counts>`
> **Preserved Source Ambiguities**: `<list any [AMBIGUOUS_UNIT_OR_METHOD] or [NOT_REPORTED] items verbatim; never silently invent>`

---

## 1. Result Trends & Quantitative Summary

- **Research Question & Variables**: State dependent/independent variables, grouping factors, and comparison basis grounded in `/input/task.md` and actual files.
- **Trajectory, Inflection Points & Plateaus**:
  - Metric / Series: `<metric_name> (<source unit or [NOT_REPORTED]>)`
  - Trend Direction & Magnitude: `<INCREASING | DECREASING | NON_MONOTONIC | FLAT_OR_NOISY>`, slope / delta vs control (`<exact value>`, locator `<file:row:col>`).
  - Inflection / Turning Points & Plateau Regimes: `<x/index interval and fitting/comparison method>`.
  - Unexplained Residuals & Scope Limits: `<explicitly state what cannot be inferred from available data>`.

---

## 2. Control & QC Audit + Dual-Track Sensitivity Table

> **Anti-Silent-Deletion Rule**: Every metric with flagged anomalies MUST report **both** `All Data (Unfiltered)` and `Excl. Flagged Outliers (Sensitivity)` statistics. Never omit raw/full-data values.

### 2.1 Control & Systemic QC Status
| Check Type | Target / Group | Observed Metric | Threshold / Basis | Status | Locator |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Blank / Negative Control | `<group>` | `<mean +/- sd>` | `<rule or [NOT_REPORTED]>` | `<PASS / FAIL / NOT_REPORTED>` | `<file:row:col>` |
| Positive / Reference Control | `<group>` | `<mean +/- sd, CV%>` | `<rule or [NOT_REPORTED]>` | `<PASS / FAIL / NOT_REPORTED>` | `<file:row:col>` |
| Temporal / Run-Order Drift | `<metric vs order>` | `<Spearman rho, Pearson r, p>` | `|rho| >= 0.65, p <= 0.05` | `<DRIFT_DETECTED / NO_DRIFT / N/A>` | `<file:col>` |
| Batch / Operator / Split Shift | `<factor>` | `<ANOVA F, eta^2, p>` | `eta^2 >= 0.25, p <= 0.05` | `<SHIFT_DETECTED / NO_SHIFT / N/A>` | `<file:col>` |

### 2.2 Dual-Track Summary Statistics (All Data vs Excluding Flagged Outliers)
| Metric & Group | All Data (`n`, Mean +/- SD, Median [IQR], CV%) | Excl. Flagged (`n`, Mean +/- SD, Median [IQR], CV%) | Delta (Mean / SD) | Conclusion Stability | Source Locator |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `<metric / group>` | `n=..., ... +/- ..., ... [...], ...%` | `n=..., ... +/- ..., ... [...], ...%` | `<delta, %>` | `<ROBUST / QUANTITATIVELY_SENSITIVE / QUALITATIVELY_FLIPPED>` | `<file:rows>` |

---

## 3. Localized Anomaly Inventory

| Anomaly ID | Dimension (Sample / Batch / Channel / Well / Split / Trace) | Metric & Observed Value | Peer Baseline (Median / Mean +/- SD) | Triggered Rule(s) & Threshold | Severity | Exact Locator |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `ANOM-001` | `<id / batch / channel>` | `<metric = val>` | `<median / mean +/- sd>` | `<Tukey 3*IQR / ModZ>3.5 / 10x shift / Bound>` | `<CRITICAL/HIGH/MOD>` | `<file:row:col>` |

---

## 4. Differential Root-Cause Diagnosis (Ranked by Evidence Strength & Testability)

| Rank | Hypothesis Category | Epistemic Status | Evidence FOR (with Locators) | Evidence AGAINST / Falsifiers | Correlation vs Causation Risk | Minimal Discriminating Check |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | `<category>` | `[HYPOTHESIS_UNCONFIRMED]` or `LOG_CORROBORATED` | `<exact stats & locators>` | `<contradicting/missing evidence>` | `<confounders [CORRELATION_NOT_CAUSATION]>` | `<exact minimal check [NEEDS_DIAGNOSTIC_RUN]>` |
| 2 | `<category>` | `[HYPOTHESIS_UNCONFIRMED]` | `<...>` | `<...>` | `<...>` | `<...>` |

---

## 5. Executable Verification Checklist (Second-Person Reproducible)

1. **[Raw Value & Formula Check]** Open `<file>` at `<exact sheet/row/col or line>`, verify raw reading `<val>` against upstream instrument export / script `<script:L#>`, and confirm unit basis (`<unit or [AMBIGUOUS_UNIT_OR_METHOD]>`).
2. **[Statistical Recalculation]** Recompute group `<group>` mean/SD/median/IQR/MAD with and without `<ANOM-001>` using the exact rows `<start..end>`; confirm `conclusion_stability = <status>`.
3. **[Control & Batch/Log Cross-Check]** Cross-check `<batch/operator/timestamp>` against `<log_file:L#>` (or confirm log is `[NOT_REPORTED]`).

---

## 6. Follow-Up Experimental Design & Confirmation Items

### 6.1 Six-Element Next-Round Experimental Plan
- **Hypotheses & Variables**: `<testable discriminating hypothesis; IV, DV, blocking covariates>`
- **Controls**: `<blank, negative, positive, interleaved QC standards, baseline>`
- **Equipment & Materials**: `<instrument IDs, calibration status, reagent lots, matched specimen batches>`
- **Time & Cost Constraints**: `<minimal sample count / runtime budget to disambiguate top 2 hypotheses first>`
- **Parameter Ranges & Sampling**: `<target parameter window, denser points near inflection/threshold, randomized run order, n >= 5 replicates/group>`
- **Risks & Exception Handling**: `<stop/abort criteria if blank > threshold, saturation occurs, or positive control CV > 15%>`

### 6.2 Mandatory Confirmation Items (Not Executed Facts)
- **Safety / Ethics**: `<biosafety, chemical/mechanical hazard, or [NOT_REPORTED] if outside dataset scope>`
- **Equipment Availability & Calibration**: `<requires operator sign-off before execution>`
- **Expert Review Required**: `<unresolved unit/method/threshold ambiguities and [HYPOTHESIS_UNCONFIRMED] root causes>`
