# Paper Logic & Argumentation Audit Report

- **Case ID**: `{{case_id}}`
- **Review Status**: `{{status}}` (`completed` | `partial` | `needs_review` | `failed`)
- **Overall Logical Assessment**: `{{overall_assessment}}`
- **Source Coverage**: {{coverage_summary}}
- **Audit Scope Boundary**: Focuses on claims, evidence support, inferential chains, cross-section coherence, and actionable logic revisions. Excludes prose polishing, plagiarism checks, reference style formatting, raw statistical recomputation, and venue selection.

---

## 1. Executive Summary & Calibration

- **Verified Issues**: Total `{{total_issues}}` (`critical`: {{n_critical}}, `major`: {{n_major}}, `minor`: {{n_minor}}, `advisory`: {{n_advisory}})
- **Issue Category Breakdown**: `factual_error`: {{n_factual}}, `insufficient_evidence`: {{n_evidence}}, `normative_issue`: {{n_normative}}, `advisory_suggestion`: {{n_advisory_cat}}
- **Verified Sound Chains**: {{n_verified_chains}}
- **Needs-Review / External-Verification Items**: {{n_needs_review}}
- **Unchecked / Truncated / Unreadable Boundaries**: {{n_unchecked}}
- **Suppressed False-Positive Candidates** (cited third-party views, intentional controls, declared hypotheticals explicitly protected from misreading): {{n_suppressed_fp}}

---

## 2. Six-Dimension Review Coverage Matrix

| Dimension | Chinese Label | Status (`passed` / `issue` / `needs_review` / `not_checked`) | Findings / Verified Evidence |
|---|---|---|---|
| `factual_grounding` | 事实核验 | {{dim_factual_status}} | {{dim_factual_note}} |
| `citation_support` | 引用支持 | {{dim_citation_status}} | {{dim_citation_note}} |
| `method_design` | 方法设计 | {{dim_method_status}} | {{dim_method_note}} |
| `statistical_reporting` | 统计报告 | {{dim_stat_status}} | {{dim_stat_note}} |
| `argument_chain` | 论证链 | {{dim_chain_status}} | {{dim_chain_note}} |
| `academic_norms` | 学术规范 | {{dim_norms_status}} | {{dim_norms_note}} |

---

## 3. Argumentation Map (RQ / Contribution -> Method -> Evidence -> Conclusion)

| Spine Node ID | Type (`RQ` / `Hypothesis` / `Contribution`) | Locator & Verbatim Excerpt | Linked Method / Assumption | Linked Evidence / Table | Linked Conclusion | Alignment Status |
|---|---|---|---|---|---|---|
| {{node_id}} | {{node_type}} | `{{locator}}` "{{verbatim}}" | {{method_loc}} | {{evidence_loc}} | {{conclusion_loc}} | `intact` / `gap` / `needs_review` |

---

## 4. Logic & Argumentation Issue Ledger (Evidence-Anchored)

> If 0 genuine defects were found, state explicitly: *"No verified logical or argumentation defects were identified in the inspected text; see Section 5 for verified intact argument chains."* Do NOT fabricate placeholder flaws.

### {{issue_id}} — [{{severity_upper}}] {{issue_type}} (`{{issue_category}}` | `{{review_dimension}}`)

- **Premise / Evidence Source**: `{{premise_locator}}`
  > "{{premise_verbatim}}"
- **Target Claim / Conclusion**: `{{claim_locator}}`
  > "{{claim_verbatim}}"
- **Logical Gap Mechanism**: {{gap_mechanism}}
- **Three-Axis Severity Rationale**:
  - *Affects Main Conclusion*: {{affects_main_conclusion}}
  - *Remediability*: {{remediability}}
  - *Affects Reproducibility / Validity*: {{affects_reproducibility_or_validity}}
- **Actionable Sentence-Level Revision**:
  - *Target Sentence*: `{{target_locator}}`
  - *Concrete Edit / Evidence Required*: {{revision_suggestion}}

---

## 5. Verified Sound Argument Chains & Protected Contexts

### 5.1 Verified Intact Chains
- {{verified_chain_item}}

### 5.2 Protected Non-Defect Contexts (False-Positive Guardrail Log)
- {{suppressed_fp_item}}

---

## 6. Needs-Review Items, Unchecked Boundaries & Uncertainty

### 6.1 Items Requiring External or Human Verification (`needs_review`)
- {{needs_review_item}}

### 6.2 Unchecked / Unreadable / Out-of-Scope Boundaries (`not_checked`)
- {{unchecked_item}}

---

## 7. Prioritized Actionable Revision Plan

| Priority | Issue ID | Target Locator | Action Type (`downgrade_claim` / `reconcile_numbers` / `deliver_promised_analysis` / `restore_assumption` / `verify_external_ref`) | Concrete Revision Instruction |
|---|---|---|---|---|
| P1 | {{issue_id}} | `{{target_locator}}` | {{action_type}} | {{concrete_instruction}} |
