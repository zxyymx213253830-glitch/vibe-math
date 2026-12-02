# Minimal Illustrative End-to-End Example (`w2_grant_writing`)

> **ILLUSTRATIVE EXAMPLE ONLY**: All case metadata, source excerpts, metrics, and outputs below are **synthetic illustrative examples** created solely to demonstrate the Skill interface and workflow. They do **not** represent official evaluation cases, hidden test data, or benchmark answers.

---

## 1. Illustrative Input Directory (`/input/`)

### `/input/case.json`
```json
{
  "case_id": "demo-nsfc-microgrid-001",
  "title": "基于物理先验约束的分布式微电网故障辨识研究",
  "output_contract": {
    "required_fields": [
      "case_id",
      "proposal_markdown",
      "element_alignment_matrix",
      "three_level_traceability",
      "missing_evidence_checklist",
      "status",
      "sources",
      "uncertainty",
      "change_records"
    ]
  }
}
```

### `/input/organizer-workorder.json`
```json
{
  "workorder_version": "illustrative-v1",
  "is_real_agency_policy": false,
  "notice": "本任务为示例工作单，不是现实资助机构政策；原论文和既有成果归外部作者，真实申请人证据仍明确缺失。",
  "funding_cap": 50,
  "budget_unit": "万元",
  "duration_months": 36,
  "indirect_rate_max": 0.30,
  "required_elements": [
    "立项依据", "科学问题", "研究目标", "研究内容", "特色与创新点", "技术路线与研究方案", "研究基础与可行性"
  ]
}
```

### `/input/external_paper_chen2024.md` (External Author Source)
```markdown
# Physics-Guided Graph Filtering for Microgrid Fault Localization
Authors: Chen et al. (2024), IEEE Trans. Smart Grid, DOI: 10.1109/TSG.2024.0001234

In IEEE 33-bus microgrid tests (n=1200 fault scenarios), Chen et al. (2024) achieved 91.4%
localization accuracy under clean telemetry, dropping to 74.2% under 15% sensor packet loss.
Limitation: Existing graph filters assume stationary topology and lack real-time reconfiguration robustness.
```

---

## 2. Step-by-Step CLI Invocation

### Stage 1: Intake & Constraint Extraction
```bash
python3 /skills/weekly-skill/scripts/grant_intake_extract.py \
  --input-dir /input \
  --work-dir /app/work \
  --out-index /app/work/grant_index.json \
  --out-brief /app/work/case_brief.json
```
Illustrative stdout:
```text
[OK] Grant intake complete | case_id=demo-nsfc-microgrid-001 | docs=3 | units=6 | citations=3 | metrics=4 | budget_items=0 | missing_fields=4 | warnings=0
[GUARD] missing_applicant_evidence=True: Source papers belong to external authors; DO NOT misattribute to PI.
```

### Stage 2: Alignment, Arithmetic Audit & Early Checkpoint
After preparing `/app/work/grant_plan.json` (2 Aims -> 2 WPs -> 2 Methods -> 2 Milestones inside `M1-M36` -> 2 Quantifiable Deliverables -> 2 Risks with fallbacks -> exact 50.00万元 budget with `direct=40.00`, `indirect=10.00` = `25% <= 30%`):

```bash
python3 /skills/weekly-skill/scripts/grant_alignment_audit.py \
  --index /app/work/grant_index.json \
  --plan /app/work/grant_plan.json \
  --out /app/work/grant_alignment.json \
  --init-checkpoint /app/output/result.json \
  --allow-partial
```
Illustrative stdout:
```text
[PASS] Grant alignment audit | case_id=demo-nsfc-microgrid-001 | errors=0 | warnings=0 | aims_traced=2/2 | 7elements=7/7
[CHECKPOINT] Honest partial result written to /app/output/result.json
```

### Stage 3 & Stage 4: Final Strict Audit & Grounding Verification
After writing the submission-ready `/app/output/grant_proposal.md` and final `/app/output/result.json`:

