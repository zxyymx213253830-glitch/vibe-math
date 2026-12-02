# Minimal Call Example (Illustrative Only)

> **IMPORTANT NOTICE**: This document is a synthetic **illustrative example** created solely to demonstrate the interfaces, CLI invocation sequence, and expected artifact formats of `w6-tech-transfer`. It is **NOT** a formal platform test case, whiteboard, or benchmark score.

---

## 1. Illustrative Input (`/input/`)

### `/input/case.json`
```json
{
  "case_id": "illustrative-demo-popsci-001",
  "target_genre": "popular_science",
  "target_audience": "对新能源感兴趣的公众读者（非电化学专业）",
  "target_language": "zh",
  "length_requirement": "450-900字",
  "output_contract": {
    "required_fields": [
      "case_id",
      "status",
      "deliverable_path",
      "deliverable_summary",
      "locked_glossary_path",
      "traceability_map_path",
      "change_log_path",
      "sources",
      "uncertainty",
      "human_confirm_items",
      "change_records"
    ]
  }
}
```

### `/input/source_paper.md` (Synthetic Excerpt)
```markdown
# Abstract
We report a fluorinated gel-polymer interlayer for all-solid-state lithium batteries (ASSLB)
evaluated in bench-scale coin cells (n = 12 cells). At 25 °C, the prototype achieved an energy
density of 350 Wh/kg and 91.2% capacity retention over 500 cycles (Fig. 2), compared with
260 Wh/kg and 78.5% for the conventional liquid-electrolyte baseline (Table 1).

# Methods
Interfacial resistance was characterized via electrochemical impedance spectroscopy (EIS)
from 1 MHz to 0.1 Hz.

# Limitations
All electrochemical evaluations were restricted to laboratory coin cells at 25 °C; pouch-cell
scale-up, low-temperature operation below 0 °C, and manufacturing cost remain unvalidated.
```

---

## 2. Three-Command CLI Invocation

```bash
# Stage 1: Ingest source files, extract fact ledger & detect anomalies
python3 /skills/weekly-skill/scripts/transfer_intake.py \
  --input-dir /input \
  --work-dir /app/work \
  --output-ledger /app/work/source_ledger.json \
  --output-brief /app/work/case_brief.json

# Stage 2: Build audience/genre plan, locked glossary, scaffolds & early checkpoint
python3 /skills/weekly-skill/scripts/transfer_planner.py \
  --brief /app/work/case_brief.json \
  --ledger /app/work/source_ledger.json \
  --output-plan /app/work/transfer_plan.json \
  --output-glossary /app/output/locked_glossary.json \
  --scaffold-trace /app/output/paragraph_traceability.json \
  --scaffold-changelog /app/output/change_log.json \
  --init-checkpoint /app/output/result.json \
  --manuscript-filename translational_draft.md

# (Stage 3: Finalize locked_glossary.json, draft translational_draft.md,
#  update paragraph_traceability.json, change_log.json, and result.json)

# Stage 4: Run strict 8-gate independent verification & export Markdown reports
python3 /skills/weekly-skill/scripts/transfer_verify.py \
  --manuscript /app/output/translational_draft.md \
  --brief /app/work/case_brief.json \
  --ledger /app/work/source_ledger.json \
  --plan /app/work/transfer_plan.json \
  --glossary /app/output/locked_glossary.json \
  --trace /app/output/paragraph_traceability.json \
  --changelog /app/output/change_log.json \
  --result /app/output/result.json \
  --output-report /app/work/verify_report.json \
  --export-reports \
  --strict
```

---

## 3. Illustrative Target Outputs (`/app/output/`)

