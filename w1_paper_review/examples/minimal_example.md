# Minimal End-to-End Example

> **[ILLUSTRATIVE SYNTHETIC EXAMPLE — NOT A FORMAL BENCHMARK CASE]**
> All inputs, manuscript excerpts, locators, and outputs below are purely synthetic illustrations demonstrating the exact interface, CLI commands, and schema alignment of this Skill. They do NOT represent or pre-bake any official evaluation case.

---

## 1. Illustrative Input Directory (`/input/`)

### `/input/case.json`
```json
{
  "case_id": "demo-paper-review-001",
  "title": "Illustrative Paper Quality Audit Demo",
  "output_contract": {
    "required": [
      "case_id",
      "status",
      "overall_assessment",
      "facet_coverage",
      "verified_strengths",
      "findings",
      "verification_gaps",
      "sources",
      "uncertainty",
      "change_records"
    ]
  }
}
```

### `/input/task.md`
```markdown
Perform a structured scientific quality audit of `/input/manuscript.md` covering factual verification,
citation support, methodology design, statistical reporting, argumentation logic, and academic norms.
Provide exact source locators, verbatim evidence, issue types, severities, and actionable revision guidance.
```

### `/input/manuscript.md` (Synthetic Excerpt)
```markdown
# Rapid Spectral Classification with SpecNet

## Abstract
We propose SpecNet for rapid spectral classification across 500 lab spectra. SpecNet achieves 94.2% accuracy and proves that spectral attention causes higher generalization.

## 1. Introduction
Prior methods struggle on noisy spectra [1]. We evaluate SpecNet on standard benchmarks.

## 2. Methods
We train SpecNet on 500 spectra with an 80/20 train/test split and compare against a ResNet baseline [1].

## 3. Results
Table 1: Main classification results on the held-out test set.

| Model | Accuracy (%) | F1 |
| --- | --- | --- |
| ResNet Baseline | 86.1 | 0.84 |
| SpecNet (Ours) | 91.5 | 0.90 |

As shown in Table 1 and Table 3, SpecNet significantly outperforms the baseline.

## 4. Conclusion
SpecNet reaches 94.2% accuracy and proves that attention causes better generalization.

## References
[1] Doe, J. (2022). Baseline Spectral Networks. Journal of Synthetic Examples.
```

---

## 2. Exact CLI Invocation Sequence

```bash
# Stage 1: Index actual manuscript sources and case specification
python3 /skills/weekly-skill/scripts/manuscript_evidence_index.py \
  --input-dir /input \
  --out-index /app/work/paper_index.json \
  --out-brief /app/work/case_brief.json

# Stage 2: Run deterministic consistency audit + save early honest partial checkpoint
python3 /skills/weekly-skill/scripts/paper_consistency_audit.py \
  --index /app/work/paper_index.json \
  --brief /app/work/case_brief.json \
  --rubric /skills/weekly-skill/resources/peer_review_rubric.json \
  --out-json /app/work/consistency_audit.json \
  --out-md /app/work/consistency_audit.md \
  --init-checkpoint /app/output/result.json

# Stage 3-4: Agent performs full semantic reading across all 6 facets, updates
# /app/output/result.json (status="completed") and writes /app/output/review_report.md.

# Stage 5: Verify grounding, quotes, locators, numbers, calibration, and output_contract
python3 /skills/weekly-skill/scripts/peer_review_verify.py \
  --result /app/output/result.json \
  --report-md /app/output/review_report.md \
  --index /app/work/paper_index.json \
  --audit /app/work/consistency_audit.json \
  --case /input/case.json \
  --out /app/work/verify_report.json
```

---

## 3. Illustrative Final Output (`/app/output/result.json`)

> **[ILLUSTRATIVE OUTPUT ONLY]**

