# Reusable Methodology & Statistical Review Report Templates

These templates produce structured, author-actionable, source-grounded review checklists rather than generic prose impressions. Adapt the discipline module to the actual study design detected in the manuscript.

---

## 1. Standard Author-Response Statistical Audit Checklist (`stat_review_report.md`)

```markdown
# Research Methodology & Statistical Review Report

- **Case ID**: `<verbatim case_id>`
- **Detected Study Design**: `<from actual source text; e.g., Randomized Controlled Trial / Observational Cohort / ML Benchmark>`
- **Overall Review Status**: `<pass | pass_with_minor_notes | revision_needed | major_concerns | partial_unreadable>`
- **Sources Inspected**: `<source_id, filename, pages/lines, extraction status>`
- **Audit Scope Boundary**: Methodology & statistical audit grounded strictly in provided `/input` files; excludes external literature search, translation, language polishing, and editorial accept/reject decisions.

## Executive Summary (Calibrated Verdict)
- Verified Errors (`verified_error`): `<count>` (Critical: `<n>`, Major: `<n>`, Minor: `<n>`)
- Insufficient Evidence / Unreported (`insufficient_evidence`, `[NOT_REPORTED]`): `<count>`
- Reporting Standard Issues (`reporting_standard`): `<count>`
- Needs Verification (`needs_verification`, `[NEEDS_VERIFICATION]` / `[UNREADABLE]`): `<count>`
- Advisory Suggestions (`advisory_suggestion`): `<count>`
- Confirmed Sound Practices (`sound_practice`): `<count>`

## Facet Coverage Matrix (5 Core + 6 Broad Facets)

| Core Facet | Broad Facets Mapped | Status | Key Findings / Basis |
|---|---|---|---|
| 1. Study Design | Method Design, Inference Chain, Academic Norms | `<pass/issue/needs_verification/not_applicable>` | `<finding IDs or summary>` |
| 2. Variable Definition | Method Design, Fact Verification | `<status>` | `<finding IDs or summary>` |
| 3. Statistical Methods | Statistical Reporting, Method Design, Inference Chain | `<status>` | `<finding IDs or summary>` |
| 4. Sample Size & Power | Statistical Reporting, Fact Verification, Method Design | `<status>` | `<finding IDs or summary>` |
| 5. Result Reporting | Statistical Reporting, Fact Verification, Citation Support, Academic Norms | `<status>` | `<finding IDs or summary>` |

## Deterministic Numerical & Statistical Audit Summary
- **Statcheck Test-Statistic Recomputations**: `<consistent>/<total>` consistent; `<discrepancies>` discrepancies; `<one_tail_or_uncertain>` flagged `[NEEDS_VERIFICATION]`
- **Confidence Interval Checks**: `<consistent>/<total>` consistent; `<discrepancies>` discrepancies
- **Count / Percentage / Subgroup N / DF Checks**: `<consistent>/<total>` consistent; `<discrepancies>` discrepancies
- **Table-vs-Text Cross-Checks**: `<matches>` checked; `<conflicts>` conflicts

## Itemized Findings (Actionable Author Checklist)

| ID | Core Facet | Broad Facet | Category | Severity | Exact Locator | Finding & Evidence | Actionable Revision / Verification Step |
|---|---|---|---|---|---|---|---|
| F-001 | Result Reporting | Statistical Reporting | `verified_error` | `critical` | `paper.pdf` p.4, Sec 3.2, P12 | Quote: `"..."`. Computed two-tailed `p = 0.2401` vs reported `p = 0.003` (decision error at alpha=0.05). | Verify underlying test statistic, df, and p-value calculation; correct table/text or provide exact statistical software output. |
| F-002 | Sample Size & Power | Method Design | `insufficient_evidence` | `minor` | `paper.pdf` p.2, Sec 2.1, P4 | `[NOT_REPORTED]` No a priori sample-size or power calculation reported. Note: omission prevents verification and does not by itself prove underpowering. | Report power calculation parameters (effect size source, alpha, 1-beta) or explicitly state that sample size was determined by convenience/availability. |

## Confirmed Sound Practices
- **SP-001** (`<locator>`): `<Verbatim evidence of verified sound practice, e.g., consistent statcheck outputs, prespecified BH-FDR correction, clean train/test split>`

## Unverifiable Items, Uncertainty & Limitations
- `[UNREADABLE]`: `<any scanned pages, corrupted glyphs, or unparsed figures/tables>`
- `[NEEDS_VERIFICATION]`: `<external citations not provided in /input, raw-data-dependent assumption checks, ambiguous sidedness>`
- `[NOT_APPLICABLE]`: `<checks intentionally skipped because of study design, e.g., blinding in an observational cohort>`
```

---

## 2. Discipline-Specific Verification Modules

### A. Clinical / Interventional Trials (CONSORT-Aligned)
- Verify: random sequence generation, allocation concealment, blinding (participants/assessors), prespecified primary endpoint & registration ID, ITT vs per-protocol analysis, attrition flow (`enrolled -> randomized -> analyzed`), a priori power calculation, effect size + 95% CI + exact p-value.
- Guardrail: If an open-label trial justifies why participant blinding was infeasible and uses blinded outcome assessment, record as `sound_practice` or `advisory_suggestion`, NOT `verified_error`.

### B. Observational Epidemiology / Social Science (STROBE-Aligned)
- Verify: cohort/case-control/cross-sectional definition, inclusion/exclusion flow, exposure/outcome operationalization, confounding control (multivariable adjustment, matching, propensity weighting, DAG), missing-data strategy, sensitivity analyses, and **causal-language restraint** (associational vs causal claims).
- Guardrail: Mark randomization and blinding as `[NOT_APPLICABLE]`. Never penalize observational studies for lacking randomization.

### C. Machine Learning & Computational Benchmarks (TRIPOD+AI / Reproducibility)
- Verify: train/validation/test split hygiene, **zero data leakage** (no full-dataset scaling, imputation, oversampling, or feature selection before splitting), patient/group-level splitting where repeated samples exist, multiple seeds/CV folds with uncertainty intervals (mean +/- SD or 95% CI), paired statistical comparisons across datasets/folds with multiplicity control, hyperparameter tuning budget fairness across baselines.
- Guardrail: Mark clinical trial blinding/power calculations as `[NOT_APPLICABLE]` unless human subjects are enrolled.

### D. Experimental Bench / Animal Studies (ARRIVE / MDAR)
- Verify: experimental unit vs biological replicate vs technical replicate (**pseudoreplication check**), randomization/blinding of outcome assessment, exact `n` per group (not just ranges like `n = 3-5`), distributional checks / nonparametric tests for small `n`, multiple-comparison adjustment across panels/timepoints, exact p-values and error-bar definitions (SD vs SEM vs 95% CI).

### E. Systematic Reviews & Meta-Analyses (PRISMA-Aligned)
- Verify: search dates/databases/eligibility criteria, study selection & extraction independence, risk-of-bias tool, fixed-effect vs random-effects model rationale (REML/DL/PauLe-Mandel), heterogeneity statistics (`I^2`, `tau^2`, `Q`, prediction interval), publication bias / small-study assessment, sensitivity/leave-one-out checks, arithmetic match between study table and pooled totals.
