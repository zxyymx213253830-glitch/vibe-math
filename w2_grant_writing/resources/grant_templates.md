# Reusable Grant Proposal Templates & Alignment Matrices

> Usage note: Select the skeleton matching the language and venue specified by `/input/task.md`, `/input/case.json`, and `/input/organizer-workorder.json`. Never invent funding-agency statutory rules when the input is an organizer workorder rather than a real agency call. Always preserve `[SRC-xxxx]` source locators, separate `[COMPLETED]` vs `[PROPOSED]` work, separate external authors from verified applicant evidence, and explicitly tag missing evidence with `[MISSING_IN_SOURCE:<field>]` / `[TO_BE_CONFIRMED_BY_PI]`.

---

## Template A: NSFC / Chinese Academic Grant Skeleton (中文基金申请书七要素标准结构)

### 1. 立项依据与研究意义（E1：立得住）
- **领域现状与已有进展（外部文献/已有证据）**：按逻辑梳理代表性已有工作，每条论断附来源编号（如 `[SRC-0001]`），明确标注外部作者与已完成事实 `[COMPLETED / EXTERNAL_WORK]`。
- **关键科学/技术瓶颈**：从上述文献与实测数据中提炼尚未解决的核心机理或方法缺口（避免堆叠空泛政策口号）。
- **切入点与当下必要性**：说明为何当前数据、方法或观测条件使该问题可被攻克，以及本申请拟开展工作的针对性 `[PROPOSED]`。
- *(若存在申请人前期观察则仅引用 `/input/` 明确归属申请人的材料；若无，明确写明 `[MISSING_IN_SOURCE:applicant_preliminary_observations]` `[TO_BE_CONFIRMED_BY_PI]`。)*

### 2. 拟解决的关键科学问题与核心假设（E2）
- **科学问题 SQ-1**：可回答、有边界的机制/方法问题（对应 `AIM-1`）。
- **科学问题 SQ-2**：可分解、可检验的科学问题（对应 `AIM-2`）。
- **核心科学假设**：明确可证伪的假设条件与检验判据 `[PROPOSED]`。

### 3. 研究目标（E3：对得上）
- **AIM-1**：[清晰、可考核的具体目标，锚定 SQ-1] `[PROPOSED]`
- **AIM-2**：[清晰、可考核的具体目标，锚定 SQ-2] `[PROPOSED]`
- **AIM-3**：[清晰、可考核的具体目标，锚定 SQ-3] `[PROPOSED]`

### 4. 研究内容（E4：与目标逐条对应）
- **WP-1（对应 AIM-1）**：具体任务分解、输入数据/对象边界、输出产物。
- **WP-2（对应 AIM-2）**：具体任务分解、输入数据/对象边界、输出产物。
- **WP-3（对应 AIM-3）**：具体任务分解、输入数据/对象边界、输出产物。

### 5. 项目的特色与创新之处（E5：说得准）
> 严禁使用“首次”“国际领先”“填补空白”“颠覆性”等不可核验修饰；必须与具体已有文献逐点对照。
- **创新点 1（对比 `[SRC-xxxx]`）**：已有工作做到哪一步 -> 本方案具体差异（新在哪里） -> 关键难点（为什么难） -> 解决依据（凭什么做得成）。
- **创新点 2（对比 `[SRC-yyyy]`）**：同上。

### 6. 技术路线、研究方案、年度计划与风险预案（E6）
- **分内容技术路线**：
  - `WP-1 -> M-1`：输入 -> 方法步骤 -> 验证实验/对照基线 -> 量化考核指标（`DEL-1`）。
  - `WP-2 -> M-2`：输入 -> 方法步骤 -> 验证实验/对照基线 -> 量化考核指标（`DEL-2`）。
  - `WP-3 -> M-3`：输入 -> 方法步骤 -> 验证实验/对照基线 -> 量化考核指标（`DEL-3`）。
- **年度研究计划与里程碑（必须在项目周期 `1..T` 月内）**：见下方对照表。
- **关键风险识别与备选方案（Risk & Contingency）**：见下方风险预案表。

### 7. 研究基础、工作条件、可行性与经费预算（E7：查得到）
- **理论与方法可行性**：基于 `/input/` 已有外部文献 `[EXTERNAL_WORK]` 与明确验证路径论证，不虚构未开展实验。
- **研究基础与工作条件（能力—证据—与本研究关系）**：
  - 仅列 `/input/` 中确有归属证据的申请人成果、平台与分工；
  - 若输入仅含外部作者论文而无真实申请人材料，**严禁将外部论文归为申请人前期工作**，必须显式保留 `[MISSING_IN_SOURCE:applicant_prior_publications]`、`[MISSING_IN_SOURCE:team_bios]`、`[MISSING_IN_SOURCE:institutional_platform]` 及 `[TO_BE_CONFIRMED_BY_PI]`。
- **伦理、生物安全与数据合规**：引用 `/input/` 已有声明，缺失编号标注 `[MISSING_IN_SOURCE:ethics_approval]`。
- **经费预算说明（如任务要求）**：仅基于输入预算表或显式标注 `[MISSING_IN_SOURCE:budget_table]`，确保分项之和 = 小计、小计之和 = 总计且 <= 资助上限。

