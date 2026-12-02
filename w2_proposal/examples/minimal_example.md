# Minimal End-to-End Example (`[ILLUSTRATIVE EXAMPLE — NOT A FORMAL BENCHMARK CASE]`)

> **Disclaimer**: Everything in this document is a synthetic, minimal illustrative walkthrough demonstrating the interface, CLI invocations, and output schemas of the `w2_proposal` Skill. It is **not** a formal evaluation case or pre-baked benchmark output.

---

## 1. Illustrative Input Directory (`/input/`)

Suppose `/input/` contains four files:
- `/input/case.json`:
```json
{
  "case_id": "demo-proposal-001",
  "genre": "master_thesis_proposal",
  "language": "zh",
  "output_contract": {
    "required_fields": [
      "case_id",
      "proposal_title",
      "deliverable_path",
      "traceability_summary",
      "status",
      "sources",
      "uncertainty",
      "change_records"
    ]
  }
}
```
- `/input/task.md`: Requests a 24-month Master's thesis opening report (硕士学位论文开题报告) in Markdown covering all 7 elements, grounded in `guideline.md` and `refs.bib`, without fabricating pilot results.
- `/input/guideline.md`: States degree = 硕士学位论文, horizon = 24个月, compute = 实验室现有 2×RTX 4090 GPU, dataset = 公开电池退化数据集 NASA PCoE（n=34 电芯）, notes NO preliminary experiments conducted yet, and omits budget & IRB details.
- `/input/refs.bib`: Contains two BibTeX entries (`severson2019battery`, `zhang2023pinn`).

---

## 2. Exact 4-Stage CLI Workflow

### Stage 1 — Deterministic Intake & Constraint Indexing
```bash
python3 /skills/weekly-skill/scripts/proposal_intake_extract.py \
  --input-dir /input \
  --work-dir /app/work
```
**Illustrative stdout**:
```text
[OK] proposal_intake_extract | case_id=demo-proposal-001 | files=4 | refs=2 | missing=4 | conflicts=0
  index -> /app/work/proposal_index.json
  brief -> /app/work/case_brief.json
```
Key surfaced facts in `/app/work/case_brief.json`:
- `horizon_months`: `24.0`
- `has_preliminary_progress`: `false`
- `missing_in_source_tags`: `["[MISSING_IN_SOURCE:budget_funding]", "[MISSING_IN_SOURCE:personnel_and_roles]", "[MISSING_IN_SOURCE:preliminary_progress]", "[MISSING_IN_SOURCE:ethics_compliance]"]`

### Stage 2 — Structural Blueprint Audit & Early Harbor Checkpoint
Author `/app/work/proposal_plan.json` (following `resources/proposal_templates.md` Template C) and run:
```bash
python3 /skills/weekly-skill/scripts/proposal_structure_audit.py \
  --index /app/work/proposal_index.json \
  --plan /app/work/proposal_plan.json \
  --case-json /input/case.json \
  --rubric /skills/weekly-skill/resources/proposal_defense_rubric.json \
  --out /app/work/proposal_audit.json \
  --init-checkpoint /app/output/result.json \
  --strict
```
**Illustrative stdout**:
```text
  checkpoint -> /app/output/result.json
[PASS] proposal_structure_audit | errors=0 | warnings=0 | closed_loop=1.00 | critical_path=S1->S2->S3
```
This guarantees:
1. Closed-loop traceability ratio = `1.00` across all RQs.
2. Schedule fits strictly inside 24 months with valid DAG chronology.
3. All 4 risk categories (`data_acquisition`, `method_feasibility`, `schedule_progress`, `ethics_compliance`) have triggers, impacts, fallbacks, and in-horizon decision gates.
4. An honest partial checkpoint already exists at `/app/output/result.json`.

### Stage 3 — Draft Editable Proposal & Finalize `/app/output/result.json`
Write `/app/output/proposal.md` using `proposal_audit.json["generated_artifacts"]` (verified traceability table, Mermaid route diagram, schedule table) and strictly citing only `[1]` (`severson2019battery`) and `[2]` (`zhang2023pinn`), while explicitly disclosing `[MISSING_IN_SOURCE:preliminary_progress]`, `[MISSING_IN_SOURCE:budget_funding]`, `[MISSING_IN_SOURCE:personnel_and_roles]`, and `[MISSING_IN_SOURCE:ethics_compliance]`.

### Stage 4 — Strict Grounding, Anti-Fabrication & Contract Verification
```bash
python3 /skills/weekly-skill/scripts/proposal_grounding_verify.py \
  --index /app/work/proposal_index.json \
  --audit /app/work/proposal_audit.json \
  --draft /app/output/proposal.md \
  --result-json /app/output/result.json \
  --case-json /input/case.json \
  --out /app/work/grounding_report.json \
  --strict
```
**Illustrative stdout**:
```text
[PASS] proposal_grounding_verify | errors=0 | warnings=0 | cit_rate=1.00 (4/4) | loc_rate=1.00 | miss_disclosed=1.00
```

---

## 3. Illustrative Final `/app/output/result.json` Excerpt

```json
{
  "case_id": "demo-proposal-001",
  "proposal_title": "基于物理约束神经网络的锂离子电池跨工况早期寿命预测方法研究",
  "deliverable_path": "/app/output/proposal.md",
  "traceability_summary": {
    "closed_loop_coverage_ratio": 1.0,
    "horizon_months": 24,
    "critical_path": ["S1", "S2", "S3"],
    "citation_grounding_rate": 1.0
  },
  "status": "completed",
  "sources": [
    {"source_id": "SRC-001", "file": "case.json", "status": "ok"},
    {"source_id": "SRC-002", "file": "guideline.md", "status": "ok"},
    {"source_id": "SRC-003", "file": "refs.bib", "status": "ok"},
    {"source_id": "SRC-004", "file": "task.md", "status": "ok"}
  ],
  "uncertainty": {
    "missing_material": [
      "[MISSING_IN_SOURCE:budget_funding]",
      "[MISSING_IN_SOURCE:personnel_and_roles]",
      "[MISSING_IN_SOURCE:preliminary_progress]",
      "[MISSING_IN_SOURCE:ethics_compliance]"
    ],
    "undeterminable": [
      "[TO_BE_CONFIRMED] Target RMSE threshold (<= 8% cycle error) is proposed pending advisor sign-off."
    ],
    "execution_failure": []
  },
  "change_records": [
    {
      "stage": "stage4_verified",
      "action": "Passed proposal_structure_audit.py and proposal_grounding_verify.py in --strict mode with 0 errors."
    }
  ]
}
```
