# Reusable Taxonomic Literature Review Template (Bilingual EN / ZH)

> Adapt language (English, Chinese, or Bilingual) to match `/input/case.json` and `/input/task.md`.
> Replace all `<placeholders>` with corpus-grounded content; mark any missing source dimension explicitly as `[NOT_REPORTED]`.

---

## 1. Research Question, Prospective Screening Protocol & Corpus Scope
*(研究问题、前瞻性纳排标准与语料范围)*

- **Research Question / 研究问题**: `<Exact domain research question from case.json / task.md>`
- **Corpus Inventory / 语料盘点**:
  - Raw records discovered under `/input/`: `<raw_record_count>` across `<scanned_files>` source file(s).
  - Deduplication result: `<duplicate_merge_count>` duplicate record(s) merged -> `<unique_paper_count>` canonical unique studies (`P01`–`P<N>`).
  - Temporal span / 时间跨度: `<min_year>–<max_year>` (`<missing_year_count>` missing year).
  - Evidence-depth composition / 证据深度分布:
    - `full_text`: `<k1>` (`<paper_ids>`)
    - `abstract_only`: `<k2>` (`<paper_ids>`) — all non-abstract details bounded by `[ABSTRACT_ONLY_LIMITATION]`
    - `metadata_only`: `<k3>` (`<paper_ids>`) — bibliographic mapping only; bounded by `[METADATA_ONLY_LIMITATION]`
    - `unreadable`: `<k4>` (`<paper_ids>`) — excluded or flagged `[UNREADABLE_SOURCE]`
- **Prospective Screening Criteria (defined prior to synthesis / 写作前确立的纳排规则)**:
  - **Inclusion / 纳入标准**:
    1. `<Criterion I1>`
    2. `<Criterion I2>`
  - **Exclusion / 排除标准**:
    1. `<Criterion E1 — e.g., duplicate record merged in deduplication_log>`
    2. `<Criterion E2 — e.g., unreadable source or out-of-scope domain>`
- **Corpus Scope & Boundary Statement / 范围与边界声明**:
  - All conclusions in this review are strictly bounded to the `<unique_paper_count>` canonical records in `/input/`. This review does **not** claim global literature completeness, global novelty, or completed experimental validation beyond the cited materials.

### Screening Ledger *(文献筛选记录)*

| Paper ID | Cite Key | Year | Evidence Depth | Screening Decision | Rationale | Primary Locator |
|---|---|---|---|---|---|---|
| P01 | `<cite_key>` | `<year>` | `full_text` | `included` | `<concrete reason>` | `<file:locator>` |
| P02 | `<cite_key>` | `<year>` | `abstract_only` | `included_with_caveat` | `<concrete reason>; [ABSTRACT_ONLY_LIMITATION]` | `<file:locator>` |
| P03 | `<cite_key>` | `<year>` | `metadata_only` | `included_with_caveat` | `<bibliographic mapping only>; [METADATA_ONLY_LIMITATION]` | `<file:locator>` |

---

## 2. Taxonomic Organization & Cross-Study Synthesis
*(主题分类与跨文献比较综合 — 禁止逐篇拼接摘要)*

> **Writing Rule**: Organize sections along **>= 2 domain-derived methodological or conceptual axes** emergent from the corpus. Each analytical paragraph should synthesize and contrast **>= 2 studies** across shared dimensions rather than chaining `"Author (Year) proposed..."` summaries.

### 2.1 `<Theme 1: Domain-Specific Axis Label>` *(e.g., Retrieval-Augmented Grounding Paradigms)*
- **Theme Scope & Boundary / 主题界定**: `<What unites studies in this theme and separates them from Theme 2>`
- **Cross-Study Synthesis / 跨研究综合**:
  - Compare mechanisms, datasets, and empirical trade-offs across `[P01]`, `[P02]`, ... using explicit comparative phrasing (*whereas, in contrast, compared with / 相比之下、不同于、与之相反*).
  - Anchor every quantitative figure to the exact paper that reported it.
  - Explicitly attach `[ABSTRACT_ONLY_LIMITATION]` / `[METADATA_ONLY_LIMITATION]` whenever citing non-full-text records.

### 2.2 `<Theme 2: Domain-Specific Axis Label>` *(e.g., Post-Hoc Verification & Uncertainty Calibration)*
- **Theme Scope & Boundary / 主题界定**: `<Clear boundary relative to Theme 1>`
- **Cross-Study Synthesis / 跨研究综合**:
  - Synthesize shared patterns and trade-offs across `[P03]`, `[P04]`, ...

