# Illustrative Minimal End-to-End Example (`w2-logic-review`)

> **Notice**: This document is a purely **illustrative synthetic example** designed to demonstrate the Skill's input layout, CLI invocation, and output schema. It is **NOT** an official evaluation case or pre-baked answer.

---

## 1. Illustrative Input Directory (`/input/`)

### `/input/case.json`
```json
{
  "case_id": "example-logic-audit-001",
  "title": "Illustrative Synthetic Manuscript Logic Audit",
  "output_contract": {
    "required": [
      "case_id",
      "status",
      "overall_assessment",
      "issues",
      "verified_chains",
      "needs_review_items",
      "unchecked_items",
      "sources",
      "uncertainty",
      "change_records"
    ]
  }
}
```

### `/input/manuscript.md` (Excerpt)
```markdown
# Sleep Duration and Cognitive Speed in Adult Cohorts

## Abstract
We analyze an observational cohort of 420 adults to examine sleep duration and cognitive speed.
Our findings prove that shorter sleep directly causes cognitive decline across all clinical populations.
Our lightweight scoring model also achieves superior efficiency compared to standard baselines.

## 1. Introduction
We address two research questions:
RQ1: Is habitual sleep duration associated with processing speed?
RQ2: Does seasonal daylight variation moderate sleep stability?
Our main contributions are as follows:
- First, we evaluate sleep duration and processing speed in an adult cohort.
- Second, we provide a formal convergence proof for our adaptive risk estimator.

## 2. Methods
This is a cross-sectional observational study evaluated solely on a single dataset (SleepCohort-A, N=420).
Prior work (Lee et al., 2021) argued that caffeine intake causes insomnia, which we do not test here.
As a negative control, we also evaluate a shuffled-label control group.

## 3. Results
For RQ1, shorter sleep duration was associated with slower processing speed (r = -0.34, p < 0.01).
Table 1: Model Performance and Runtime Comparison
| Method | Accuracy (%) | Latency (ms) |
| --- | --- | --- |
| Baseline-Linear | 81.2 | 12.4 |
| Proposed (Ours) | 84.5 | 46.8 |
| Shuffled Control | 49.8 | 12.1 |

## 4. Discussion & Conclusion
In conclusion, our results prove that short sleep causes cognitive decline in all settings.
```

---

## 2. Exact CLI Invocation

```bash
# Stage 1: Extract structural argument spine & tables
python3 /skills/weekly-skill/scripts/argument_graph_extract.py \
  --input-dir /input \
  --work-dir /app/work \
  --case-json /input/case.json \
  --task-md /input/task.md

# Stage 2: Deterministic logic-chain audit + early checkpoint
python3 /skills/weekly-skill/scripts/logic_chain_audit.py \
  --argument-index /app/work/argument_index.json \
  --case-brief /app/work/case_brief.json \
  --out /app/work/logic_audit.json \
  --rubric /skills/weekly-skill/resources/argument_audit_rubric.json \
  --init-checkpoint /app/output/result.json

# Stage 4 (after Stage 3 synthesis of final result.json and logic_review_report.md):
python3 /skills/weekly-skill/scripts/logic_review_verify.py \
  --argument-index /app/work/argument_index.json \
  --logic-audit /app/work/logic_audit.json \
  --result-json /app/output/result.json \
  --report-md /app/output/logic_review_report.md \
  --case-json /input/case.json \
  --out /app/work/verify_report.json \
  --strict
```

---

## 3. Illustrative Output Excerpt (`/app/output/result.json` — Example Only)

```json
{
  "case_id": "example-logic-audit-001",
  "status": "completed",
  "overall_assessment": "critical_logical_or_factual_contradictions_detected",
  "severity_summary": {
    "critical": 3,
    "major": 3,
    "minor": 0,
    "advisory": 0
  },
  "issues": [
    {
      "issue_id": "ISS-001",
      "issue_type": "unanswered_research_question",
      "review_dimension": "academic_norms",
      "issue_category": "normative_issue",
      "severity": "major",
      "premise": {
        "text": "RQ2: Does seasonal daylight variation moderate sleep stability?",
        "locator_short": "manuscript.md:SEC03:p.1:S0007:L11"
      },
      "conclusion_or_claim": {
        "text": "For RQ1, shorter sleep duration was associated with slower processing speed (r = -0.34, p < 0.01).",
        "locator_short": "manuscript.md:SEC05:p.1:S0014:L22"
      },
      "gap_mechanism": "RQ2 is posed in Introduction but never addressed in Methods or Results, nor deferred in Limitations.",
      "revision_suggestion": "Either add a Results analysis evaluating seasonal daylight moderation for RQ2, or remove RQ2 at manuscript.md:SEC03:p.1:S0007:L11 and defer it to Limitations."
    },
    {
      "issue_id": "ISS-002",
      "issue_type": "correlation_to_causation_leap",
      "review_dimension": "argument_chain",
      "issue_category": "insufficient_evidence",
      "severity": "critical",
      "premise": {
        "text": "For RQ1, shorter sleep duration was associated with slower processing speed (r = -0.34, p < 0.01).",
        "locator_short": "manuscript.md:SEC05:p.1:S0014:L22"
      },
      "conclusion_or_claim": {
        "text": "Our findings prove that shorter sleep directly causes cognitive decline across all clinical populations.",
        "locator_short": "manuscript.md:SEC02:p.1:S0002:L4"
      },
      "gap_mechanism": "Cross-sectional correlational evidence (r = -0.34) is escalated to an unhedged causal claim in the Abstract.",
      "revision_suggestion": "Rewrite manuscript.md:SEC02:p.1:S0002:L4 to replace 'prove that shorter sleep directly causes' with 'indicate that shorter sleep is associated with'."
    },
    {
      "issue_id": "ISS-003",
      "issue_type": "quantitative_or_directional_contradiction",
      "review_dimension": "factual_grounding",
      "issue_category": "factual_error",
      "severity": "critical",
      "premise": {
        "text": "Table 1 (Model Performance and Runtime Comparison): Proposed (Ours) Latency (ms)=46.8 vs Baseline-Linear Latency (ms)=12.4",
        "locator_short": "manuscript.md:SEC05:p.1:TBL01:L24-L28"
      },
      "conclusion_or_claim": {
        "text": "Our lightweight scoring model also achieves superior efficiency compared to standard baselines.",
        "locator_short": "manuscript.md:SEC02:p.1:S0003:L5"
      },
      "gap_mechanism": "Abstract claims superior efficiency, contradicting Table 1 where Proposed (Ours) takes 46.8 ms vs Baseline-Linear's 12.4 ms.",
      "revision_suggestion": "Revise manuscript.md:SEC02:p.1:S0003:L5 to remove 'superior efficiency' and state the accuracy-latency tradeoff (84.5% at 46.8 ms vs 81.2% at 12.4 ms)."
    }
  ],
  "suppressed_false_positives": [
    {
      "sentence_id": "S0012",
      "attribution": "cited_other",
      "reason": "Protected Lee et al. (2021) third-party causal claim from being misflagged as author overclaiming."
    },
    {
      "sentence_id": "S0013",
      "attribution": "intentional_control",
      "reason": "Protected Shuffled Control (49.8% accuracy) from being misflagged as a contradiction to model performance."
    }
  ],
  "verified_chains": [
    {
      "chain_type": "rq_to_evidence_alignment",
      "label": "RQ1",
      "summary": "RQ1 is properly backed by empirical results at S0014."
    }
  ]
}
```
