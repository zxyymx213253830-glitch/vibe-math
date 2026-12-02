# Experimental Result Interpretation & Anomaly Analysis Skill (`exp-result-err-diagnosis`)

A self-contained, deterministic, zero-external-dependency Agent Skill for **scientific experimental
result interpretation, anomaly localization, control QC auditing, dual-track sensitivity analysis,
differential root-cause diagnosis, executable verification checklists, and follow-up experimental
design**.

## Why This Skill Adds Measurable Value Over Baseline Agents

Baseline LLM agents analyzing experimental spreadsheets, raw curves, computational evaluation logs,
and assay workbooks routinely fail in five predictable ways:
1. **Reading prose as statistics**: recalculating means/SDs mentally (introducing arithmetic drift) or
   silently dropping extreme readings without disclosing unfiltered statistics.
2. **Unlocalized claims**: writing "some values look anomalous" without exact `file:row:col`,
   `workbook.xlsx#Sheet!R#C#`, `trace:L#-L#`, or decision-threshold traceability.
3. **Single-guess root causes**: jumping to one unverified mechanism instead of ranking competing
   explanations with supporting/falsifying evidence and confounding checks.
4. **Vague verification advice**: writing "check data quality" instead of reproducible second-person
   audit steps referencing exact files, formulas, script lines, and controls.
5. **Silent normalization or fabrication**: inventing missing units/thresholds or claiming post-hoc
   reruns that never happened.

This skill eliminates all five failure modes through a deterministic **3-script Python pipeline**
paired with reusable JSON taxonomy and Markdown report assets.

---

## Package Layout

```text
submission/
├── SKILL.md                                 # Agent runtime instructions, contract & 4-stage workflow
├── README.md                                # Methodology, setup, dependencies, boundaries & reuse guide
├── GITHUB_URL.txt                           # Public repository link
├── scripts/
│   ├── exp_data_ingest.py                   # Script 1: multi-format ingestor + trace summarizer + ambiguity detector
│   ├── anomaly_diagnosis_engine.py          # Script 2: pure-Python stats, QC, sensitivity, root-cause & checkpoint
│   └── diagnosis_grounding_verify.py        # Script 3: independent strict grounding, arithmetic & anti-fabrication audit
├── resources/
│   ├── anomaly_taxonomy_rubric.json         # Reusable thresholds, 6-family differential taxonomy & honesty tags
│   └── anomaly_report_template.md           # Reusable 5-section + 6-element interpretation report template
└── examples/
    └── minimal_example.md                   # Illustrative synthetic end-to-end walkthrough (not a formal case)
```

---

## Dependencies & Runtime Matrix

| Component | Baseline Requirement | Optional Accelerators / Fallbacks | Behavior When Optional Missing |
| :--- | :--- | :--- | :--- |
| Script 1 (`exp_data_ingest.py`) | Python 3.8+ stdlib (`csv`, `json`, `zipfile`, `xml.etree.ElementTree`) | `pymupdf` (`fitz`) -> `pdfplumber` -> `pypdf` -> `pdftotext` | All CSV/TSV/DAT/XLSX/JSON/JSONL/traces/scripts/logs work with zero external packages; PDF gracefully marks `[UNREADABLE_OR_NO_PDF_BACKEND]` without crashing. |
| Script 2 (`anomaly_diagnosis_engine.py`) | Python 3.8+ stdlib (`math`, `json`, `statistics`) | None required (exact regularized incomplete beta in pure Python) | Full exact Student-t, Grubbs ESD, Spearman/Pearson p-values, and one-way ANOVA `F` run with zero external dependencies. |
| Script 3 (`diagnosis_grounding_verify.py`) | Python 3.8+ stdlib (`json`, `re`, `math`) | None required | Complete contract, arithmetic, locator, anti-silent-deletion, anti-premature-certainty, and anti-fabrication audits with zero external packages. |

No installation beyond Python 3.8+ is required. Every script runs directly via `python3 -B <script>`.

---

## Quickstart (Standalone or Harbor Runtime)

```bash
# Stage 1: Ingest /input (case.json, task.md, CSV/TSV, XLSX, raw traces, scripts, logs, PDFs)
python3 scripts/exp_data_ingest.py \
  --input-dir /input \
  --out-dir /app/work \
  --summary-stdout

# Stage 2: Run deterministic statistical anomaly diagnosis + early result.json checkpoint
python3 scripts/anomaly_diagnosis_engine.py \
  --index /app/work/exp_data_index.json \
  --out /app/work/anomaly_report.json \
  --markdown-out /app/work/anomaly_summary.md \
  --init-checkpoint /app/output/result.json \
  --case-json /input/case.json

# Stage 3: Synthesize final /app/output/experiment_diagnosis_report.md & /app/output/result.json
#          using resources/anomaly_report_template.md and /app/work/anomaly_report.json

# Stage 4: Strict independent grounding, arithmetic & epistemic audit
python3 scripts/diagnosis_grounding_verify.py \
  --index /app/work/exp_data_index.json \
  --diagnosis /app/work/anomaly_report.json \
  --result-json /app/output/result.json \
  --case-json /input/case.json \
  --report-md /app/output/experiment_diagnosis_report.md \
  --out /app/work/verification_report.json \
  --strict
```