```json
{
  "case_id": "demo-paper-review-001",
  "status": "completed",
  "overall_assessment": {
    "decision": "major_revision",
    "overall_band": "major_revision_or_reject_pending_semantic_review",
    "major_defect_count": 4,
    "minor_defect_count": 3,
    "verified_strength_count": 4,
    "rationale": "Manuscript reports a clear baseline comparison and train/test split, but contains a primary Abstract/Conclusion vs Table 1 accuracy contradiction (94.2% vs 91.5%), a dangling Table 3 reference, an unsupported causal claim, and an unsupported statistical significance claim."
  },
  "facet_coverage": {
    "factual_verification": {"status": "issues_found", "major_count": 1, "minor_count": 0},
    "citation_support": {"status": "passed", "major_count": 0, "minor_count": 0, "gaps_count": 1},
    "methodology_design": {"status": "passed", "major_count": 0, "minor_count": 0},
    "statistical_reporting": {"status": "issues_found", "major_count": 1, "minor_count": 1},
    "argumentation_logic": {"status": "issues_found", "major_count": 1, "minor_count": 1},
    "academic_norms": {"status": "issues_found", "major_count": 1, "minor_count": 1}
  },
  "verified_strengths": [
    {
      "id": "STR-01",
      "facet": "methodology_design",
      "summary": "Explicit 80/20 train/test split and ResNet baseline comparison documented.",
      "evidence_locator": "S01|p.1|sec:methods|S01:P003|L9-L9",
      "verbatim_quote": "We train SpecNet on 500 spectra with an 80/20 train/test split and compare against a ResNet baseline [1]."
    }
  ],
  "findings": [
    {
      "id": "DEF-01",
      "facet": "factual_verification",
      "issue_type": "factual_error",
      "severity": "major",
      "check_code": "ABSTRACT_BODY_METRIC_MISMATCH",
      "title": "Cross-section numeric mismatch for accuracy (abstract: 94.2% vs Table 1: 91.5%)",
      "description": "Abstract and Conclusion report 94.2% accuracy for SpecNet, whereas Table 1 reports 91.5%.",
      "evidence_locator": "S01|p.1|sec:abstract|S01:P001|L4-L4",
      "verbatim_quote": "SpecNet achieves 94.2% accuracy and proves that spectral attention causes higher generalization.",
      "secondary_locator": "S01|p.1|L14-L17|Table 1|row:SpecNet (Ours)|col:Accuracy (%)",
      "secondary_quote": "Table 1 (SpecNet (Ours) / Accuracy (%)): 91.5",
      "actionable_fix": "Verify the true held-out test accuracy of SpecNet and make Abstract, Table 1, and Conclusion match identically."
    },
    {
      "id": "DEF-02",
      "facet": "academic_norms",
      "issue_type": "factual_error",
      "severity": "major",
      "check_code": "DANGLING_TABLE_REF",
      "title": "Dangling reference to undefined Table 3",
      "description": "Section 3 references Table 3, but only Table 1 is present in the manuscript.",
      "evidence_locator": "S01|p.1|sec:experiments_results|S01:P005|L19-L19",
      "verbatim_quote": "As shown in Table 1 and Table 3, SpecNet significantly outperforms the baseline.",
      "actionable_fix": "Include Table 3 or remove/correct the erroneous cross-reference."
    }
  ],
  "verification_gaps": [
    {
      "id": "GAP-01",
      "facet": "citation_support",
      "status_tag": "[CITATION_SOURCE_UNAVAILABLE]",
      "reason": "Full text of cited reference [1] is not included in /input/; structural resolution passed, but semantic alignment with [1] cannot be confirmed.",
      "recommended_manual_check": "Verify that Doe (2022) supports the noise-sensitivity claim in Introduction."
    }
  ],
  "sources": [
    {"source_id": "S01", "rel_path": "manuscript.md", "read_status": "ok", "page_count": 1}
  ],
  "uncertainty": [
    "[CITATION_SOURCE_UNAVAILABLE] External cited paper [1] full text not provided in /input/."
  ],
  "change_records": [
    {"stage": "automated_consistency_audit", "note": "Initial deterministic checkpoint saved."},
    {"stage": "final_semantic_review_and_verify", "note": "Verified all quotes, locators, and contract keys via peer_review_verify.py."}
  ]
}
```
