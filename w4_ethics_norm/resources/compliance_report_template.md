# Scholarly Ethics & Compliance Audit Report

> **Scope & Disclaimer**: This automated + source-bound review audits academic integrity, citations, privacy/de-identification, copyright/licensing, research ethics, and submission guidelines strictly against the supplied files. It does **not** constitute formal legal advice, an official IRB/IACUC determination, or an allegation of intentional misconduct unless proven by verifiable in-corpus evidence.

---

## 1. Case Metadata & Audit Status

| Field | Value |
|---|---|
| `case_id` | `<exact verbatim case_id from /input/case.json>` |
| Overall Compliance Status | `<pass / conditional_pass / blocked_critical_issues / partial_audit>` |
| Detected Study Type(s) | `<e.g., human_subjects + clinical_trial + empirical_data_code, OR pure_theory_or_simulation>` |
| Target Journal / Conference Guide | `<Guide Name + Version/Date, or [MISSING_IN_SOURCE]>` |
| Audited Files | `<list every file from compliance_index.json with parse status>` |
| Unreadable / Uninspected Scope | `<explicit list or None>` |

---

## 2. Study-Type Applicability Gate Matrix

| Compliance Domain | Applicability | Trigger Evidence (Locator & Quote) | Audit Outcome |
|---|---|---|---|
| Human Subjects Ethics (IRB & Consent) | `Applicable` / `[NOT_APPLICABLE]` | `<file:locator — "verbatim quote" or reason exempt>` | `<compliant / missing_mandatory_disclosure / verified_norm_violation / not_applicable>` |
| Clinical Trial Registration | `Applicable` / `[NOT_APPLICABLE]` | `<...>` | `<...>` |
| Animal Research Welfare (IACUC / ARRIVE) | `Applicable` / `[NOT_APPLICABLE]` | `<...>` | `<...>` |
| Biosafety & Dual-Use Oversight | `Applicable` / `[NOT_APPLICABLE]` | `<...>` | `<...>` |
| Privacy & PII De-identification | `Applicable` / `[NOT_APPLICABLE]` | `<...>` | `<...>` |
| Academic Integrity (COI / Funding / Authorship / Duplication) | `Applicable` | `<...>` | `<...>` |
| Citation & Reference Norms | `Applicable` | `<...>` | `<...>` |
| Copyright, Licensing & Data/Code Reuse | `Applicable` / `[NOT_APPLICABLE]` | `<...>` | `<...>` |
| Target Submission Guidelines & Reporting Checklists | `Applicable` / `[MISSING_IN_SOURCE]` | `<...>` | `<...>` |

---

## 3. Mandatory Disclosure Inventory

| Disclosure Item | Status | Exact Source Locator | Verbatim Excerpt / Proof |
|---|---|---|---|
| Ethics Approval (IRB / IACUC) | `<Present / [NOT_REPORTED] / [NOT_APPLICABLE]>` | `<...>` | `<...>` |
| Informed Consent / Waiver | `<Present / [NOT_REPORTED] / [NOT_APPLICABLE]>` | `<...>` | `<...>` |
| Clinical Trial / Protocol Registration | `<Present / [NOT_REPORTED] / [NOT_APPLICABLE]>` | `<...>` | `<...>` |
| Conflict of Interest (COI) | `<Present / Contradictory / [NOT_REPORTED]>` | `<...>` | `<...>` |
| Funding & Sponsorship | `<Present / [NOT_REPORTED]>` | `<...>` | `<...>` |
| Data & Code Availability + License | `<Present / Placeholder / [NOT_REPORTED] / [NOT_APPLICABLE]>` | `<...>` | `<...>` |
| Author Contributions (CRediT) | `<Present / [NOT_REPORTED]>` | `<...>` | `<...>` |
| Generative AI Usage Disclosure | `<Present / [NOT_REPORTED]>` | `<...>` | `<...>` |

---

## 4. Detailed Findings (Typed, Evidence-Bound, Severity-Calibrated)

> Finding categories strictly separate:
> - `verified_norm_violation` (proven in-corpus violation or factual contradiction)
> - `missing_mandatory_disclosure` (applicable required declaration absent across full corpus)
> - `ambiguous_needs_author_clarification` (insufficient local evidence; requires author confirmation or external lookup)
> - `compliant_practice` (verified compliant)
> - `not_applicable_to_study_type` (explicitly exempt)

### Finding `<ID>`: `<Concise Neutral Title>`
- **Category**: `<verified_norm_violation | missing_mandatory_disclosure | ambiguous_needs_author_clarification | compliant_practice | not_applicable_to_study_type>`
- **Severity**: `<critical_blocker | major_disclosure_gap | minor_norm | advisory | compliant | not_applicable>`
- **Compliance Domain**: `<e.g., privacy_pii | human_ethics | academic_integrity | copyright_reuse | citation_norms | submission_guide>`
- **Normative Basis**: `<Exact standard e.g. ICMJE / COPE / HIPAA Safe Harbor / Provided Author Guide vX.Y>`
- **Source Locator(s)**: `<file:page/line/row>`
- **Verbatim Evidence**:
  > `"<exact quote from source, or exhaustive-scan [NOT_REPORTED] attestation>"`
- **Assessment**: `<Objective, non-defamatory factual analysis>`
- **Actionable Remediation**: `<Concrete edit, redaction, verification, or replacement step>`

---

## 5. Evidence Gaps, Unverified Items & Limitations

- Items marked `[UNVERIFIED_EXTERNAL_LOOKUP_REQUIRED]` (e.g., external DOI/PubMed existence checks when offline)
- Items marked `[UNREADABLE_OR_SCANNED]` (e.g., image-only figures or scanned PDF pages)
- Items marked `[MISSING_IN_SOURCE]` (e.g., target journal author guidelines not supplied)

---

## 6. Ready-to-Paste Remediation Declaration Templates

*(Include ONLY templates matching actual `missing_mandatory_disclosure` or `verified_norm_violation` items found above, with bracketed `[AUTHOR_TO_FILL]` fields so no approval numbers or grant IDs are ever fabricated.)*

- **Ethics & Consent Statement (if applicable)**:
  > This study was approved by the Institutional Review Board of `[AUTHOR_TO_FILL: Institution Name]` (Approval No. `[AUTHOR_TO_FILL: Protocol ID]`) and conducted in accordance with the Declaration of Helsinki. Written informed consent was obtained from all participants `[OR: waived by the IRB due to retrospective analysis of fully de-identified records]`.
- **Conflict of Interest & Funding Statement (if missing or inconsistent)**:
  > This work was supported by `[AUTHOR_TO_FILL: Funding Agency / Sponsor]` under Grant No. `[AUTHOR_TO_FILL: Grant ID]`. The authors declare the following financial/non-financial competing interests: `[AUTHOR_TO_FILL: disclose sponsor role, honoraria, employment, or confirm no competing interests]`.
- **Data & Code Availability Statement (if missing or placeholder)**:
  > The de-identified dataset and analysis code supporting the findings of this study are publicly archived at `[AUTHOR_TO_FILL: Persistent DOI / Verified Repository URL]` under the `[AUTHOR_TO_FILL: License e.g., MIT / CC BY 4.0]` license.