---

## Key Statistical & Diagnostic Methodology

1. **Exact Pure-Python Statistics**:
   - Quartiles use R-7 linear interpolation (matching `numpy.percentile` / Excel `PERCENTILE.INC`).
   - Sample standard deviation (`ddof=1`), 95% Student-t CI half-width, unscaled MAD, and `CV%`.
   - Regularized incomplete beta $I_x(a, b)$ (Lentz continued fraction) provides exact two-sided
     Student-t critical values and exact $p$-values for Grubbs ESD, Spearman $\rho$, Pearson $r$, and
     one-way ANOVA $F$ without requiring `scipy`.
2. **Multi-Rule Outlier & Integrity Detection**:
   - **Tukey IQR fences**: mild (`1.5 * IQR`) and extreme (`3.0 * IQR`), guarded by `n >= 4`.
   - **Modified Z-score via MAD**: $|0.6745 (x_i - \text{median}) / \text{MAD}| > 3.5$, plus an
     explicit `ZERO_DISPERSION_DEVIATION` rule when $\text{MAD} = 0$ and $\ge 75\%$ of peers match.
   - **Grubbs Extreme Studentized Deviate**: $G = |x_i - \bar{x}| / s > G_{\text{crit}}(n, \alpha=0.05)$.
   - **Physical & Data-Entry Rules**: power-of-10 magnitude jumps (`0.001x`..`1000x` when statistically
     discordant), sign flips, physically impossible bounds (negative non-negative metrics, efficiency/
     purity/accuracy `> 100%`), repeated sensor saturation rails, truncated trace curves (`< 50%`
     median point count), Excel formula errors (`#DIV/0!`, `#REF!`), and duplicate records.
3. **Mandatory Dual-Track Sensitivity**:
   - Every group with flagged observations is computed both **with** (`all_data`) and **without**
     (`excluding_flagged_outliers`) flagged points, reporting exact mean/SD deltas and classifying
     `conclusion_stability` as `ROBUST`, `QUANTITATIVELY_SENSITIVE`, or `QUALITATIVELY_FLIPPED`.
4. **Systemic QC & Confounding Checks**:
   - Blank/negative control elevation (`> 10%` reference signal), positive control instability
     (`CV > 15%` or `< 70%` median), run-order/temporal drift (Spearman $\rho$ & Pearson $r$ on both
     full and outlier-cleaned series + within-group drift), and one-way ANOVA across batch, operator,
     channel, or split — explicitly flagging `confounded_with_run_order` as `[CORRELATION_NOT_CAUSATION]`.
5. **Differential Root-Cause Ranking**:
   - Evaluates all six canonical families (`data_entry_or_unit_error`, `instrument_drift_or_calibration`,
     `control_failure`, `batch_or_operator_effect`, `sample_contamination_or_degradation`,
     `genuine_scientific_phenomenon_or_regime_shift`) with explicit Evidence FOR, Evidence AGAINST,
     confounding risk, epistemic status (`[HYPOTHESIS_UNCONFIRMED]` unless log-corroborated), and
     minimal discriminating checks (`[NEEDS_DIAGNOSTIC_RUN]`).

---

## Limitations & Failure Modes

- **Scanned PDFs / Embedded Plot Images**: Without an OCR step, image-only PDF pages yield `< 20`
  characters and are flagged `[UNREADABLE_OR_SCANNED_PDF]` rather than guessed.
- **Complex Multi-Table Excel Layouts**: Sheets with multiple horizontally tiled sub-tables on the
  same worksheet may require reviewing the raw sheet preamble/locators during Stage 3 synthesis.
- **Small Sample Sizes (`n < 4`)**: Statistical outlier rules lose power on `n = 2` or `n = 3`; the
  engine tags `[INSUFFICIENT_REPLICATES]` instead of issuing false clean bills of health.
- **Causal Proof**: Observational data alone cannot prove root cause; only raw-export checks,
  instrument logs, or targeted diagnostic experiments can convert `[HYPOTHESIS_UNCONFIRMED]` into a
  confirmed explanation.

## Reusing Bundled Ecosystem Assets

- `resources/anomaly_taxonomy_rubric.json`: Import directly into lab QC scripts, benchmark rubrics,
  or custom agents to standardize anomaly thresholds, differential hypothesis categories, and honesty
  tags across wet-lab, mechanical-testing, analytical-chemistry, and computational ML workflows.
- `resources/anomaly_report_template.md`: Drop directly into lab notebooks, PR/experiment reviews, or
  automated reporting pipelines to enforce dual-track sensitivity and reproducible verification steps.
