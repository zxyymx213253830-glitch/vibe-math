# Grounded Academic Manuscript Templates (EN & ZH)

> **Usage**: Select either the English or Chinese IMRaD skeleton below according to `/input/case.json` and `/input/task.md`. Preserve Markdown heading hierarchy (`#`, `##`, `###`), sequential Table/Figure/Equation numbering, and exact citation format so authors can edit directly in Markdown, LaTeX, or Word (via pandoc/docx conversion). Replace every `<...>` slot strictly from `/app/work/materials_index.json`; if a required value is absent from `/input/`, write `[MISSING_IN_SOURCE:<field>]` — **never invent values or citations**.

---

## Template A: English IMRaD Manuscript

```markdown
# <Specific, Source-Grounded Manuscript Title>

**Authors**: <Author list from /input/ or [MISSING_IN_SOURCE:authors]>  
**Affiliation**: <Affiliation from /input/ or [MISSING_IN_SOURCE:affiliation]>  
**Target Venue / Style**: <Venue & citation style from case_brief.json>

## Abstract

<1-2 sentences: specific problem and research gap grounded in /input/.>
<1-2 sentences: exact method, dataset/cohort (n = <N>), and evaluation protocol.>
<2-3 sentences: primary quantitative outcomes with units, uncertainty (± SD / 95% CI), baseline deltas, and statistical significance (p-value) matching Results verbatim.>
<1 sentence: scope-bounded conclusion and key limitation.>

**Keywords**: <keyword 1>; <keyword 2>; <keyword 3>

## 1. Introduction

<Paragraph 1: Domain motivation anchored in verified literature from /input/ (Citation) or [NEEDS_CITATION]. Avoid generic filler openers.>

<Paragraph 2: Specific technical/scientific gap observed in prior work and addressed by the provided materials.>

<Paragraph 3: Explicit, enumerated contributions that align 1-to-1 with Methods and Results:>
- **Contribution 1**: <Methodological/experimental contribution substantiated in Section 2 and Section 3.>
- **Contribution 2**: <Empirical finding or evaluation contribution substantiated in Section 2 and Section 3.>

## 2. Methods

### 2.1 Study Design and Data / Materials
<Describe datasets, cohorts, sample size (n), inclusion/exclusion criteria, or experimental materials strictly from /input/. State [MISSING_IN_SOURCE:<field>] for any unreported detail.>

### 2.2 Model / Protocol and Hyperparameters
<Describe architecture, algorithm, equations (Eq. 1), and exact hyperparameters (learning rate, batch size, epochs, seed, hardware) traceable to /input/ configs or code.>

$$
<Equation grounded in /input/ or omit if none> \tag{1}
$$

### 2.3 Baselines, Evaluation Metrics, and Statistical Analysis
<List every baseline and metric that will appear in Section 3 (Results), plus statistical tests and significance thresholds.>

## 3. Results

### 3.1 Main Quantitative Comparison
<Report exact numbers, units, uncertainty (± SD / CI), computed deltas vs. baseline, and p-values from /input/ tables/logs. Reference Table 1 and Figure 1 explicitly.>

**Table 1.** <Source-grounded table caption with units and sample size n.>

| Method / Condition | Metric 1 (unit) | Metric 2 (unit) | Delta vs. Baseline |
|---|---:|---:|---:|
| <Baseline> | <val ± err> | <val ± err> | — |
| <Proposed> | <val ± err> | <val ± err> | <+delta> |

**Figure 1.** <Caption strictly grounded in /input/ caption/notes, or `[MISSING_IN_SOURCE:figure_1_caption]` if only raw image exists.>

### 3.2 Ablation / Subgroup / Secondary Analyses
<Report secondary experiments or subgroup findings strictly from /input/. Avoid turning correlational trends into causal claims.>

## 4. Discussion

<Interpret verified findings against cited literature from /input/. Address any cross-file discrepancy explicitly tagged with `[CONFLICT_IN_SOURCE]`, trade-offs, and practical implications within observed scope.>

### 4.1 Limitations
- <Concrete limitation 1 grounded in sample size, dataset scope, observational design, or missing ablations.>
- <Concrete limitation 2 covering any `[MISSING_IN_SOURCE:...]` or `[UNVERIFIED]` items.>

## 5. Conclusion

<Concise synthesis of verified contributions and quantitative takeaways matching Abstract and Results verbatim. Do not introduce new metrics or unsupported extrapolations.>

## 6. Declarations

- **Data Availability**: <From /input/ or [MISSING_IN_SOURCE:data_availability]>
- **Code Availability**: <From /input/ or [MISSING_IN_SOURCE:code_availability]>
- **Ethics / IRB Approval**: <From /input/ or [MISSING_IN_SOURCE:ethics_approval]>
- **Competing Interests**: <From /input/ or [MISSING_IN_SOURCE:competing_interests]>
- **Funding**: <From /input/ or [MISSING_IN_SOURCE:funding]>

## References

<Formatted strictly per target citation style using ONLY verified entries from /input/ bibliography. Tag missing metadata fields with [MISSING_IN_SOURCE:doi] or [UNVERIFIED].>
```

---

## Template B: 中文 IMRaD 学术论文稿件模板

