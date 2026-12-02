# Scientific Claim & Quantitative Data Extraction Report Template

> Reusable template paired with `resources/extraction_schema_rubric.json` and `scripts/claim_record_builder.py`.
> Every claim and numerical record must cite an exact locator (`source_file`, `page` ONLY for true PDFs, `section_id`, `paragraph_id`, `table_id:rN:cM`, or `figure_id`) and verbatim quote.

- **Case ID**: `<case_id>`
- **Run Status**: `<completed | partial | insufficient_evidence | failed>`
- **Schema / Rubric**: `1.0.0` (`resources/extraction_schema_rubric.json`)
- **Sources Indexed**: `<file_1 (format, status); file_2 (format, status)>`

## 1. Executive Summary

<Concise, strictly grounded overview of paper scope, primary experimental findings, and any extraction limits or conflicts.>

## 2. Target Fields Extraction Ledger (`target-fields.json`)

| Field ID | Status | Raw Value | Scalar | Units | Error | Statistic | Condition | Comparator | Attribution | Locator | Verbatim Quote |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `<field_id>` | `reported` / `not_reported` / `source_conflict` / `extraction_failed` | `<verbatim>` | `<float or blank>` | `<verbatim or [NOT_REPORTED]>` | `<val (type)>` | `<metric/stat>` | `<bound condition>` | `<baseline>` | `author_own` / `cited_prior_work` | `<file / p.N / P_id / T_id:r:c>` | `"<exact quote>"` |

## 3. Key Conclusions Ledger

### Author's Own Findings (`author_finding`)
- **CLM_001** (`definitive` / `qualified` / `suggestive`): <Claim text faithful to original epistemic strength>
  - **Conditions**: <Dataset / cohort / temperature / dosage / timepoint / regime>
  - **Scope / Limits**: <Explicit boundaries stated by authors>
  - **Linked Data IDs**: `DAT_001, DAT_002`
  - **Evidence**: `<locator>` — `"<verbatim quote>"`

### Limitations & Scope Boundaries (`limitation`)
- **CLM_00X** (`qualified`): <Explicit limitation acknowledged in source>
  - **Evidence**: `<locator>` — `"<verbatim quote>"`

### Speculative Hypotheses / Suggestions (`speculative_hypothesis`)
- **CLM_00Y** (`speculative` / `suggestive`): <Hedged hypothesis preserved without epistemic inflation>
  - **Evidence**: `<locator>` — `"<verbatim quote>"`

### Cited Prior Work (`cited_prior_work` / `[CITED_PRIOR_WORK]`)
- **CLM_00Z** (`qualified`): <External baseline/literature finding explicitly separated from author results>
  - **Evidence**: `<locator>` — `"<verbatim quote>"`

## 4. Structured Quantitative Data Table

| Data ID | Status | Attr | Subject / Method | Metric | Raw Value | Unit | Error | n | Baseline | p-value | Condition | Locator |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `DAT_001` | `reported` | `author_own` | `<method/group>` | `<metric>` | `<raw>` | `<unit>` | `<err (type)>` | `<n>` | `<baseline>` | `<p>` | `<condition>` | `<locator>` |

## 5. Cross-Source Conflicts Log (`[CONFLICT_IN_SOURCE]`)

- **CF_001** `[CONFLICT_IN_SOURCE]` (`rounding_difference` / `material_conflict`): <Description with exact values and locators from both Source A and Source B.>

## 6. Unreported & Figure-Only Register (`[NOT_REPORTED]` vs. `[FIGURE_ONLY_UNREADABLE]`)

- **UF_001** `[NOT_REPORTED]` (`not_reported`): **<field/item>** — Genuinely absent across all indexed materials (`scalar: null`, never coerced to `0`).
- **UF_002** `[FIGURE_ONLY_UNREADABLE]` (`extraction_failed`): **<Fig. X>** at `<locator>` — Trend shown only in plot with no printed numeric value in text or caption.

## 7. Uncertainty, Quality Checks & Reproducibility

- Verification Status: `<PASS / FAIL>` (from `extraction_grounding_verify.py`)
- Runtime / Extraction Warnings: <List any OCR pages, garbled glyphs, missing units, or unsupported attachments>
