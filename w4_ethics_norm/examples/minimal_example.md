# Illustrative End-to-End Walkthrough (`w4_ethics_norm`)

> **[ILLUSTRATIVE EXAMPLE — NOT A FORMAL BENCHMARK CASE]**
> The synthetic scenarios below demonstrate the CLI interface, applicability gating, typed verdict outputs, and strict grounding verification. They are illustrative only and do not represent official evaluation cases or pre-baked answers.

---

## Example A: Clinical + Empirical Manuscript with Multiple Compliance Gaps

### 1. Illustrative Input Directory (`/input/`)
- `/input/case.json`:
  ```json
  {
    "case_id": "demo_clinical_001",
    "output_contract": {
      "required": ["case_id", "overall_compliance_verdict", "findings", "applicability_matrix", "disclosure_inventory"]
    }
  }
  ```
- `/input/task.md`: *"Perform a full pre-submission scholarly ethics, privacy, copyright, citation, and integrity compliance review."*
- `/input/manuscript.md`: Retrospective cohort of 85 hospitalized patients with:
  - No IRB approval or informed consent statement
  - Conflict of Interest: *"The authors declare no competing interests."*
  - Acknowledgments: *"This study was funded by Apex Pharma Inc. under Grant No. APX-2024-09."*
  - Data Availability: *"Code is publicly available at https://github.com/user/repo."*
  - Figure 2 caption: *"Figure 2: Workflow diagram adapted from previous literature."* (no citation, no license)
  - Body text containing `TODO: confirm p-value` and orphan citation `[9]` (only references `[1]`–`[3]` listed)
- `/input/cohort_data.csv`: Contains unredacted `patient_name`, `email`, `phone`, and `dob` columns.

### 2. Commands Run
```bash
python3 /skills/weekly-skill/scripts/compliance_intake_extract.py \
  --input-dir /input \
  --out-index /app/work/compliance_index.json \
  --out-brief /app/work/case_brief.json \
  --rubric /skills/weekly-skill/resources/ethics_compliance_rubric.json

python3 /skills/weekly-skill/scripts/ethics_norm_audit.py \
  --index /app/work/compliance_index.json \
  --out-audit /app/work/compliance_audit.json \
  --out-draft-md /app/work/draft_report.md \
  --rubric /skills/weekly-skill/resources/ethics_compliance_rubric.json \
  --init-checkpoint /app/output/result.json

# After Stage-3 contextual synthesis writes /app/output/compliance_report.md,
# /app/output/compliance_findings.json, and final /app/output/result.json:
python3 /skills/weekly-skill/scripts/compliance_grounding_verify.py \
  --index /app/work/compliance_index.json \
  --audit /app/work/compliance_audit.json \
  --report-md /app/output/compliance_report.md \
  --result-json /app/output/result.json \
  --findings-json /app/output/compliance_findings.json \
  --case-json /input/case.json \
  --rubric /skills/weekly-skill/resources/ethics_compliance_rubric.json \
  --out-verify /app/work/verify_report.json \
  --strict
```

### 3. Illustrative Output Highlights (Example Only)
- **Overall Verdict**: `blocked_critical_issues`
- **Key Typed Findings**:
  1. `CHK_PII_LEAK` (`verified_norm_violation` / `critical_blocker`): Unredacted `direct_name`, `email`, `phone`, `exact_dob` in `cohort_data.csv:row_2:col_email` etc., masked in summary with exact de-identification remediation.
  2. `CHK_HUMAN_IRB` & `CHK_HUMAN_CONSENT` (`missing_mandatory_disclosure` / `critical_blocker`): Human cohort trigger cited at exact line; full-corpus scan `[NOT_REPORTED]`.
  3. `CHK_COI_FUNDING_CONTRADICTION` (`verified_norm_violation` / `critical_blocker`): Quotes both *"no competing interests"* and *"funded by Apex Pharma Inc."* neutrally without accusing intentional fraud.
  4. `CHK_DATA_CODE_PLACEHOLDER` (`verified_norm_violation` / `major_disclosure_gap`): Placeholder URL `https://github.com/user/repo`.
  5. `CHK_THIRD_PARTY_REUSE` (`verified_norm_violation` / `major_disclosure_gap`): Figure 2 *"adapted from previous literature"* without citation or reuse license.
  6. `CHK_DRAFT_PLACEHOLDERS` (`verified_norm_violation` / `major_disclosure_gap`): Residual `TODO` marker with line locator.
  7. `CHK_CITATION_CONSISTENCY` (`verified_norm_violation` / `minor_norm`): Orphan citation `[9]` absent from References.
- **Applicability Exemptions**: `animal_welfare` and `biosafety_dual_use` cleanly marked `[NOT_APPLICABLE]`.
- **Stage 4 Verification**: `[VERIFY PASS] errors=0 warnings=0`.

---

## Example B: Clean Pure-Theory Mathematics / CS Paper (Zero False Alerts)

### 1. Illustrative Input
- `/input/theory_paper.tex`: Proves asymptotic upper bounds in Banach spaces (`Theorem 1`, `Lemma 2`, `Proof.`), includes consistent BibTeX citations, Conflict of Interest (*"The authors declare no competing interests"*), and Funding (*"Supported by NSF Grant DMS-2024001"*). Mentions *"mouse cursor latency"* only as an excluded metaphor in one sentence.

### 2. Illustrative Output Highlights (Example Only)
- **Study Profile**: `active_domains=["pure_theory_or_simulation"]`, `is_pure_theory_or_simulation=true`, `requires_human_ethics=false`, `requires_animal_ethics=false`.
- **Applicability Gate Matrix**:
  - Human Subjects Ethics (IRB & Consent): `[NOT_APPLICABLE]` (`not_applicable_to_study_type`)
  - Clinical Trial Registration: `[NOT_APPLICABLE]` (`not_applicable_to_study_type`)
  - Animal Research Welfare (IACUC / ARRIVE): `[NOT_APPLICABLE]` (`not_applicable_to_study_type`)
  - Biosafety & Dual-Use Oversight: `[NOT_APPLICABLE]` (`not_applicable_to_study_type`)
- **Overall Verdict**: `pass_no_verified_violations` (`critical_blocker=0`, `major_disclosure_gap=0`, `minor_norm=0`).
- **Adversarial Guardrail Demo**: If a careless reviewer inserts *"Missing IRB approval"* or *"The authors committed plagiarism"* into `compliance_report.md`, Script 3 (`--strict`) immediately exits with code `1` reporting `FALSE_APPLICABILITY_VIOLATION` and `UNSUPPORTED_MISCONDUCT_ACCUSATION`.