```markdown
# <基于原始材料、范围明确的研究标题>

**作者**：<来自 /input/ 或 [MISSING_IN_SOURCE:authors]>  
**单位**：<来自 /input/ 或 [MISSING_IN_SOURCE:affiliation]>  
**目标期刊/引文规范**：<来自 case_brief.json，例如 GB/T 7714-2015>

## 摘要

【目的】<1-2句：基于原始材料与已核文献界定的具体研究问题。>
【方法】<1-2句：研究对象/数据集、样本量（n = <N>）、核心方法与对比基线。>
【结果】<2-3句：与“结果”章节及表格完全一致的核心指标、单位、误差范围、相对基线变化量及显著性检验结果。>
【结论】<1句：严格限定在实证范围内的主要结论与边界。>

**关键词**：<关键词1>；<关键词2>；<关键词3>

## 1 引言

<第一段：问题背景与已有研究脉络，每条文献论断均绑定 /input/ 中的真实文献，缺文献处标 [NEEDS_CITATION]。避免空泛套话开头。>

<第二段：现有方法或证据的具体缺口与本文切入点。>

<第三段：明确列出本文研究目标/核心贡献（须与“方法”和“结果”逐条对应）：>
1. <贡献1：在“方法”与“结果”中均有对应设计与证据支撑。>
2. <贡献2：在“方法”与“结果”中均有对应设计与证据支撑。>

## 2 方法

### 2.1 研究对象与数据来源
<严格依据 /input/ 描述数据集、样本量（n）、纳入排除标准或实验材料；材料未披露项显式标注 [MISSING_IN_SOURCE:<field>]。>

### 2.2 模型设计与实验参数
<描述核心算法、公式（式 1）与全部来自代码/配置文件的超参数（学习率、批大小、轮次、随机种子等）。>

### 2.3 对比基线、评价指标与统计方法
<列明所有将在“结果”章节出现的对比基线、评价指标及统计检验方法。>

## 3 结果

### 3.1 主要实验结果
<准确转写原始数据中的数值、单位、误差范围（± SD / 95% CI）、相对基线增幅及 p 值，并在正文显式引用表 1 与图 1。注意区分相关性与因果性。>

**表 1** <依据原始材料撰写的表题，包含单位与样本量>

| 方法/组别 | 指标1（单位） | 指标2（单位） | 相对基线变化 |
|---|---:|---:|---:|
| <基线> | <数值 ± 误差> | <数值 ± 误差> | — |
| <本文方法> | <数值 ± 误差> | <数值 ± 误差> | <+变化量> |

**图 1** <依据原始图注/说明撰写；若仅提供无说明图片文件则标 [MISSING_IN_SOURCE:figure_1_caption]>

### 3.2 消融实验或亚组分析
<严格转写原始材料中的补充分析结果。>

## 4 讨论

<结合已核文献解释实证发现；对跨文件口径冲突处显式标注 [CONFLICT_IN_SOURCE] 并说明处理依据。>

### 4.1 局限性
- <具体局限1：样本规模、数据分布、观察性设计限制或未覆盖的对照条件。>
- <具体局限2：汇总材料缺口 [MISSING_IN_SOURCE:...] 与待核实项 [UNVERIFIED]。>

## 5 结论

<概括经“结果”章节实证支持的核心结论，与“摘要”保持完全一致，不引入未验证的新数据或过度外推。>

## 6 声明

- **数据可得性**：<来自 /input/ 或 [MISSING_IN_SOURCE:data_availability]>
- **代码可得性**：<来自 /input/ 或 [MISSING_IN_SOURCE:code_availability]>
- **伦理声明**：<来自 /input/ 或 [MISSING_IN_SOURCE:ethics_approval]>
- **利益冲突**：<来自 /input/ 或 [MISSING_IN_SOURCE:competing_interests]>

## 参考文献

<严格依据目标引文格式（如 GB/T 7714-2015）排版，仅收录 /input/ 中可核验条目；缺失字段显式标注 [MISSING_IN_SOURCE:doi] 或 [UNVERIFIED]。>
```

---

## Appendix Block (Recommended in Separate File or Review Appendix)

### Evidence Traceability Table (事实与来源映射表)

| Claim ID | Manuscript Section | Claim / Metric / Citation Summary | Source Locator (`file:line` / `row` / `page`) | Verification Status |
|---|---|---|---|---|
| C001 | Abstract, Results (Table 1) | Primary metric value & baseline delta | `results.csv:row3`, `config.yaml:L12` | `verified` / `derived` |
| C002 | Introduction | Prior literature claim | `refs.bib:L1-L11` (`smith2023`) | `verified` |
| C003 | Methods | Random seed / IRB protocol | `N/A` | `missing_in_source` |

### Author Confirmation Register (人工确认清单)

| Item ID | Category | Location | Issue / Uncertainty | Suggested Author Action |
|---|---|---|---|---|
| HR001 | `missing_in_source` | Methods 2.2 | `[MISSING_IN_SOURCE:random_seed]` | Supply exact random seed used in experiments |
| HR002 | `conflict_in_source` | Results 3.1 | `notes.md:L14` vs `results.csv:row3` | Confirm canonical value before journal submission |
| HR003 | `needs_citation` | Introduction | Background claim lacks source reference | Add verified reference entry |
