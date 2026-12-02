# Structured Scientific Peer Review Report

- **Case ID**: `<case_id>`
- **Review Status**: `<completed | partial | blocked>`
- **Manuscript Type**: `<empirical_experimental | theoretical_analytical | survey_review | mixed_unknown>`
- **Overall Calibrated Assessment**: `<accept_or_minor_edits | minor_revision | major_revision | reject_or_major_rework | blocked_or_partial>`
- **Sources Inspected**: `<source_id: rel_path (sha256 prefix, pages, read_status)>`

---

## 1. Executive Summary

Provide a concise, neutral 3-5 sentence synthesis of what the manuscript actually does (strictly grounded in the inspected source files), its main verified strengths, its most consequential verified issues (if any), and the calibrated basis for the overall assessment. Do not fabricate defects if the manuscript is sound.

---

## 2. Six-Facet Coverage Matrix

| Facet | Status | Strengths | Major | Minor | Needs Review / Gaps | Key Takeaway |
|---|---|---:|---:|---:|---:|---|
| `factual_verification` (事实核验) | `<passed/issues_found/needs_review>` | 0 | 0 | 0 | 0 | `<concise evidence-backed summary>` |
| `citation_support` (引用支持) | `<passed/issues_found/needs_review>` | 0 | 0 | 0 | 0 | `<concise evidence-backed summary>` |
| `methodology_design` (方法设计) | `<passed/issues_found/needs_review/not_applicable>` | 0 | 0 | 0 | 0 | `<distinguish method_flaw vs incomplete_reporting>` |
| `statistical_reporting` (统计报告) | `<passed/issues_found/needs_review/not_applicable>` | 0 | 0 | 0 | 0 | `<uncertainty, significance tests, replication>` |
| `argumentation_logic` (论证链) | `<passed/issues_found/needs_review>` | 0 | 0 | 0 | 0 | `<claim-evidence alignment & limitations>` |
| `academic_norms` (学术规范) | `<passed/issues_found/needs_review>` | 0 | 0 | 0 | 0 | `<structure, cross-refs, availability, ethics>` |

---

## 3. Verified Strengths

List concrete strengths backed by exact locators and verbatim excerpts.

- **STR-01** (`<facet>`) — **Locator**: `<S01|p.X|sec:...|S01:P...|L...-L...>`
  - **Evidence**: `"<exact verbatim excerpt>"`
  - **Assessment**: `<why this contributes to soundness/rigor/reproducibility>`

---

## 4. Major / Critical Issues (Substantive Defects)

If zero critical/major defects were found, state explicitly: *"None verified in the inspected manuscript."*

- **DEF-01** [`<CRITICAL | MAJOR>` | `<issue_type>` | `<facet>`] **<Concise Issue Title>**
  - **Primary Locator**: `<S01|p.X|sec:...|S01:P...|L...-L...>`
  - **Primary Evidence**: `"<exact verbatim excerpt or [NOT_REPORTED] justification>"`
  - **Secondary Locator (if cross-section/citation pair)**: `<S01|p.Y|Table N|...>`
  - **Secondary Evidence**: `"<exact verbatim excerpt or table cell>"`
  - **Analytical Basis**: `<exact discrepancy, logical gap, or methodological rationale>`
  - **Actionable Revision Guidance**: `<specific, verifiable steps for the authors>`

---

## 5. Minor Issues & Academic Norm / Reproducibility Notes

Separate localized reporting omissions and academic-norm items from substantive scientific flaws.

- **DEF-02** [`MINOR` | `<incomplete_reporting | norm_compliance | insufficient_evidence>` | `<facet>`] **<Concise Issue Title>**
  - **Locator**: `<locator>`
  - **Evidence**: `"<verbatim excerpt or [NOT_REPORTED]>"`
  - **Actionable Revision Guidance**: `<concrete fix>`

---

## 6. Advisory Suggestions (Non-Blocking)

- **ADV-01** [`ADVISORY` | `advisory_suggestion` | `<facet>`] `<Optional strengthening idea that does not constitute a defect>`

---

## 7. Actionable Revision Checklist

1. [ ] **(`DEF-01`, Major)**: `<Concrete checkable revision task>`
2. [ ] **(`DEF-02`, Minor)**: `<Concrete checkable revision task>`

---

## 8. Uncertainty, Verification Gaps & Reviewer Scope Limitations

Explicitly separate what was verified from what could not be verified (`[NEEDS_REVIEW]`, `[UNREADABLE]`, `[CITATION_SOURCE_UNAVAILABLE]`, `[NOT_REPORTED]`).

- **GAP-01** `[CITATION_SOURCE_UNAVAILABLE]` (`citation_support`): `<Explain what external materials or visual details could not be verified from /input/ alone>`
- **Parse / Readability Notes**: `<Report any low-text pages, garbled glyphs, or OCR fallbacks honestly>`
- **Out-of-Scope Note**: Language polishing, translation, plagiarism checking, and journal typesetting are outside the scope of this scientific quality audit.
