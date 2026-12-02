# Master Thesis / Long Academic Document Governance Template (Bilingual)

Use this reusable template during **Stage 2 (Master Spine Lock)** before drafting or revising multi-chapter manuscripts.

---

## 1. Master Outline & Word Budget Allocation (`立得住`)

| Chapter | Bilingual Title | Core Research Question / Role | Planned Length | Required Evidence Locators (`/input/...`) | Status |
| --- | --- | --- | --- | --- | --- |
| Front | 摘要 / Abstract | Problem, method, headline metrics, conclusion | 500–800 chars / 250–350 words | `[Sync from Ch.1 & Ch.3/4]` | Locked |
| Ch. 1 | 第1章 绪论 / Chapter 1 Introduction | Motivation, problem statement, 3–4 contributions, thesis roadmap | 10%–15% | `...` | Locked |
| Ch. 2 | 第2章 相关工作与理论基础 / Chapter 2 Related Work & Preliminaries | Taxonomy of prior work, unified mathematical notation, gap summary | 15%–20% | `...` | Locked |
| Ch. 3 | 第3章 核心方法与模型设计 / Chapter 3 Methodology | Problem formulation, architecture/algorithm, complexity & assumptions | 25%–30% | `...` | Locked |
| Ch. 4 | 第4章 实验设计与结果分析 / Chapter 4 Experiments & Analysis | Datasets, baselines, main results, ablations, error/sensitivity analysis | 25%–30% | `...` | Locked |
| Ch. 5 | 第5章 总结与展望 / Chapter 5 Conclusion & Future Work | 1-to-1 recap of Ch.1 contributions, explicit limitations, future directions | 8%–10% | `[Sync from Ch.1 & Ch.4]` | Locked |
| Back | 参考文献与附录 / References & Appendices | Grounded bibliography, proofs, supplementary configs | As needed | `references.bib` | Locked |

---

## 2. Unified Symbol & Notation Lock Table (`连得上 — 符号表`)

> **Rule**: Every symbol has **one** canonical meaning across all chapters. Never reuse the same letter/Greek symbol for a different quantity in a later chapter; use a distinct letter or explicit subscript (e.g., $\lambda_{\mathrm{reg}}$ vs $\eta$).

| Symbol | Canonical Meaning (ZH / EN) | Domain / Units | First Defined Chapter & Locator | Forbidden Conflicting Uses |
| --- | --- | --- | --- | --- |
| `$\alpha$` | Weighting coefficient / 权重系数 | $[0, 1]$ | Ch. 2 (`ch2.md:L18`) | Do not reuse as learning rate or significance level |
| `$\lambda$` | Regularization weight / 正则化权重 | $\mathbb{R}_{>0}$ | Ch. 2 (`ch2.md:L24`) | Do not reuse as wavelength or eigenvalue |
| `$N$` | Number of training samples / 训练样本总数 | $\mathbb{Z}_{>0}$ | Ch. 2 (`ch2.md:L30`) | Do not reuse as number of layers ($L$) |

---

## 3. Unified Acronym & Terminology Lock Table (`连得上 — 术语缩写表`)

> **Rule**: Define each acronym upon its **first occurrence in body text** (`Full Term (ACR)` / `中文规范译名（English Term, ACR）`). Reuse the exact Chinese translation and acronym across all subsequent chapters.

| Acronym | Canonical English Term | Canonical Chinese Translation | First Defined Chapter & Locator | Disallowed Drift Variants |
| --- | --- | --- | --- | --- |
| `GNN` | Graph Neural Network | 图神经网络 | Ch. 1 (`ch1.md:L15`) | 图形神经网 / 图网络模型 |
| `SA` | Self-Attention | 自注意力机制 | Ch. 1 (`ch1.md:L22`) | 自我关注 / 自注意模块 |

---

## 4. Abstract <-> Chapter 1 Contributions <-> Body <-> Conclusion Matrix

| ID | Chapter 1 Contribution Statement | Body Chapter & Section | Primary Table / Figure / Eq. | Headline Metric (Verified) | Conclusion Recap Locator |
| --- | --- | --- | --- | --- | --- |
| C1 | `[Contribution 1]` | Sec. 3.2 | Fig. 3.1, Eq. (3.1) | `[Metric / N/A]` | Ch. 5 Sec. 5.1 |
| C2 | `[Contribution 2]` | Sec. 3.3, Sec. 4.2 | Table 4.1 | `[Exact source value]` | Ch. 5 Sec. 5.1 |
| C3 | `[Contribution 3]` | Sec. 4.3 | Table 4.2, Fig. 4.2 | `[Exact source value]` | Ch. 5 Sec. 5.2 |

---

## 5. Chapter Transition (`承上启下`) & Surgical Revision Checklist

### Chapter Transition Checklist (Apply to every Body Chapter Ch. 2..N-1)
- [ ] **Opening Bridge (`承上`)**: First paragraph explicitly connects the previous chapter's gap/output to this chapter's objective.
- [ ] **Internal Signposting**: Lists what each subsection (`X.1`, `X.2`, ...) accomplishes.
- [ ] **Closing Summary (`本章小结` / `Summary`)**: Summarizes key findings/outputs of this chapter and explicitly motivates the next chapter (`启下`).

### Advisor / Reviewer Batch Revision Tracker (`改得动 / 持续修改`)

| Item ID | Reviewer / Advisor Comment | Target Chapter & Locator | Action Taken | Downstream Ripple Chapters Checked | Status |
| --- | --- | --- | --- | --- | --- |
| R1 | `[Exact comment]` | `ch3_method.md:L42-L58` | `[Surgical edit summary]` | `ch1_intro.md`, `ch4_exp.md` | Resolved / `[TO_BE_CONFIRMED_BY_AUTHOR]` |
