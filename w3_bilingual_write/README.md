# Academic Translation & Bilingual Scholarly Writing Skill (`academic-bilingual-write`)

A self-contained, deterministic Agent Skill package for **publication-grade Chinese-English (`ZH<->EN`) academic translation and bilingual scholarly writing**. Engineered for Bohrium Playground / Harbor (`w3_bilingual_write`, 写作12｜学术翻译与双语写作) and reusable across real manuscript drafting, bilingual alignment, and pre-submission QA workflows.

## 1. Core Problems Solved

Generic LLM translation routinely introduces four high-cost failure modes in scientific manuscripts. This Skill enforces deterministic guardrails for all four:

1. **术语稳 (Cross-Section Terminology Lock)**: Extracts domain terms, bilingual acronym pairs, and discipline-sensitive polysemy (`robust`, `channel`, `sample`, `normal`, `bias`, `power`); ingests user glossaries and flags contradictions (`[GLOSSARY_CONFLICT]`); enforces identical canonical renderings across Title, Abstract, Body, Captions, Tables, Footnotes, and Conclusions.
2. **数字实 (Exact Numerical, Precision, Magnitude & Unit Fidelity)**: Verifies every decimal, percentage, significant figure (`0.050` vs `0.05`), range, sample size (`n = 128`), p-value (`p < 0.001`), scientific unit (`mg/kg`, `mL`, `GHz`, `°C`, `h`/`小时`), and ZH<->EN magnitude conversion (`1.2 万` <-> `12,000` / `12 thousand`; `3.5 million` <-> `350 万`) while catching 10x magnitude slips and silent rounding (`94.7%` -> `95%`).
3. **对得齐 (Paragraph/Sentence Alignment & Structural Preservation)**: Indexes every manuscript element into stable `P001` / `P001.S1` locators across sections, equations, Markdown/LaTeX tables, captions, footnotes, and references; generates side-by-side bilingual Markdown + standalone target `.md`/`.tex` manuscripts; logs every idiomatic `1:N` split or `N:1` merge in an explicit adaptation ledger.
4. **边界清 (Epistemic, Logical & Citation Conservation)**: Preserves 100% of citations (`\cite{...}`, `[1-3]`, `Author et al., 2023` <-> `Author 等，2023`) and typed cross-references (`Fig. 1` <-> `图 1`, `Table 2` <-> `表 2`, `Eq. (3)` <-> `式 (3)`); blocks negation drops/flips, hedging escalation (`may/可能` -> `conclusively proves/确凿证明`), correlation-to-causation shifts (`associated with/相关` -> `causes/导致`), quantifier escalation (`some/部分` -> `all/所有`), promotional hype, and Chinglish/translationese.

## 2. Package Layout

```text
submission/
├── SKILL.md                                 # Agent runtime contract & 5-stage workflow
├── README.md                                # Documentation, methodology & reuse guide
├── GITHUB_URL.txt                           # Public GitHub repository link
├── scripts/
│   ├── _bilingual_core.py                   # Shared anchor, rubric, DOCX/PDF/encoding & contract engine
│   ├── bilingual_intake_glossary.py         # Script 1: Intake, P001/S1 indexing, glossary & chunk plan
│   ├── bilingual_align_audit.py             # Script 2: Alignment, glossary/register audit & deliverable builder
│   └── bilingual_fidelity_verify.py         # Script 3: Independent strict fidelity & Harbor schema verifier
├── resources/
│   ├── bilingual_style_rubric.json          # Machine-readable style, hedging, causality, unit & polysemy rubric
│   └── bilingual_deliverable_template.md    # Reusable bilingual manuscript & traceability template
└── examples/
    └── minimal_example.md                   # Illustrative ZH->EN & EN->ZH end-to-end walkthrough
```

## 3. Installation & Dependency Matrix

| Component | Requirement | Notes |
|---|---|---|
| Core Runtime (all 3 CLI scripts) | **Python 3.8+ standard library only** | Zero pip dependencies required for `.md`, `.txt`, `.tex`, `.docx`, `.json`, `.csv`, `.tsv`. |
| `.docx` extraction | Built-in (`zipfile` + `xml.etree`) | Preserves headings, paragraphs, tables, and footnotes out of the box. |
| `.pdf` extraction (optional accelerators) | `pymupdf` (`fitz`) -> `pdfplumber` -> `pypdf` -> `pdftotext` CLI | Automatic graceful fallback chain; flags empty/CID-corrupted layers as `[UNREADABLE]`. |
| Visual preview rendering (optional) | `xelatex`/`pdflatex`, `libreoffice`, `pdftoppm` | Only needed when a task requests compiled PDF/PNG previews of `.tex`/`.docx` outputs. |