---

## Template B: NIH / NSF / Horizon-Style English Grant Skeleton

### 1. Specific Aims & Core Hypotheses (E2, E3)
- **Context & Critical Barrier (E1)**: Concise synthesis of verified state-of-the-art `[COMPLETED / EXTERNAL_WORK]` (`[SRC-xxxx]`) and the exact unresolved gap.
- **Central Hypothesis**: Falsifiable, bounded statement grounded in cited observations `[PROPOSED]`.
- **Specific Aims**:
  - **AIM-1**: [Bounded, testable objective tied to SQ-1 / WP-1] `[PROPOSED]`
  - **AIM-2**: [Bounded, testable objective tied to SQ-2 / WP-2] `[PROPOSED]`
  - **AIM-3**: [Bounded, testable objective tied to SQ-3 / WP-3] `[PROPOSED]`

### 2. Significance & Background (E1)
- Grounded literature synthesis with exact locators (`[SRC-xxxx]`), explicitly distinguishing external prior findings from proposed research. Zero policy clichés.

### 3. Innovation (E5)
- Point-by-point technical comparison against named baseline works from `/input/` (`[SRC-xxxx]`): specific methodological/conceptual delta, technical bottleneck overcome, and verifiable feasibility basis. Zero unverifiable superlatives.

### 4. Research Strategy / Approach (E4, E6)
- Organized strictly by Work Package (`WP-1` for `AIM-1`, `WP-2` for `AIM-2`, ...):
  - Rationale & Inputs
  - Experimental / Computational Design & Baselines
  - Quantifiable Milestones & Success Criteria (`MS-k`, `DEL-k`, within `[M1..MT]`)
  - Potential Pitfalls & Alternative Approaches (Risk & Contingency Table)

### 5. Research Foundation, Environment, Ethics & Budget Justification (E7)
- **Verified Preliminary / Applicant Evidence**: Only items explicitly attributed to the applicant/PI in `/input/`; otherwise explicitly state `[MISSING_IN_SOURCE:applicant_preliminary_data]` / `[TO_BE_CONFIRMED_BY_PI]` and never misattribute external authors' results.
- **Human Subjects / Vertebrate Animals / Biosafety / Data Governance**: Grounded in `/input/` or tagged `[MISSING_IN_SOURCE:irb_iacuc_protocol]`.
- **Budget & Personnel Justification**: Category-by-category link to WPs, exact arithmetic reconciliation against cap and indirect-cost rate, and person-month caps.

---

## Reusable Matrix 1: Aim -> Content -> Method -> Milestone -> Deliverable -> Budget Traceability Matrix

| Aim ID | Scientific Question | Work Package (WP) | Method / Route ID | Timeline (Months) | Quantifiable Deliverable / KPI | Linked Budget Item(s) | Risk / Fallback ID | Evidence Anchor(s) |
|---|---|---|---|---|---|---|---|---|
| `AIM-1` | `SQ-1` | `WP-1` | `MTD-1` | `M1-M12` | `DEL-1`: [Metric / Artifact] | `BUD-1` (or `[MISSING_IN_SOURCE:budget]`) | `RSK-1` | `[SRC-0001]` |
| `AIM-2` | `SQ-2` | `WP-2` | `MTD-2` | `M7-M24` | `DEL-2`: [Metric / Artifact] | `BUD-2` | `RSK-2` | `[SRC-0002]` |

## Reusable Matrix 2: Risk & Contingency Table (风险识别与备选方案)

| Risk ID | Linked Aim / WP | Failure Mode / Technical Bottleneck | Early Warning Trigger | Concrete Fallback / Contingency Protocol |
|---|---|---|---|---|
| `RSK-1` | `AIM-1 / WP-1` | [Specific technical or data failure mode] | [Observable checkpoint failure at Month X] | [Concrete alternative method, dataset, or parameter regime] |

## Reusable Matrix 3: Three-Level Traceability Table (段落—要素—证据三级对应表)

| Paragraph / Section Ref | Grant Element (`E1..E7` / `AIM` / `WP`) | Claim Summary | Attribution (`external_author` / `applicant_verified` / `call_requirement` / `proposed_design`) | Temporal Status (`completed` / `proposed` / `missing_to_confirm`) | Source ID & Exact Locator |
|---|---|---|---|---|---|
| `Sec 1, Para 1` | `E1_rationale` | [Exact verifiable claim] | `external_author` | `completed` | `SRC-0001 (paper.pdf:p2)` |
| `Sec 7, Para 2` | `E7_foundation` | Applicant prior publications not supplied | `missing_in_source` | `missing_to_confirm` | `[MISSING_IN_SOURCE:applicant_prior_publications]` |

## Reusable Matrix 4: Research Foundation Evidence Chain (能力—证据—与本研究关系)

| Required Capability (Linked WP) | Evidence Source & Attribution | Status (`completed` / `missing_in_source`) | Direct Relevance to Proposed Work | PI Confirmation Needed |
|---|---|---|---|---|
| [Capability needed for WP-1] | `SRC-xxxx` or `[MISSING_IN_SOURCE:...]` | `missing_in_source` | [How this capability de-risks WP-1] | `[TO_BE_CONFIRMED_BY_PI]` |