### Excerpt of `/app/output/translational_draft.md` (Illustrative Only)
```markdown
## 给全固态锂电池加一层“柔性缓冲垫”：实验室扣式电池能量密度达 350 Wh/kg

在新能源汽车与储能领域，全固态锂电池（ASSLB）因安全性与高能量密度潜力备受关注。
针对固体界面接触阻力大的难题，研究团队设计了一种含氟凝胶聚合物界面层，在实验室
规模的扣式电池测试中（样本量 n = 12 颗电池，测试温度 25 °C）实现了 350 Wh/kg 的
能量密度，并在 500 次充放电循环后保持 91.2% 的容量保持率（见图2）。

与传统液态电解质对照组相比（表1显示对照组能量密度为 260 Wh/kg、循环容量保持率
为 78.5%），该界面层方案在实验室条件下展现出明显优势。科研人员借助电化学阻抗谱
（EIS，一种用于测量电池内部离子通行阻力的表征手段）监测界面电阻变化。可以将其类比
为给两块粗糙金属板之间垫上一层导电柔性垫片（该类比仅用于说明界面贴合作用，不涉及
具体氟化化学键反应机制）。

需要明确的是，目前全部电化学验证均局限于 25 °C 下的实验室扣式电池原型，尚未开展
软包电池放大验证、0 °C 以下低温性能评估及量产成本核算，因此尚不能直接推论其已具备
大规模产业化条件。
```

### Excerpt of `/app/output/locked_glossary.json` (Illustrative Only)
```json
{
  "case_id": "illustrative-demo-popsci-001",
  "entries": [
    {
      "term_id": "TERM-001",
      "acronym": "ASSLB",
      "source_term": "all-solid-state lithium batteries",
      "first_use_expansion": "全固态锂电池（ASSLB）",
      "locked_target_term": "全固态锂电池（ASSLB）",
      "forbidden_synonyms": ["固态锂电", "全固电池"],
      "audience_gloss": "使用固态电解质替代传统液态电解液的锂电池",
      "needs_author_confirm": false
    },
    {
      "term_id": "TERM-002",
      "acronym": "EIS",
      "source_term": "electrochemical impedance spectroscopy",
      "first_use_expansion": "电化学阻抗谱（EIS）",
      "locked_target_term": "电化学阻抗谱（EIS）",
      "forbidden_synonyms": ["阻抗测试法"],
      "audience_gloss": "用于测量电池内部离子通行阻力的表征手段",
      "needs_author_confirm": false
    }
  ]
}
```

### Excerpt of `/app/output/result.json` (Illustrative Only)
```json
{
  "case_id": "illustrative-demo-popsci-001",
  "status": "completed",
  "deliverable_path": "/app/output/translational_draft.md",
  "deliverable_summary": "面向公众读者的全固态锂电池科普转化稿（约480字），完整保留 350 Wh/kg、91.2%、500次循环、25 °C、n=12 及扣式电池边界。",
  "locked_glossary_path": "/app/output/locked_glossary.json",
  "traceability_map_path": "/app/output/paragraph_traceability.json",
  "change_log_path": "/app/output/change_log.json",
  "sources": [
    {"source_id": "S01", "file": "source_paper.md", "backend": "text", "block_count": 6}
  ],
  "uncertainty": [
    "源文未提供软包电池放大测试与量产成本数据，已在稿件边界段明确说明，未作外推。"
  ],
  "human_confirm_items": [
    {
      "item_id": "HC-001",
      "category": "analogy_check",
      "locator": "source_paper.md#L1-L6:abstract",
      "question": "请原作者确认“柔性缓冲垫”类比边界表述是否准确。",
      "status": "pending_author_confirmation"
    }
  ],
  "change_records": [
    {
      "change_id": "CHG-001",
      "source_locator": "source_paper.md#L8-L10:methods",
      "target_paragraph": "T-P02",
      "priority_tier": "P1_COMPRESSIBLE",
      "action": "compressed_protocol",
      "what_changed": "压缩 EIS 扫描频率范围（1 MHz 至 0.1 Hz）细节，保留表征手段与通俗解释。",
      "rationale": "面向公众读者避免仪器扫描参数造成阅读门槛，核心表征方法与结论未受损。",
      "needs_author_confirm": false
    }
  ]
}
```
