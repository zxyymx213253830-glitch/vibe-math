# Reusable Thesis Proposal & Research Plan Templates (开题报告与研究计划书可复用模板)

> These templates enforce the **7 Mandatory Elements** (七要素) and **4 Core Quality Pillars** (`立得住` / `对得上` / `排得开` / `说得清`) with strict source grounding. Never delete honesty markers (`[MISSING_IN_SOURCE:<field>]`, `[SOURCE_CONFLICT:<field>]`, `[TO_BE_CONFIRMED]`, `[PROPOSED_TARGET]`) unless verified evidence is present in `/input/`.

---

## Template A: 中文开题报告 / 课题研究计划书模板

```markdown
# <聚焦、可检验的拟定论文/课题题目>

> **体裁与受众**: <学位论文开题报告 / 课题研究计划书>（来源：`SRC-xxx`）
> **研究周期**: <X个月，YYYY-MM 至 YYYY-MM 或 [MISSING_IN_SOURCE:timeline_horizon]>
> **经费与资源条件**: <经费上限 / 算力设备 / 数据条件，或 [MISSING_IN_SOURCE:budget_funding]>
> **前期研究基础状态**: <基于 /input/ 的已核实进展，或 [MISSING_IN_SOURCE:preliminary_progress] — 尚未开展预实验>

## 1. 研究背景与缺口提炼（已知—未知—待验证）

<!-- 禁止使用“随着人工智能飞速发展”等空泛套话，直接从输入材料与核心文献切入具体问题。 -->

| 缺口编号 | 已知结论（Known） | 关键未知（Unknown） | 待验证假设（To-Be-Verified） | 依据来源 / 引用 |
|---|---|---|---|---|
| G1 | <来自输入文献的确定结论> [1] | <现有方法在何种条件/机制下失效> | <拟检验的核心机制或因果关系> | `file:L10-L25`, [1] |
| G2 | ... | ... | ... | `file:p3`, [2] |

## 2. 问题定义、关键科学问题与研究目标

### 2.1 研究问题（1–3 个具体、可证伪问题）
- **RQ1（对应 G1）**: <具体研究问题>
  - **可证伪假设**: <若指标/现象未满足 X，则原假设被证伪>
- **RQ2（对应 G2）**: <具体研究问题>
  - **可证伪假设**: ...

### 2.2 关键科学/技术问题（Key Scientific Problems）
1. **KP1**: <制约 RQ1 的核心理论或方法瓶颈>
2. **KP2**: <制约 RQ2 的关键工程或泛化瓶颈>

### 2.3 可考核研究目标与判断标准
| 目标编号 | 对应 RQ | 考核指标 | 目标阈值及依据 | 样本 / 数据集 | 对照基线 | 考核时点 |
|---|---|---|---|---|---|---|
| OBJ1 | RQ1 | <如 Macro-F1 / RMSE> | <阈值 [PROPOSED_TARGET] 或来源依据> | <数据集及规模> | <Baseline A, B> [1,2] | M8 (P2) |
| OBJ2 | RQ2 | ... | ... | ... | ... | M16 (P3) |

### 2.4 创新点与明确边界（Non-Goals）
- **拟探索创新点**: <限定场景下的方法/机制改进，避免无依据“国内外首次/唯一”夸大>
- **明确边界与非目标**: <不涵盖的场景、数据类型、算力上限或外部有效性的限制>

## 3. 研究内容与章节安排

- **第 2 章（CH1，服务 RQ1 / OBJ1）**: <研究内容与产出物>
- **第 3 章（CH2，服务 RQ2 / OBJ2）**: <研究内容与产出物>

## 4. 技术路线、验证设计与闭环对齐矩阵

### 4.1 技术路线依赖图（由 `proposal_structure_audit.py` 校验）
```mermaid
flowchart LR
    S1["S1: 数据治理与基线复现 (M1-M4)"] --> S2["S2: 核心模型构建 (M5-M10)"]
    S1 --> S3["S3: 鲁棒性与消融验证 (M7-M12)"]
    S2 --> S4["S4: 系统集成与论文撰写 (M13-M18)"]
    S3 --> S4
