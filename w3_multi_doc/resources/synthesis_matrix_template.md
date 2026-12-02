# Multi-Document Scientific Comparison & Synthesis Report

> **Provenance & Honesty Notice**: Every cell below traces back to an exact `(source_document_id, paragraph_id)` locator in the indexed corpus. Unreported attributes are explicitly marked `[NOT_REPORTED]`. Non-comparable metrics, datasets, pollutants/dyes, protocols, or budgets are flagged and **never** pooled or falsely averaged.

## 1. Corpus Scope, Deduplication & Intake Audit

- **Case ID**: `<case_id>`
- **Total Supplied Source Files**: `<n_files>`
- **Distinct Canonical Papers**: `<n_canonical>`
- **Deduplicated Multi-Format / Multi-Version Groups**: `<duplicate_groups_summary>` (flagged `SAME_PAPER_MULTI_FORMAT_NOT_CORROBORATION` so duplicate copies are never double-counted)
- **Out-of-Scope Candidates**: `<out_of_scope_summary>`
- **Unreadable / OCR-Required Pages or Figures**: `<unreadable_summary>`
- **Label vs Content Discrepancies**: `<label_mismatch_summary>`

| Canonical Paper ID | Primary `source_document_id` | Format / `locator_scheme` | Title & Year (from source text) | Member Files (if deduplicated) | Scope Status |
|---|---|---|---|---|---|
| `PAPER_01` | `<doc_id>` | `<locator_scheme>` | `<title> (<year>)` | `<members>` | `in_scope` |

## 2. Common-Field Comparison Matrix

| Paper (`source_document_id`) | Research Question & Task | Method / Paradigm | Dataset / Cohort / Target Substrate | Material & Pollutant / Dye | Evaluation Protocol & Budget | Metric(s), Value(s) & Unit(s) | Main Findings (Direction) | Assumptions & Conditions | Limitations |
|---|---|---|---|---|---|---|---|---|---|
| `<doc_id>` | `<value>` `[doc_id \| para_id]` | `<value>` `[doc_id \| para_id]` | `<value>` `[doc_id \| para_id]` | `<value>` `[doc_id \| para_id]` | `<value>` `[doc_id \| para_id]` | `<metric: val unit>` `[doc_id \| para_id]` | `<finding>` `[doc_id \| para_id]` | `<assumptions>` `[doc_id \| para_id]` | `<limitations>` `[doc_id \| para_id]` |

## 3. Two-Level Comparability Gate & Comparable Subsets

### 3.1 Comparable Subsets (Safe for Direct Quantitative Comparison)

- **Subset C1**: `<list of canonical paper IDs>` — Shared task, dataset/pollutant, metric, and compatible units/protocol.

### 3.2 Pairwise Comparability Audit

| Paper Pair | Verdict | Pooling Allowed? | Comparability Flags | Specific Condition Differences (with Locators) |
|---|---|---|---|---|
| `<doc_A>` vs `<doc_B>` | `directly_comparable` / `subset_or_conditional_comparable` / `non_comparable` | `YES` / `NO` | `<flags>` | `<exact differing task/dataset/material/pollutant/unit/budget/protocol>` |

## 4. Cross-Document Consensus, Complementarity & Conflict Attribution Ledger

| Relation ID | Type | Papers Involved | Claim Summary | Attribution / Explanation | Supporting Verbatim Evidence (`source_document_id \| paragraph_id`) |
|---|---|---|---|---|---|
| `SYN_01` | `consensus` / `complementary` / `direct_contradiction_same_setting` / `conditional_divergence_different_setting` / `unattributable_contradiction` | `<doc_A>, <doc_B>` | `<summary>` | `<attributed condition differences or [UNATTRIBUTABLE_CONFLICT]>` | `doc_A \| P3`: `"..."`; `doc_B \| P5`: `"..."` |

## 5. Evidence Gaps, Unreported Conditions & Uncertainty Register

- **Unreported Fields (`[NOT_REPORTED]`)**: `<list by doc_id and field>`
- **Non-Comparable Conditions Retained (Never Pooled)**: `<list>`
- **Unreadable / Ambiguous Source Regions (`[UNREADABLE]`)**: `<list>`
- **Audit Status**: Verified by `synthesis_grounding_verify.py` (`verdict`, `error_count`, `warning_count`).
