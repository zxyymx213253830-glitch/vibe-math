# Thesis & Long-Document Academic Writing Governor (`w4_thesis_long`)

A deterministic, zero-dependency-baseline Agent Skill for authoring, structuring, surgically revising, cross-chapter auditing, and strictly grounding graduate theses and long academic documents under the Bohrium / Harbor runtime contract.

## 1. Core Capabilities & Governance Methodology

Baseline agents degrade sharply on multi-chapter theses (10k–100k+ words): symbols get silently overloaded across chapters, Chinese/English terminology drifts, figure/table/equation numbering breaks after localized edits, Abstract metrics contradict Chapter 3 tables, and citations or ablations get hallucinated. This Skill replaces ad-hoc prompting with a **3-script deterministic governance loop**:

1. **Structural Spine (`立得住`)**: Inventories chapter word/character budgets, required thesis elements, and tracks 1-to-1 alignment from Abstract -> Chapter 1 Contributions/Roadmap -> Body Chapters -> Final Conclusion/Limitations.
2. **Cross-Chapter Lock (`连得上`)**:
   - **Unified Symbol & Notation Registry**: Canonicalizes LaTeX and Unicode Greek/math symbols (`\lambda` <-> `λ`) and flags conflicting definitions across chapters (`SYMBOL_CONFLICT`).
   - **Acronym & Bilingual Terminology Lock**: Tracks first-definition chapter, use-before-definition (`ACRONYM_USED_BEFORE_DEF`), conflicting expansions (`ACRONYM_CONFLICT`), and Chinese/English translation drift (`TERM_DRIFT`).
   - **Global Numbering & Cross-Reference Auditor**: Verifies sequential `Chapter / Section X.Y / Fig. X.Y / Table X.Y / Eq. (X.Y)` numbering, chapter-prefix consistency, duplicate IDs (`DUPLICATE_ID`), gaps (`NUMBERING_GAP`), dangling references (`DANGLING_CROSS_REF`), and orphan floats.
   - **Narrative Transitions (`承上启下`)**: Checks body chapters for opening contextual bridges and closing summaries (`本章小结` / `Summary`).
3. **Surgical Editability & Ripple Analysis (`改得动`)**:
   - Auto-detects `organizer-edit-workorder.json` and sectioned working chapters (`chapters/*.md`, `*.tex`, `*.docx`).
   - Computes per-chapter unified diffs and preservation ratios against `--baseline`, flags unauthorized modifications (`OUT_OF_SCOPE_EDIT`), and identifies downstream paragraphs across other chapters referencing modified symbols, acronyms, or figure/table/section IDs (`ripple_impacts`).
4. **Strict Anti-Fabrication Verification (`查得清`)**:
   - Verifies quantitative numbers and comparative deltas against `/input/` corpus (`UNGROUNDED_NUMBER`, `FABRICATED_EXPERIMENT_OR_METRIC`).
   - Verifies BibTeX (`\cite{}`), numeric (`[1]`), author-year (`(Smith et al., 2023)`), and References entries against `/input/` bibliographies (`FABRICATED_CITATION`, `DANGLING_CITATION`).
   - Enforces verbatim `case_id`, complete `output_contract` compliance, valid source locators (`file:Lstart-Lend`, `file:pN`), and 100% synchronization between inline honesty markers (`[MISSING_IN_SOURCE:<field>]`, `[TO_BE_CONFIRMED_BY_AUTHOR]`, `[CONFLICT_IN_SOURCE:<desc>]`) and `result.json["uncertainty"]`.

## 2. Package Structure

```text
submission/
├── SKILL.md                               # Harbor Agent Skill instructions & 5-stage workflow
├── README.md                              # Documentation, dependency matrix & reuse guide
├── GITHUB_URL.txt                         # Public repository URL for submission verification
├── scripts/
│   ├── thesis_corpus_intake.py            # Script 1: Multi-format intake, workorder & pre-registry
│   ├── cross_chapter_audit.py             # Script 2: Numbering, notation, spine, diff & checkpointing
│   └── thesis_grounding_verify.py         # Script 3: Strict grounding, anti-fabrication & contract gate
├── resources/
│   ├── thesis_governance_rubric.json      # Reusable 6-axis multi-chapter thesis quality rubric
│   └── thesis_master_template.md          # Bilingual Master Outline, Notation/Acronym & Matrix templates
└── examples/
    └── minimal_example.md                 # Illustrative 4-chapter end-to-end walkthrough
```

## 3. Installation & Dependency Matrix

No external package installation is required to run the full 3-script pipeline. Optional packages and system utilities automatically accelerate PDF/DOCX extraction and visual preview rendering when present:

| Component | Baseline (Zero Dependencies) | Optional Accelerators (Auto-Detected) | Behavior When Optional Tool Absent |
| --- | --- | --- | --- |
| Core Scripts (1–3) | Python 3.8+ standard library | None required | Runs identically with full determinism |
| `.md`, `.tex`, `.txt`, `.bib`, `.ris`, `.csv`, `.json`, `.yaml` | Stdlib UTF-8 / GB18030 / CSV / JSON / Regex parsers | `pyyaml` | Full support via stdlib parsers |
| `.docx` Working Chapters | Stdlib `zipfile` + `xml.etree.ElementTree` (`word/document.xml`) | `python-docx` | Seamless fallback to stdlib ZIP+XML parser |
| `.pdf` Source Papers | Graceful degradation + honest warning | `pymupdf` (`fitz`) -> `pdfplumber` -> `pypdf` -> `pdftotext` | Tries backends in order; emits `[UNREADABLE_SOURCE]` if none available |
| Scanned / Garbled PDFs | CID/PUA garble & low-char detector (`ocr_recommended_pages`) | `tesseract` | Flags affected pages honestly for OCR or author confirmation |
| Editable Output Previews | Markdown/LaTeX text deliverables | `soffice` (LibreOffice), `xelatex`/`pdflatex`, `pdftoppm` | Skips binary preview and logs capability honestly in `uncertainty` |

## 4. Quickstart (Standalone or Harbor Runtime)

```bash
# Stage 1: Inventory corpus, workorder, symbols, acronyms, bibliography, and numeric pool
python3 /skills/weekly-skill/scripts/thesis_corpus_intake.py \
  --input-dir /input \
  --work-dir /app/work

# Stage 2 & 4: Audit multi-chapter manuscript (single file or chapter directory),
# generate unified glossaries/tables, check surgical diff & ripple impacts, and write checkpoint
python3 /skills/weekly-skill/scripts/cross_chapter_audit.py \
  --manuscript /app/output/chapters \
  --index /app/work/thesis_index.json \
  --registry /app/work/global_registry.json \
  --case-brief /app/work/case_brief.json \
  --baseline /input/chapters \
  --output /app/work/cross_chapter_audit.json \
  --glossary-out /app/output/global_glossaries_and_tables.md \
  --init-checkpoint /app/output/result.json

# Stage 5: Independent strict verification of grounding, citations, audit errors & contract
python3 /skills/weekly-skill/scripts/thesis_grounding_verify.py \
  --manuscript /app/output/chapters \
  --result-json /app/output/result.json \
  --index /app/work/thesis_index.json \
  --case-json /input/case.json \
  --audit-json /app/work/cross_chapter_audit.json \
  --glossary /app/output/global_glossaries_and_tables.md \
  --report-out /app/work/grounding_verify_report.json \
  --strict
```

## 5. Applicable Scope, Known Limitations & Failure Modes

- **Applicable Scope**: Master's/PhD dissertations, long technical reports, literature reviews, multi-chapter monographs, and advisor-comment revision workflows in Chinese, English, or bilingual Markdown/LaTeX/DOCX formats (tested cleanly from 1k to 100k+ words across sectioned chapter directories).
- **Length / Budget Ceiling**: Under Harbor's 64-call / 900s / 16,384-token-per-response envelope, Script 1 defaults to `--max-pdf-pages 200` per PDF (configurable) and marks any truncated PDF explicitly; ultra-long drafts (>60k words) should be executed chapter-by-chapter with Stage-2 early checkpointing after each chapter.
- **Known Limitations**:
  1. **Implicit semantic contradictions without numeric/cue anchors**: Script 2 catches symbol redefinitions, acronym/terminology drift, and quantitative metric contradictions deterministically; subtle prose-only logical contradictions (e.g., claiming a qualitative property in Ch. 2 and denying it in Ch. 4 with completely different vocabulary) still require LLM + author review guided by `resources/thesis_governance_rubric.json`.
  2. **Complex custom LaTeX macros**: Custom `\newcommand` aliases wrapping `\section` or `\caption` may require expanding or annotating standard Markdown/LaTeX headings for automated numbering checks.
  3. **Image-only PDFs without OCR**: When `tesseract` is absent, image-only pages are explicitly flagged `ocr_recommended_pages` rather than guessed.

## 6. Reuse & Maintenance

- All scripts accept standard CLI flags (`--input-dir`, `--work-dir`, `--manuscript`, `--baseline`, `--output`, `--strict`) with zero hardcoded paths outside user arguments, allowing direct reuse in local CI pipelines, Git pre-commit hooks, or university LaTeX/Markdown thesis repositories.
- Customize domain weights or checks by editing `resources/thesis_governance_rubric.json` and copying `resources/thesis_master_template.md` into new thesis projects.
- License & Provenance: Original standalone Python stdlib implementation designed for transparent, reproducible academic writing governance.