```

### 4.2 闭环对齐矩阵（Gap -> RQ -> Objective -> Chapter -> Step -> Validation -> Phase -> Outcome）
<!-- 直接粘贴 proposal_audit.json["generated_artifacts"]["markdown_traceability_table"] -->

### 4.3 验证方案（指标、样本、对照与统计检验）
- **数据集与获取状态**: <明确列出已有数据与待审批/待采集数据，来源定位>
- **对比基线与消融实验**: <逐项对应 RQ 与引用文献>
- **算力与实验条件**: <来源定位或 [MISSING_IN_SOURCE:equipment_and_compute]>

## 5. 阶段计划、关键路径与资源/经费匹配

- **关键路径（Critical Path）**: `S1 -> S2 -> S4`（总计 X 个月，严格落在 Y 个月周期内）
- **可并行分支（Parallel Tracks）**: `S2` 与 `S3`（重叠窗口 M7–M10）

| 阶段 | 月份范围 | 包含步骤 | 阶段交付物 | 里程碑验收标准 | 预算分配 |
|---|---|---|---|---|---|
| P1 | M1–M4 | S1 | 数据清洗脚本、基线复现报告 | 基线复现误差 <= 1% | <金额或 [MISSING_IN_SOURCE:budget_funding]> |

## 6. 风险识别与备选方案（四类全覆盖）

| 风险编号 | 风险类别 | 风险描述 | 触发信号（Trigger） | 影响范围 | 备选方案（Fallback） | 决策时点 |
|---|---|---|---|---|---|---|
| R1 | 数据获取 (`data_acquisition`) | ... | <可观测阈值/延期天数> | RQ1 / P1 | <公开替代集或合成方案> | M4 |
| R2 | 方法可行性 (`method_feasibility`) | ... | <性能低于基线 X%> | RQ2 / P2 | <降维/替代架构> | M9 |
| R3 | 进度风险 (`schedule_progress`) | ... | <关键路径延迟 > 3 周> | P2–P3 | <裁剪次要消融、并行推进> | M12 |
| R4 | 伦理与合规 (`ethics_compliance`) | ... | <IRB 补正意见/脱敏未过> | 数据使用 | <全匿名化/仅用已授权公开集> | M3 |

## 7. 预期成果与考核方式

| 成果编号 | 对应 RQ/OBJ | 成果类型 | 数量与说明 | 考核/验收方式 |
|---|---|---|---|---|
| OUT1 | RQ1, OBJ1 | 学术论文/学位论文章节 | 拟投稿核心期刊/会议 1 篇 [PROPOSED_TARGET] | 审稿意见或开题中期评审通过 |
| OUT2 | RQ2, OBJ2 | 开源代码与可复现基准 | 含数据脚本、种子与复现文档 | 独立环境按 README 完整复跑 |

## 8. 开题答辩高频质询与应答准备（Defense Q&A Prep）
1. **Q1（选题聚焦与创新边界）**: <评审可能质疑的点> -> **应答要点**: <基于已知缺口与非目标边界回应>
2. **Q2（可行性与进度缓冲）**: <评审可能质疑周期/数据风险> -> **应答要点**: <指向关键路径与 R1–R4 决策时点>

## 9. 事实来源映射、材料缺口与修改记录
### 9.1 事实与来源定位表
| 声明/约束项 | 取值或摘要 | 输入来源定位 | 状态 |
|---|---|---|---|
| 研究周期 | 24 个月 | `guideline.md:L12` (`SRC-002`) | 已核实 |

### 9.2 材料缺失、冲突与待人工确认清单
- **材料缺失（missing_material）**: `[MISSING_IN_SOURCE:<field>]` ...
- **无法判断/来源冲突（undeterminable）**: `[SOURCE_CONFLICT:<field>]` / `[TO_BE_CONFIRMED]` ...
- **运行与解析异常（execution_failure）**: <无 / 或具体不可读页定位>

## 10. 参考文献
[1] <严格来自 /input/ literature_pool，严禁编造>
```

---

## Template B: English PhD / Research Proposal Template

```markdown
# <Scoped, Testable Research Proposal Title>

> **Program & Horizon**: <Degree/Grant Program, N Months, or [MISSING_IN_SOURCE:timeline_horizon]>
> **Resources & Budget**: <Available Datasets/Compute/Funding, or [MISSING_IN_SOURCE:budget_funding]>
> **Preliminary Work Status**: <Verified pilot findings from /input/, or [MISSING_IN_SOURCE:preliminary_progress]>

## 1. Research Background & Known–Unknown–To-Be-Verified Gap Synthesis
| Gap ID | Known (Grounded) | Unknown (Specific Limitation) | To-Be-Verified Hypothesis | Source / Citation |
|---|---|---|---|---|
| G1 | ... | ... | ... | `notes.md:L5-L18`, (Author, 2024) |

## 2. Problem Definition, Research Questions & Measurable Objectives
- **RQ1 (from G1)**: ... (*Falsification criterion*: ...)
- **Key Scientific / Technical Problems**: KP1, KP2
- **Objectives Table**: Objective ID | Linked RQ | Metric | Target Threshold & Basis | Dataset/Sample | Baseline/Control | Timepoint
- **Scope & Innovation Boundaries (Explicit Non-Goals)**: ...

## 3. Research Contents & Chapter Structure
- **Chapter 2 (CH1 -> RQ1, OBJ1)**: ...

## 4. Technical Route, Validation Protocol & Closed-Loop Traceability Matrix
- Mermaid DAG (`flowchart LR`) showing inputs, outputs, and dependencies.
- Closed-Loop Traceability Table (`Gap -> RQ -> Objective -> Chapter -> Tech Step -> Validation -> Phase -> Outcome`).
- Validation Protocol (Datasets, Baselines, Metrics, Statistical Tests, Compute Allocation).

## 5. Phased Schedule, Critical Path, Parallel Tracks & Resource Fit
- Critical Path & Parallel Tracks (verified by `proposal_structure_audit.py`).
- Milestone Table: Phase | Months | Steps | Deliverables | Acceptance Criteria | Budget Allocation.

## 6. Four-Category Risk Register & Contingency Plan
- Must cover `data_acquisition`, `method_feasibility`, `schedule_progress`, and `ethics_compliance`, each with **Trigger Signal**, **Impact Scope**, **Fallback Plan**, and **Decision Gate (Month)**.

## 7. Expected Outcomes & Assessment Criteria
- Outcome ID | Linked RQ/OBJ | Deliverable Type | Verification / Assessment Criteria.

## 8. Defense Committee Q&A Preparation Sheet
- 3–5 concrete anticipated defense questions paired with evidence-backed responses.

## 9. Source Traceability, Uncertainty Boundaries & Change Log
- Categorized explicitly into `missing_material`, `undeterminable`, and `execution_failure`.

## 10. References
- Strictly grounded in `/input/` `literature_pool` (zero fabricated entries).
```

