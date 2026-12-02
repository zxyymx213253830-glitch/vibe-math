---
name: academic-bilingual-write
description: >-
  Publication-grade academic translation and bilingual scholarly writing (ZH<->EN)
  with deterministic terminology lock, exact numeric/unit/magnitude/equation/citation
  fidelity, epistemic boundary conservation (negation, hedging, causality vs.
  correlation, quantifier scope), paragraph-level bilingual alignment, Chinglish and
  translationese elimination, and Harbor contract verification.
---

# Academic Translation & Bilingual Scholarly Writing (`academic-bilingual-write`)

Deliver publication-grade Chinese-English (`ZH->EN`, `EN->ZH`, parallel bilingual writing, or bilingual revision) manuscripts that read like native scholarly prose **without** sacrificing terminology consistency, numerical precision, structural alignment, citations, or epistemic boundaries.

## 1. Harbor Runtime Contract & Execution Discipline

- **Inputs**: Always read actual files from `/input/case.json`, `/input/task.md`, and all manuscript/glossary files in `/input/`. Never assume source facts from filenames, metadata tags, or domain labels.
- **Installed Skill Paths**:
  - Scripts: `/skills/weekly-skill/scripts/bilingual_intake_glossary.py`, `/skills/weekly-skill/scripts/bilingual_align_audit.py`, `/skills/weekly-skill/scripts/bilingual_fidelity_verify.py`
  - Resources: `/skills/weekly-skill/resources/bilingual_style_rubric.json`, `/skills/weekly-skill/resources/bilingual_deliverable_template.md`
- **Working & Output Directories**:
  - Put all scratch/intermediate files under `/app/work/`.
  - Write all final editable deliverables and `/app/output/result.json` under `/app/output/`.
- **Required `/app/output/result.json` Contract**:
  - Preserve verbatim `case_id` from `/input/case.json`.
  - Populate every required field declared in `case.json`'s `output_contract`.
  - Include honest `status` (`completed` / `partial` / `failed`), `target_deliverables`, `terminology_lock`, `sources` (unit-level provenance), `change_records` (structural adaptation rationale), and `uncertainty` (open conflicts, missing materials, author-confirmation items).
- **Budget & Early Checkpointing**:
  - Hard execution budget: **64 model requests, 900 seconds, 16,384 tokens/response**.
  - Translate long manuscripts by chunk (`case_brief.json["chunks"]`) rather than one-shot dumping.
  - Initialize an honest `status: "partial"` checkpoint in Stage 2 right after intake & glossary lock, and update `/app/output/result.json` incrementally so valid deliverables exist even if a large case approaches budget limits.
- **Visual Previews for Formatted Deliverables**:
  - If a case explicitly asks for compiled LaTeX (`.tex`) or Office (`.docx`/slides) deliverables, render real PDF/PNG inspection previews using preinstalled `latex-compiler` / `office-renderer` / `pdf-render-tool` when available; never fabricate preview state or benchmark metrics.

---

## 2. Five-Stage Deterministic Workflow

### Stage 1 — Intake, Structural Indexing & Glossary Extraction

Run Script 1 first on `/input` to parse manuscripts (`.md`, `.txt`, `.tex`, `.docx`, `.pdf`, `.json`) and user glossaries (`.json`, `.csv`, `.tsv`, `.md`, `.txt`), segment into stable `P001` / `P001.S1` units, extract factual/epistemic anchors, detect encoding or PDF garble, and build a chunk plan:

```bash
python3 /skills/weekly-skill/scripts/bilingual_intake_glossary.py \
  --input-dir /input \
  --work-dir /app/work \
  --rubric /skills/weekly-skill/resources/bilingual_style_rubric.json
```

Inspect `/app/work/case_brief.json` and `/app/work/glossary_draft.json`:
1. Confirm `case_id`, `direction` (`zh2en` / `en2zh` / `bilingual`), `task_mode`, `output_contract_keys`, and any `warnings`.
2. Review every `[GLOSSARY_CONFLICT]` and `polysemy_alerts` item (e.g., `robust` -> `稳健` in Statistics vs `鲁棒` in Control/ML; `channel` -> `信道` vs `通道`; `sample` -> `样本` vs `样品`; `bias` -> `偏倚` vs `偏置`).

### Stage 2 — Lock Terminology & Write Early Checkpoint

