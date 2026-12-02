# Minimal Illustrative End-to-End Example

> **IMPORTANT DISCLAIMER**: All inputs, manuscript excerpts, numbers, and outputs below are **purely synthetic illustrations** designed to demonstrate the CLI interface and output schema. They are **not** formal evaluation cases, benchmark results, or pre-baked answers.

---

## 1. Illustrative Input Directory (`/tmp/demo_input/`)

### `/tmp/demo_input/case.json`

```json
{
  "case_id": "demo-synthetic-001",
  "title": "Illustrative Synthetic Statistical Review Case",
  "output_contract": {
    "required_fields": [
      "case_id",
      "status",
      "review_report",
      "findings",
      "sound_practices",
      "evidence_and_boundaries",
      "result_status"
    ]
  }
}
```

### `/tmp/demo_input/task.md`

```markdown
# Review Task
Perform a source-grounded methodology and statistical review covering:
1. Study design and causal claim alignment
2. Variable definitions and missing-data handling
3. Statistical methods and multiplicity control
4. Sample size arithmetic and power justification
5. Result reporting consistency (p-values, confidence intervals, counts)
```

### `/tmp/demo_input/manuscript.md` (Synthetic Excerpt)

```markdown
# Effects of Sleep Coaching on Daytime Alertness: A Randomized Controlled Trial

## Methods
We conducted a randomized controlled trial enrolling a total of N = 60 participants,
assigned to the intervention group (n = 30) and control group (n = 28). Outcomes were
measured using the validated Epworth Sleepiness Scale (ESS). Data were analyzed in R version 4.3.1.

## Results
At 8 weeks, the intervention group showed lower ESS scores than controls, t(56) = 1.25, p = 0.004.
The mean difference was -2.1 points (95% CI: -4.2 to 0.5, p = 0.004).
Adherence was achieved by 18/30 (72.0%) participants in the intervention arm.
```

---

## 2. Exact CLI Invocation

```bash
# Stage 1: Intake & deterministic source indexing
python3 /skills/weekly-skill/scripts/stat_intake_extract.py \
  --input-dir /tmp/demo_input \
  --work-dir /tmp/demo_work

# Stage 2: Deterministic statistical audit & early checkpoint
python3 /skills/weekly-skill/scripts/stat_audit_engine.py \
  --work-dir /tmp/demo_work \
  --rubric /skills/weekly-skill/resources/stat_review_rubric.json \
  --emit-draft-report /tmp/demo_output/stat_review_report.md \
  --emit-draft-result /tmp/demo_output/result.json

# Stage 4: Grounding, calibration & output_contract verification
python3 /skills/weekly-skill/scripts/review_grounding_verify.py \
  --result-json /tmp/demo_output/result.json \
  --report-md /tmp/demo_output/stat_review_report.md \
  --work-dir /tmp/demo_work \
  --case-json /tmp/demo_input/case.json \
  --out /tmp/demo_work/grounding_audit.json
```

---

## 3. Illustrative Console Output

```text
[stat_intake_extract] case_id=demo-synthetic-001 health=ok design=rct sources=1 paragraphs=2 tables=0 test_stats=1 cis=1 count_pcts=1
[stat_audit_engine] case_id=demo-synthetic-001 backend=stdlib_pure_python status=major_concerns verified_errors=4 insufficient_evidence=4 reporting_standard=0 sound_practices=3
[review_grounding_verify] verdict=PASS errors=0 warnings=0 quotes=11/11 locators=11/11 reported_nums=13/13 contract=1.00
```

---

## 4. Illustrative Excerpt of `/tmp/demo_output/result.json`

```json
{
  "case_id": "demo-synthetic-001",
  "status": "major_concerns",
  "detected_study_design": "rct",
  "summary": {
    "total_findings": 8,
    "verified_error": 4,
    "insufficient_evidence": 4,
    "reporting_standard": 0,
    "advisory_suggestion": 0,
    "needs_verification": 0,
    "sound_practice": 3,
    "severity_critical": 2,
    "severity_major": 2,
    "severity_minor": 4,
    "severity_info": 0
  },
  "findings": [
    {
      "finding_id": "F-001",
      "core_facet": "result_reporting",
      "broad_facet": "statistical_reporting",
      "check_id": "RR-01",
      "category": "verified_error",
      "severity": "critical",
      "title": "Statcheck p-value mismatch for t(56) = 1.25 [DECISION ERROR at alpha=0.05]",
      "locator_text": "manuscript.md, SRC1:S3, SRC1:P2, L9",
      "quote": "lower ESS scores than controls, t(56) = 1.25, p = 0.004.",
      "reported": {"stat": "t(56)=1.25", "p": "= 0.004"},
      "computed": {"p_two_tailed": 0.216503, "p_interval": [0.214668, 0.218348], "decision_error_alpha_0_05": true}
    },
    {
      "finding_id": "F-002",
      "core_facet": "result_reporting",
      "broad_facet": "statistical_reporting",
      "check_id": "RR-02",
      "category": "verified_error",
      "severity": "critical",
      "title": "Contradiction between 95% CI crossing null (0) and significant p = 0.004 (CI-0001)",
      "locator_text": "manuscript.md, SRC1:S3, SRC1:P2, L9",
      "quote": "The mean difference was -2.1 points (95% CI: -4.2 to 0.5, p = 0.004)."
    },
    {
      "finding_id": "F-003",
      "core_facet": "result_reporting",
      "broad_facet": "fact_verification",
      "check_id": "RR-03",
      "category": "verified_error",
      "severity": "major",
      "title": "Percentage arithmetic mismatch: 18/30 = 60.00% vs reported 72.0%"
    },
    {
      "finding_id": "F-004",
      "core_facet": "sample_size_power",
      "broad_facet": "fact_verification",
      "check_id": "SS-03",
      "category": "verified_error",
      "severity": "major",
      "title": "Unexplained subgroup sum mismatch: 58 vs total N = 60 (gap = 2)"
    },
    {
      "finding_id": "F-008",
      "core_facet": "sample_size_power",
      "broad_facet": "statistical_reporting",
      "check_id": "SS-01",
      "category": "insufficient_evidence",
      "severity": "minor",
      "title": "Sample size / power calculation basis not reported [NOT_REPORTED]",
      "honesty_marker": "[NOT_REPORTED]"
    }
  ],
  "sound_practices": [
    {
      "finding_id": "SP-001",
      "core_facet": "study_design",
      "category": "sound_practice",
      "severity": "info",
      "title": "Randomization procedure documented"
    }
  ],
  "uncertainty": [
    "[NOT_REPORTED] F-008 (manuscript.md, SRC1:S2, SRC1:P1, L4): Sample size / power calculation basis not reported [NOT_REPORTED]"
  ],
  "change_records": [
    {
      "stage": "deterministic_audit_checkpoint",
      "action": "Generated initial source-grounded statistical and methodological audit via stat_audit_engine.py.",
      "artifact": "stat_review_report.md"
    }
  ],
  "report_path": "stat_review_report.md"
}
```

Notice how the Skill cleanly separates **4 verified mathematical/arithmetic errors** (`t(56)=1.25` vs `p=0.004`, 95% CI `[-4.2, 0.5]` crossing `0` vs `p=0.004`, `18/30 = 60.0%` vs `72.0%`, `30 + 28 = 58 != 60`) from **unreported items** (`[NOT_REPORTED]`, e.g., power calculation) and **confirmed sound practices** (randomization, software disclosure), with **100% quote/locator grounding verified**.
