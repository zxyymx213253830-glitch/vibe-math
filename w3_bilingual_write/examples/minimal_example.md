# Minimal End-to-End Illustrative Examples

> **[ILLUSTRATIVE EXAMPLE — NOT A FORMAL BENCHMARK CASE]**
> All inputs, manuscripts, and outputs below are synthetic teaching examples demonstrating the exact CLI interface, terminology lock, idiomatic academic restructuring, and strict verification workflow of `academic-bilingual-write`.

---

## Example A: Chinese-to-English (`ZH -> EN`) Academic Paper Segment

### 1. Illustrative Input (`/input/case.json` + `/input/manuscript.md` + `/input/glossary.csv`)

`case.json`:
```json
{
  "case_id": "demo-zh2en-001",
  "output_contract": {
    "required_fields": ["case_id", "status", "target_manuscript", "bilingual_manuscript", "terminology_lock", "sources", "change_records", "uncertainty"]
  }
}
```

`glossary.csv`:
```csv
source,target,acronym,notes
稀疏注意力机制,sparse attention mechanism,SAM,Keep lowercase in prose; lock across abstract and captions.
长程依赖,long-range dependency,,Use singular/plural naturally.
```

`manuscript.md`:
```markdown
# 基于稀疏注意力机制的医学影像分割研究

## 摘要
本研究收集了 1.2 万例临床影像样本（$n = 12,000$），提出了一种融合稀疏注意力机制（SAM）的分割框架，在测试集上取得了 94.7% 的 Dice 系数（$p < 0.001$）[1, 2]。初步结果表明，该方法可能有助于捕捉长程依赖特征，但尚未在多中心外部队列中验证。

**图 1**：稀疏注意力机制在 24 小时随访样本（剂量为 15 mg/kg）上的特征热图（见式 (1)）。
```

### 2. CLI Invocation Sequence

```bash
# Stage 1: Intake & glossary draft
python3 /skills/weekly-skill/scripts/bilingual_intake_glossary.py \
  --input-dir /input --work-dir /app/work \
  --rubric /skills/weekly-skill/resources/bilingual_style_rubric.json

# Stage 2: Lock glossary & initialize honest partial checkpoint
cp /app/work/glossary_draft.json /app/work/glossary_locked.json
python3 /skills/weekly-skill/scripts/bilingual_align_audit.py \
  --index /app/work/bilingual_index.json \
  --glossary /app/work/glossary_locked.json \
  --case /input/case.json --work-dir /app/work --output-dir /app/output \
  --init-checkpoint /app/output/result.json

# Stage 3 & 4: Write idiomatic /app/work/translations.json, then align & build deliverables
python3 /skills/weekly-skill/scripts/bilingual_align_audit.py \
  --index /app/work/bilingual_index.json \
  --glossary /app/work/glossary_locked.json \
  --translations /app/work/translations.json \
  --case /input/case.json \
  --rubric /skills/weekly-skill/resources/bilingual_style_rubric.json \
  --work-dir /app/work --output-dir /app/output \
  --build-result /app/output/result.json

# Stage 5: Independent strict verification
python3 /skills/weekly-skill/scripts/bilingual_fidelity_verify.py \
  --index /app/work/bilingual_index.json \
  --glossary /app/work/glossary_locked.json \
  --audit /app/work/alignment_audit.json \
  --result /app/output/result.json \
  --case /input/case.json \
  --rubric /skills/weekly-skill/resources/bilingual_style_rubric.json \
  --report /app/work/verify_report.json --strict-style
```

### 3. Illustrative Target Output (`target_manuscript.md` excerpt)

```markdown
# Medical Image Segmentation via a Sparse Attention Mechanism

## Abstract

We curated 12,000 clinical imaging samples ($n = 12,000$) and developed a segmentation framework incorporating a sparse attention mechanism (SAM), achieving a Dice coefficient of 94.7% ($p < 0.001$) on the test set [1, 2]. Preliminary findings suggest that this framework may facilitate capturing long-range dependencies. However, it has not yet been validated in multi-center external cohorts.

**Figure 1**: Feature activation heatmaps of the sparse attention mechanism across 24 h follow-up samples (15 mg/kg dose; see Eq. (1)).
```

**Why this passes strict verification**:
- `1.2 万` -> `12,000` (exact canonical magnitude equivalence, logged under `magnitude_conversion`).
- `94.7%`, `$n = 12,000$`, `$p < 0.001$`, `[1, 2]`, `24 小时` -> `24 h`, `15 mg/kg`, `图 1` -> `Figure 1`, `式 (1)` -> `Eq. (1)` all match verbatim/canonically.
- `稀疏注意力机制` -> `sparse attention mechanism` locked across Title, Abstract, and Figure 1 caption.
- `初步结果表明……可能有助于` -> `Preliminary findings suggest that ... may facilitate` preserves Level-1 hedging; `尚未……验证` -> `has not yet been validated` preserves negation polarity.
- Second sentence split cleanly (`1:2`) into two crisp English academic sentences and recorded in `change_records`.

---

## Example B: English-to-Chinese (`EN -> ZH`) Bilingual Abstract & Methods Segment

### 1. Illustrative Source Excerpt

```markdown
## Methods
Serum cytokine concentrations were associated with baseline metabolic rates ($r = 0.62$, $p = 0.004$) across 3.5 million records from 2019–2023 \cite{chen2023}; however, no significant difference was observed between the two subgroups. Robust estimation was applied using $\hat{\beta} = \arg\min_{\beta} \sum_{i=1}^{N} \rho(y_i - x_i^\top \beta)$.
```

### 2. Illustrative Idiomatic ZH Target (Avoiding Translationese)

```markdown
## 方法
在 2019–2023 年间的 350 万条记录中，血清细胞因子浓度与基线代谢率呈显著相关（$r = 0.62$，$p = 0.004$）\cite{chen2023}；然而，两个亚组间未观察到显著差异。本研究采用稳健估计方法，其目标函数为 $\hat{\beta} = \arg\min_{\beta} \sum_{i=1}^{N} \rho(y_i - x_i^\top \beta)$。
```

**Fidelity & Style Highlights**:
- Avoids stiff passive translationese (`它被发现与……相关` / `稳健估计被应用`) in favor of idiomatic Chinese scholarly syntax (`本研究采用……`, `未观察到显著差异`).
- Disambiguates `Robust estimation` -> `稳健估计` (Statistics discipline lock, vs `鲁棒` in Control/ML).
- Converts `3.5 million` -> `350 万` with exact canonical value (`3500000`).
- Preserves correlation boundary (`associated with` -> `呈……相关`, NOT `导致`), negation (`no significant difference` -> `未观察到显著差异`), LaTeX equation, and `\cite{chen2023}`.
- Expected verifier stdout: `[VERIFY PASS] case_id=demo-en2zh-001 units=... errors=0 warnings=0`.