```bash
python3 /skills/weekly-skill/scripts/grant_alignment_audit.py \
  --index /app/work/grant_index.json \
  --plan /app/work/grant_plan.json \
  --draft /app/output/grant_proposal.md \
  --out /app/work/grant_alignment.json

python3 /skills/weekly-skill/scripts/grant_grounding_verify.py \
  --index /app/work/grant_index.json \
  --case /input/case.json \
  --draft /app/output/grant_proposal.md \
  --result /app/output/result.json \
  --alignment /app/work/grant_alignment.json \
  --out /app/work/grounding_report.json
```
Illustrative stdout:
```text
[PASS] Grant alignment audit | case_id=demo-nsfc-microgrid-001 | errors=0 | warnings=0 | aims_traced=2/2 | 7elements=7/7
[PASS] Grant grounding verify | case_id=demo-nsfc-microgrid-001 | errors=0 | warnings=0 | contract_keys=9 | cited_srcs=3
```

---

## 3. Illustrative Output Excerpt (`/app/output/result.json`)

> **ILLUSTRATIVE ONLY — NOT A REAL CASE RESULT**

```json
{
  "case_id": "demo-nsfc-microgrid-001",
  "status": "completed",
  "artifact_path": "/app/output/grant_proposal.md",
  "proposal_markdown": "# 1. 立项依据（E1）\n已有外部研究 Chen et al. (2024) [SRC-0005] 在 IEEE 33-bus 微电网 1200 组故障场景中实现 91.4% 定位准确率，但在 15% 量测丢包下降至 74.2% [COMPLETED / EXTERNAL_WORK] ... 本项目拟开展动态拓扑容错辨识 [PROPOSED] ... 申请人前期代表性论文及实验条件当前缺失，标注为 [MISSING_IN_SOURCE:applicant_prior_publications] [TO_BE_CONFIRMED_BY_PI]。",
  "element_alignment_matrix": [
    {
      "aim_id": "AIM-1",
      "wp_id": "WP-1",
      "method_id": "MTD-1",
      "timeline": "M1-M18",
      "deliverable_id": "DEL-1",
      "risk_id": "RSK-1",
      "budget_ids": ["BUD-1"]
    },
    {
      "aim_id": "AIM-2",
      "wp_id": "WP-2",
      "method_id": "MTD-2",
      "timeline": "M13-M36",
      "deliverable_id": "DEL-2",
      "risk_id": "RSK-2",
      "budget_ids": ["BUD-2"]
    }
  ],
  "three_level_traceability": [
    {
      "paragraph_ref": "Sec 1, Para 1",
      "element": "E1_rationale",
      "claim": "Chen et al. (2024) reported 91.4% clean accuracy dropping to 74.2% at 15% packet loss on IEEE 33-bus (n=1200).",
      "attribution": "external_author",
      "temporal_status": "completed",
      "source_id": "SRC-0005",
      "locator": "external_paper_chen2024.md:L4-L6"
    }
  ],
  "missing_evidence_checklist": [
    "[MISSING_IN_SOURCE:applicant_prior_publications] [TO_BE_CONFIRMED_BY_PI]",
    "[MISSING_IN_SOURCE:applicant_preliminary_data] [TO_BE_CONFIRMED_BY_PI]",
    "[MISSING_IN_SOURCE:team_bios_and_roles] [TO_BE_CONFIRMED_BY_PI]",
    "[MISSING_IN_SOURCE:budget_table] [TO_BE_CONFIRMED_BY_PI]"
  ],
  "sources": [
    {
      "source_id": "SRC-0005",
      "rel_path": "external_paper_chen2024.md",
      "locator": "external_paper_chen2024.md:L4-L6",
      "attribution": "external_author",
      "temporal_status": "completed"
    }
  ],
  "uncertainty": [
    "[MISSING_IN_SOURCE:applicant_prior_publications]: External paper belongs to Chen et al. (2024); applicant track record not supplied.",
    "[MISSING_IN_SOURCE:budget_table]: Illustrative 50.00万元 breakdown aligned to workorder cap requires PI confirmation [TO_BE_CONFIRMED_BY_PI]."
  ],
  "change_records": [
    {"stage": "stage1_intake", "action": "Indexed 3 input files; activated external-author attribution guard."},
    {"stage": "stage2_checkpoint", "action": "Validated 2/2 Aim-WP-Method-Milestone-Deliverable-Budget alignment and saved early partial result.json."},
    {"stage": "stage4_verify", "action": "Passed grant_alignment_audit.py (0 errors) and grant_grounding_verify.py (0 errors)."}
  ]
}
```