No installation step is required beyond copying the Skill directory into your Agent's skill path (e.g., `/skills/weekly-skill`).

## 4. Quickstart (Standalone Local Run)

```bash
# 1. Intake & glossary extraction
python3 scripts/bilingual_intake_glossary.py \
  --input-dir ./my_case_input \
  --work-dir ./work \
  --rubric resources/bilingual_style_rubric.json

# 2. Review ./work/glossary_draft.json -> save finalized ./work/glossary_locked.json
#    Initialize an early partial checkpoint (optional outside Harbor, mandatory in Harbor)
python3 scripts/bilingual_align_audit.py \
  --index ./work/bilingual_index.json \
  --glossary ./work/glossary_locked.json \
  --case ./my_case_input/case.json \
  --work-dir ./work \
  --output-dir ./output \
  --init-checkpoint ./output/result.json

# 3. Draft idiomatic target prose in ./work/translations.json (based on ./work/translations_template.json)
# 4. Align, audit terminology/register & build deliverables + result.json
python3 scripts/bilingual_align_audit.py \
  --index ./work/bilingual_index.json \
  --glossary ./work/glossary_locked.json \
  --translations ./work/translations.json \
  --case ./my_case_input/case.json \
  --rubric resources/bilingual_style_rubric.json \
  --work-dir ./work \
  --output-dir ./output \
  --build-result ./output/result.json

# 5. Independent strict fidelity & schema verification
python3 scripts/bilingual_fidelity_verify.py \
  --index ./work/bilingual_index.json \
  --glossary ./work/glossary_locked.json \
  --audit ./work/alignment_audit.json \
  --result ./output/result.json \
  --case ./my_case_input/case.json \
  --rubric resources/bilingual_style_rubric.json \
  --report ./work/verify_report.json \
  --strict-style
```

## 5. Methodology: Idiom Without Semantic Drift

1. **Decoupled Drafting vs. Deterministic Verification**: An LLM excels at idiomatic academic restructuring (converting Chinese parataxis/topic-comment chains into English SVO clauses, or unpacking heavy English passive modifiers into crisp Chinese impersonal/active prose), while deterministic Python parsers excel at catching silent drift in numbers, units, LaTeX macros, citations, locked terms, and epistemic cues. Combining both delivers high idiomatic quality AND provable scientific fidelity.
2. **Active Machine-Readable Rubric**: `resources/bilingual_style_rubric.json` is not passive prose — all three scripts load it at runtime. Research groups can extend it with lab-specific terminology, discipline polysemy rules, or journal style constraints via `--rubric`.
3. **Traceable Structural Adaptation**: Instead of forcing robotic word-for-word translation to satisfy alignment checks, the Skill explicitly supports `1:N` sentence splits, `N:1` merges (`merged_into`), voice shifts, explicitation, and filler omission — as long as each transformation is logged in `adaptations` and passes joint anchor verification.

## 6. Known Limitations & Honest Boundaries

- **Language Scope**: Tuned specifically for Chinese <-> English (`ZH<->EN`) scholarly discourse. Other language pairs trigger an explicit warning (`[NEEDS_AUTHOR_CONFIRMATION]`) and skip language-specific Chinglish/translationese heuristics.
- **Heuristic Epistemic Boundaries**: Lexical/regex checks catch high-risk shifts (negation drops, `may -> conclusively proves`, `associated with -> causes`, `some -> all`), but subtle implicit pragmatic nuances still benefit from domain expert review of the generated `bilingual_manuscript.md`.
- **Scanned PDFs**: Without an OCR layer (`tesseract`), scanned image PDFs are marked `[UNREADABLE]` rather than guessed.

## 7. Self-Audit & Reuse

- Run `bilingual_fidelity_verify.py` with `--strict-style` before submission; exit code `0` guarantees 100% unit coverage, exact numerical/unit/citation/equation preservation, glossary lock compliance, and Harbor `result.json` schema validity.
- Reuse `resources/bilingual_style_rubric.json` and `resources/bilingual_deliverable_template.md` independently in editorial pipelines, bilingual lab wikis, or CI checks on bilingual documentation.