1. Create `/app/work/glossary_locked.json` from `/app/work/glossary_draft.json`:
   - Fill canonical target renderings for every key domain term and acronym.
   - Keep `status: "locked"` on all active terms; record any unresolved conflict in `conflicts` so it surfaces honestly under `[GLOSSARY_CONFLICT]`.
   - Ensure the locked target term will be enforced uniformly across **title, abstract, headings, body, figure/table captions, table cells, footnotes, and conclusions**.
2. Immediately write an honest Stage-2 checkpoint to `/app/output/result.json`:

```bash
python3 /skills/weekly-skill/scripts/bilingual_align_audit.py \
  --index /app/work/bilingual_index.json \
  --glossary /app/work/glossary_locked.json \
  --case /input/case.json \
  --rubric /skills/weekly-skill/resources/bilingual_style_rubric.json \
  --work-dir /app/work \
  --output-dir /app/output \
  --init-checkpoint /app/output/result.json
```

### Stage 3 — Publication-Grade Translation & Bilingual Writing

Using `/app/work/bilingual_index.json`, `/app/work/glossary_locked.json`, and `/app/work/translations_template.json`, produce `/app/work/translations.json` (or per-chunk files under `/app/work/chunks/chunk_01.json`, ... for long manuscripts).

Each unit entry follows:

```json
{
  "unit_id": "P001",
  "alignment_type": "1:1",
  "target_text": "...",
  "adaptations": [
    {
      "operation": "split_1_to_n",
      "reason": "Split long Chinese topic-comment sentence into two crisp English SVO sentences.",
      "fidelity_impact": "preserved"
    }
  ],
  "uncertainty": []
}
```

Apply these **four non-negotiable scholarly standards** during drafting:

1. **术语稳 (Terminology Lock)**:
   - Use the exact locked target term everywhere (`title`, `abstract`, `body`, `captions`, `tables`, `conclusions`). Introduce acronyms once (`Full Term (ACR)` / `中文全称（ACR）`); subsequent units may use either the full locked term or the locked acronym.
   - If a contextual override is strictly necessary, log `{"operation": "term_override", "term": "<source_term>", "reason": "..."}` in `adaptations`.
2. **数字实 (Numerical, Magnitude & Unit Exactness)**:
   - Never round decimals or "conveniently" convert decimals to integers (`94.7%` stays `94.7%`, never `95%`; `0.050` preserves 3 decimal places).
   - Convert ZH<->EN magnitudes exactly (`1.2 万` <-> `12,000` / `12 thousand` / `1.2 × 10^4`; `3.5 million` <-> `350 万`; `1.5 billion` <-> `15 亿`) and log `{"operation": "magnitude_conversion", ...}`.
   - Preserve exact SI/statistical units (`mg/kg`, `mL`, `GHz`, `°C`, `p < 0.001`, `n = 128`, `95% CI`).
3. **对得齐 (Alignment & Structural Preservation)**:
   - Cover 100% of units in exact order (headings, abstract, body, tables, captions, display equations, footnotes, references, appendix).
   - Keep all LaTeX formulas (`$...$`, `$$...$$`, `\begin{equation}`), table columns/rows, citation markers (`\cite{...}`, `[1-3]`, `Author et al., 2023` <-> `Author 等，2023`), and cross-reference numbers (`Fig. 1` <-> `图 1`, `Table 2` <-> `表 2`, `Eq. (3)` <-> `式 (3)`) intact.
   - Idiomatic restructuring (`1:N` sentence split, `N:1` merge with `"merged_into": "P00X"`, voice shift, explicitation, omission of empty filler) is encouraged **when logged in `adaptations`** so authors can trace every structural change.
4. **边界清 (Epistemic & Academic Register Control)**:
   - **Never escalate hedging**: tentative (`may`/`might`/`可能`/`或许`) or suggestive (`suggest`/`表明`/`提示`) must never become categorical (`conclusively proves`/`确凿证明`/`必然`).
   - **Never convert correlation to causation**: `associated with` / `相关` must never become `causes` / `导致`.
   - **Never flip negation or widen quantifiers**: preserve `not`/`without`/`未`/`无显著差异` and restricted scopes (`some`/`most`/`部分`/`在一定条件下` must not become `all`/`所有`).
   - **Eliminate Chinglish (EN)** (`with the rapid development of`, `more and more`, `play an important role in`, `it is well known that`, `the reason is because`) and **translationese (ZH)** (`它被发现`, `进行了……一个分析`, `进一步地`, `在另一方面`, 4+ `的` chains). Never inject promotional hype (`revolutionary`, `groundbreaking`, `完美解决`, `颠覆性`).