### 2.3 `<Theme 3 (Optional): Evaluation Protocols, Failure Modes, or Deployment Constraints>`
- **Cross-Study Synthesis / 跨研究综合**: `<Synthesize evaluation regimes, failure modes, and domain shifts>`

---

## 3. Cross-Study Comparison Matrix
*(跨文献共享维度对比矩阵)*

| Study (ID / Author, Year) | Theme | Method / Paradigm | Dataset / Setting | Key Reported Findings (Exact Attribution) | Evidence Depth & Strength | Reported Limitations / Boundaries | Source Locator |
|---|---|---|---|---|---|---|---|
| `P01` (Author et al., 2023) | T1 | `<method>` | `<dataset>` | `<metric/finding>` | `full_text` / `established_within_corpus` | `<limitation>` | `paper1.pdf:p.4` |
| `P02` (Author et al., 2024) | T1 | `<method>` | `[NOT_REPORTED]` | `<abstract finding>` `[ABSTRACT_ONLY_LIMITATION]` | `abstract_only` / `suggestive` | `[ABSTRACT_ONLY_LIMITATION]` | `corpus.bib:L12-L24` |
| `P03` (Author, 2022) | T2 | `[NOT_REPORTED]` | `[NOT_REPORTED]` | `[NOT_REPORTED]` `[METADATA_ONLY_LIMITATION]` | `metadata_only` / `bibliographic_only` | `[METADATA_ONLY_LIMITATION]` | `refs.json:records[3]` |

---

## 4. Consensus, Conflicts & Methodological Tensions
*(语料支持的共识、实质分歧与方法张力)*

### 4.1 Corpus-Supported Consensus *(已有较一致支撑的发现)*
- **Consensus C1 (`established_within_corpus` / `suggestive`)**: `<Claim consistently supported across >= 2 studies with citations and locators>`.

### 4.2 Genuine Conflicts, Controversies & Trade-Offs *(结论分歧与互斥假设)*
- **Conflict K1 (`contested`)**: `<Study A [P01] reports X under condition C1, whereas Study B [P04] reports opposite/degraded outcome Y under condition C2; explain methodological, dataset, or evaluation cause of divergence without smoothing it over>`.

### 4.3 Epistemic Strength Calibration Reference *(表述强度标尺)*

| Calibrated Label | Chinese Equivalent | When Permitted |
|---|---|---|
| `established_within_corpus` | 语料内有较充分支撑 | `>= 2` full-text studies converge with consistent methodology and no direct corpus contradiction |
| `suggestive` | 有提示性证据 | Supported by 1 full-text study or abstract-only evidence (`[ABSTRACT_ONLY_LIMITATION]`) |
| `contested` | 存在明确分歧/争议 | Corpus contains conflicting empirical findings, negative results, or opposing trade-offs |
| `insufficient_evidence` | 证据不足/无法确定 | Dimension is `[NOT_REPORTED]` across most studies or restricted to `metadata_only` |
| `bibliographic_only` | 仅题录边界 | Metadata-only record (`[METADATA_ONLY_LIMITATION]`) confirming existence/topic only |

---

## 5. Evidence-Grounded Gaps, Limitations & Bounded Future Directions
*(落到具体证据缺口的研究空白与有界展望)*

1. **Gap G1 — `<Concrete Missing Evidence / Untested Dimension>`**: Anchored to `[P01]`, `[P04]` (e.g., `<specific shared limitation or [NOT_REPORTED] cell in comparison matrix>`). -> **Bounded Next Step**: `<Testable research question or protocol>`.
2. **Gap G2 — `<Unresolved Conflict Resolution>`**: Anchored to Conflict K1 (`[P02]` vs `[P05]`). -> **Bounded Next Step**: `<Controlled head-to-head benchmark condition needed to resolve divergence>`.
3. **Corpus & Review Limitations / 综述自身边界**:
   - Explicitly list every `[ABSTRACT_ONLY_LIMITATION]`, `[METADATA_ONLY_LIMITATION]`, `[UNREADABLE_SOURCE]`, temporal window boundary, and language/venue skew.

---

## 6. References *(参考文献 — 严格对应 `/input/` 语料)*

1. `[P01]` Authors (Year). *Title*. Venue. DOI/Locator: `<locator>`.
2. `[P02]` Authors (Year). *Title*. Venue. DOI/Locator: `<locator>`. `[ABSTRACT_ONLY_LIMITATION]`
3. `[P03]` Authors (Year). *Title*. Venue. DOI/Locator: `<locator>`. `[METADATA_ONLY_LIMITATION]`