---

## Template C: Minimal `proposal_plan.json` Schema (Input for Script 2)

```json
{
  "title": "Scoped Proposal Title",
  "background_text": "Grounded opening sentence citing verified gap without cliché boilerplate.",
  "horizon_months": 24,
  "budget_cap": 200000,
  "background_and_gaps": [
    {"gap_id": "G1", "known": "...", "unknown": "...", "to_be_verified": "...", "source_refs": ["notes.md:L1-L20"]}
  ],
  "research_questions": [
    {"rq_id": "RQ1", "statement": "...", "falsifiable_hypothesis": "...", "linked_gap_ids": ["G1"]}
  ],
  "key_scientific_problems": [
    {"id": "KP1", "statement": "...", "linked_rq_ids": ["RQ1"]}
  ],
  "innovation_boundaries": {
    "claimed_contributions": ["..."],
    "explicit_non_goals_or_limits": ["..."]
  },
  "objectives": [
    {
      "obj_id": "OBJ1", "statement": "...", "linked_rq_ids": ["RQ1"],
      "metric": "Macro-F1", "target_threshold": ">= 0.85 [PROPOSED_TARGET]",
      "sample_or_dataset": "PublicBench-A (n=1200)", "baseline_or_control": "Baseline-2023 [1]",
      "timepoint": "M12"
    }
  ],
  "research_contents": [
    {"ch_id": "CH1", "title": "...", "linked_rq_ids": ["RQ1"], "linked_obj_ids": ["OBJ1"], "deliverable": "Chapter 2"}
  ],
  "technical_route": [
    {
      "step_id": "S1", "name": "Data Curation & Baseline", "linked_rq_ids": ["RQ1"], "linked_ch_ids": ["CH1"],
      "inputs": ["Raw corpus"], "outputs": ["Clean benchmark"], "depends_on": [],
      "resources_required": ["2x RTX 4090"],
      "validation": {"metrics": ["Macro-F1"], "baselines": ["Baseline-2023"], "datasets": ["PublicBench-A"]}
    }
  ],
  "schedule_milestones": [
    {
      "phase_id": "P1", "name": "Phase 1", "start_month": 1, "end_month": 12,
      "step_ids": ["S1"], "deliverables": ["Baseline report"],
      "acceptance_criteria": "Reproduces baseline within 1%", "budget_allocation": 100000
    }
  ],
  "risks": [
    {"risk_id": "R1", "category": "data_acquisition", "description": "...", "trigger_signal": "...", "impact_scope": "...", "fallback_plan": "...", "decision_timepoint": "M4"},
    {"risk_id": "R2", "category": "method_feasibility", "description": "...", "trigger_signal": "...", "impact_scope": "...", "fallback_plan": "...", "decision_timepoint": "M8"},
    {"risk_id": "R3", "category": "schedule_progress", "description": "...", "trigger_signal": "...", "impact_scope": "...", "fallback_plan": "...", "decision_timepoint": "M12"},
    {"risk_id": "R4", "category": "ethics_compliance", "description": "...", "trigger_signal": "...", "impact_scope": "...", "fallback_plan": "...", "decision_timepoint": "M3"}
  ],
  "expected_outcomes": [
    {"out_id": "OUT1", "type": "Paper + Thesis Chapter", "description": "...", "linked_rq_ids": ["RQ1"], "linked_obj_ids": ["OBJ1"], "assessment_criteria": "Peer review / committee sign-off"}
  ]
}
```
