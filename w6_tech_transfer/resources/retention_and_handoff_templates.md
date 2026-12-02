# Reusable Translational Writing Templates & Checklists

This resource provides copy-ready formats for **Content Retention Triage**, **Locked Terminology & Acronym Control**, **Paragraph-Level Source-to-Target Traceability**, **Change Log with Rationale**, and **Boundary / Exception Handling**.

---

## 1. Three-Tier Content Retention Checklist (`P0 / P1 / P2`)

| Tier | Chinese Label | Rule | Mandatory Examples |
|---|---|---|---|
| `P0_MUST_KEEP` | 必须保留 | Preserve verbatim in meaning and numeric precision; any omission or redaction requires an explicit Change Log entry + author confirmation flag. | Core conclusion (calibrated), exact numbers + units + comparison baselines, sample size `n`, statistical indicators (`p`, `CI`, `R²`), scope/applicability qualifiers (`in vitro`, mouse, temperature window, preprint), mandatory Figure/Table refs, confidentiality redaction gates. |
| `P1_COMPRESSIBLE` | 可以压缩 | Condense prose length or translate into audience-appropriate overview while preserving locator back to source. | Multi-step experimental protocol details, secondary derivations/equations (replace with plain-language summary + formula pointer for non-experts), background literature synthesis, secondary robustness checks. |
| `P2_DROPPABLE` | 可以删除 | May be omitted for target audience/length budget, but **must** be logged in `change_log.json` with deletion rationale. | Repetitive phrasing, author-specific acknowledgments/boilerplate, hyper-specialized auxiliary sub-table cells irrelevant to target decision/comprehension. |

---

## 2. Locked Terminology & Acronym Table (`locked_glossary.md`)

> Rule: **One concept = one canonical target expression across the entire manuscript.** Every technical acronym outside the universal allowlist must be expanded on its first occurrence (`Full Name (ACR)` / `中文全称（ACR）`).

| Term ID | Source Term | Acronym | First-Use Expansion | Locked Target Term | Forbidden Synonyms | Audience Gloss | Source Locators |
|---|---|---|---|---|---|---|---|
| `T001` | Electrochemical Impedance Spectroscopy | `EIS` | 电化学阻抗谱（EIS） | 电化学阻抗谱（EIS） | 阻抗测试法; 电化学阻谱 | 测量电池内部离子传输阻力的“体检工具” | `src1#p.2:para3` |

---

## 3. Paragraph-Level Source-to-Target Traceability Map (`paragraph_traceability.md`)

> Rule: Every paragraph (`T-P01`, `T-P02`, ...) in the deliverable must map cleanly to source locators, retained `P0` facts, epistemic check status, and editing notes so the original author can audit and continue editing paragraph by paragraph.

| Target Para | Section | Source Locators | Retained Fact IDs | Epistemic Level (Src -> Tgt) | Action | Author Check |
|---|---|---|---|---|---|---|
| `T-P01` | 引子与核心发现 | `src1#p.1:para1`, `src1#p.1:para2` | `F001`, `F002` | `L3 -> L3 (MATCH)` | `adapted_for_audience` | `false` |
| `T-P02` | 核心方法与类比 | `src1#p.2:para1-3`, `Fig. 1` | `F003`, `F004` | `L3 -> L3 (MATCH)` | `analogy_added_bounded` | `true (确认类比边界是否准确)` |

---

## 4. Structured Change Log with Rationale (`change_log.md`)

> Rule: Record every meaningful deletion, compression, simplification, unit conversion/rounding, terminology replacement, analogy insertion, or redaction.

| Change ID | Source Locator | Target Para | Priority Tier | Action | What Changed | Rationale | Needs Author Confirm |
|---|---|---|---|---|---|---|---|
| `CHG-001` | `src1#p.2:para4` | `T-P03` | `P1_COMPRESSIBLE` | `compressed_protocol` | 将 180 字合成温度梯度步骤压缩为“两步低温退火工艺” | 面向公众读者避免过度细节阻塞理解，核心工艺路径已保留 | `false` |
| `CHG-002` | `src1#p.3:para2` | `T-P04` | `P0_MUST_KEEP` | `redacted_confidential` | 隐藏未公开配方比例，标注 `[CONFIDENTIAL_HOLD]` | 源文注明该参数处于专利申请保密期 | `true` |

---

## 5. Exception & Boundary Handling Playbook

| Anomaly Code | Trigger Condition | Required Handling in Manuscript & `result.json` |
|---|---|---|
| `MISSING_CITATION` | Source makes external benchmark/prior-work claim without reference or contains `[?]` / `citation needed`. | Do **not** fabricate a reference. Preserve claim only as attributed to the source draft, insert `[MISSING_CITATION]`, and add to `human_confirm_items`. |
| `SOURCE_CONTRADICTION` | Two passages/tables in source report conflicting values for the same metric, sample size, or direction. | Do **not** guess which number is right. Surface both values with exact locators, tag `[SOURCE_CONTRADICTION]`, and list under `uncertainty` + `human_confirm_items`. |
| `CONFIDENTIAL_OR_UNPUBLISHED` | Source contains markers such as `confidential`, `unpublished`, `patent pending`, `embargo`, `保密`, `未发表`, `涉密`. | Mask or omit sensitive unapproved details in public/external target genres with `[CONFIDENTIAL_HOLD]` / `[UNPUBLISHED_DATA]`; log in `change_log.json` and require author sign-off before external release. |
| `LENGTH_GENRE_CONFLICT` | Requested word/char budget is too short to preserve all `P0` evidence or far exceeds source information density (forcing fabrication if padded). | Never pad with fabricated facts and never silently drop `P0` qualifiers. Meet the constraint as closely as scientifically honest, flag `[LENGTH_GENRE_CONFLICT]` in `uncertainty`, and propose explicit author options (e.g., trim secondary metrics vs. relax word limit). |
| `UNREADABLE_OR_GARBLED` | Scanned PDF without text layer, CID/PUA font garble, or corrupt table extraction. | Flag `[UNREADABLE]` with exact page/file locator; attempt OCR fallback if installed; otherwise exclude unreadable figures from factual assertions and disclose in `uncertainty`. |