### Stage 4 — Alignment, Register Audit & Deliverable Generation

Run Script 2 to align all units, audit terminology & register, write editable deliverables (`/app/output/bilingual_manuscript.md`, `/app/output/target_manuscript.md`, optional `/app/output/target_manuscript.tex`, `/app/output/terminology_table.md`), write `/app/work/alignment_audit.json`, and assemble `/app/output/result.json`:

```bash
python3 /skills/weekly-skill/scripts/bilingual_align_audit.py \
  --index /app/work/bilingual_index.json \
  --glossary /app/work/glossary_locked.json \
  --translations /app/work/translations.json \
  --case /input/case.json \
  --rubric /skills/weekly-skill/resources/bilingual_style_rubric.json \
  --work-dir /app/work \
  --output-dir /app/output \
  --build-result /app/output/result.json
```

(Pass `--translations /app/work/chunks` if using chunked JSON files; pass `--emit-tex` if `.tex` output is requested; pass `--extra-fields /app/work/extra_contract.json` if `case.json` requires specialized narrative keys.)

### Stage 5 — Independent Strict Fidelity Verification & Repair Loop

Run Script 3 to independently verify deliverables on disk and `/app/output/result.json` against `/app/work/bilingual_index.json` and `/input/case.json`:

```bash
python3 /skills/weekly-skill/scripts/bilingual_fidelity_verify.py \
  --index /app/work/bilingual_index.json \
  --glossary /app/work/glossary_locked.json \
  --audit /app/work/alignment_audit.json \
  --result /app/output/result.json \
  --case /input/case.json \
  --rubric /skills/weekly-skill/resources/bilingual_style_rubric.json \
  --report /app/work/verify_report.json \
  --strict-style
```

- Exit code `0` (`[VERIFY PASS]`): all factual, numeric, equation, citation, cross-ref, epistemic, glossary, register, and Harbor schema checks passed.
- Exit code `1` (`[VERIFY FAIL]`): inspect `/app/work/verify_report.json`, fix ONLY the flagged units in `/app/work/translations.json`, and re-run Stages 4 and 5 until `PASS` (or document irreducible source defects honestly in `uncertainty`).

---

## 3. Exception, Boundary & Honesty Matrix

| Scenario | Detection Mechanism | Mandatory Action & Honesty Tag |
|---|---|---|
| Scanned or CID-corrupted PDF | Script 1 fallback chain (`pymupdf -> pdfplumber -> pypdf -> pdftotext`) + CID/PUA/empty-layer check | Tag affected spans `[UNREADABLE]`; attempt OCR (`tesseract`) if available; never fabricate text. |
| Non-UTF-8 encoding (GBK/GB18030/UTF-16/BOM) | Script 1 resilient encoding fallback + mojibake detector | Convert cleanly to UTF-8, log encoding notice in `case_brief.json` and `uncertainty`. |
| User glossary conflict or discipline polysemy | Script 1 conflict detector + rubric polysemy table | Flag `[GLOSSARY_CONFLICT]` or `[NEEDS_AUTHOR_CONFIRMATION]`, pick one consistent provisional rendering, and list in `terminology_table.md` & `result.json["uncertainty"]`. |
| Oversized manuscript (>30k chars) | Script 1 chunk planner (`--chunk-chars`) | Translate chunk-by-chunk into `/app/work/chunks/`, run Stage 2 early checkpoint and periodic Stage 4 updates. |
| Unsupported language direction (e.g., JA/DE/FR) | Script 1 task/language direction detector | Record limitation explicitly in `uncertainty` (`[NEEDS_AUTHOR_CONFIRMATION]`) instead of pretending full rubric support. |
| Untranslatable coinage or proper noun | Manual/agent check during Stage 3 | Keep source term in parentheses + mark `[UNTRANSLATABLE_TERM]` for author confirmation. |
| Missing source data or broken citation key | Script 1/3 citation & anchor check | Never invent missing numbers/references; mark `[MISSING_IN_SOURCE]` and log in `uncertainty`. |
| Complex tables or LaTeX equations | Script 1 preserves tables/equations as dedicated units; Script 3 verifies delimiter balance & normalized formula core | Translate only headers/captions/text cells; keep numeric cells, LaTeX macros, and column counts untouched. |
