# Grounded Academic Paper Writing Skill (`w4_paper_write`)

A self-contained, deterministic Harbor Agent Skill package for **source-grounded academic manuscript drafting, revision, IMRaD structuring, citation verification, and three-way fact-consistency auditing** across English, Chinese, and bilingual scientific writing workflows.

---

## 1. Core Capabilities & Design Methodology

General LLMs drafting academic papers from raw research folders routinely suffer from four failure modes: (1) fabricating missing numbers/baselines/DOIs, (2) losing numerical parity between Abstract, Results, and Tables, (3) claiming contributions in Introduction that vanish in Methods/Results or overclaiming causality on correlational findings, and (4) producing uneditable text blobs with broken cross-references.

This Skill solves all four problems through a **3-script deterministic verification pipeline** paired with machine-readable IMRaD rubrics and bilingual templates:

1. **Multi-Format Materials Intake (`scripts/manuscript_materials_intake.py`)**:
   - Ingests `/input/case.json`, `/input/task.md`, `.csv`, `.tsv`, `.json`, `.yaml`/`.yml`, `.log`, `.py`, `.bib`, `.ris`, `.md`, `.txt`, `.tex`, `.docx` (zero-dependency XML parser), `.pdf` (graceful multi-backend cascade), and image figure assets.
   - Assigns stable `file:line`, `file:row`, `file:para`, and `file:p.<page>` locators.
   - Automatically computes table summary statistics and **baseline/pairwise deltas** (`delta_abs`, `delta_pct`) so legitimate relative improvements are mathematically verified while invented deltas are rejected.
   - Audits bibliography entries for duplicates and missing fields (`author`, `year`, `title`, `venue`, `doi`), detects uncaptioned figure files, and flags **cross-file numeric conflicts**.
2. **IMRaD Cross-Section Coherence & Prose Auditor (`scripts/imrad_coherence_audit.py`)**:
   - Supports **Stage-2 early checkpointing** (`--init-checkpoint /app/output/result.json`) for Harbor 64-request / 900s budget resilience.
   - Verifies 1-to-1 alignment across **Title ↔ Abstract ↔ Introduction Contributions ↔ Methods ↔ Results ↔ Discussion ↔ Limitations ↔ Conclusion ↔ References** in English and Chinese (Markdown and LaTeX).
   - Catches Abstract-vs-Results metric drift, unsupported Introduction contributions, Methods-vs-Results metric/baseline mismatches, dangling/orphan Figure/Table/Equation references, mixed citation styles, undefined/inconsistent acronyms, cliché filler openers, superlatives, missing uncertainty reporting, and causal overclaims on correlational data.
3. **Independent Grounding & Contract Verifier (`scripts/manuscript_grounding_verify.py`)**:
   - Independently audits the final editable manuscript, `evidence_ledger.json`, and `result.json` against `materials_index.json`, `imrad_audit.json`, and `/input/case.json`.
   - Enforces **zero fabrication**: every reported percentage, decimal, sample size, hyperparameter, p-value, table cell, baseline delta, inline citation, and bibliography DOI must trace to `/input/` (or carry an explicit canonical honesty tag: `[MISSING_IN_SOURCE:<field>]`, `[NEEDS_CITATION]`, `[CONFLICT_IN_SOURCE]`, `[UNVERIFIED]`, `[UNREADABLE]`).
   - Validates verbatim `case_id` and every required `output_contract` field.

---

## 2. Package Layout

```text
submission/
├── SKILL.md                              # Harbor Skill entrypoint & 5-stage runtime workflow
├── README.md                             # Documentation, dependency matrix, reuse guide
├── GITHUB_URL.txt                        # Public GitHub repository URL (single line, LF)
├── scripts/
│   ├── manuscript_materials_intake.py    # Script 1: Multi-format intake & conflict detector
│   ├── imrad_coherence_audit.py          # Script 2: IMRaD coherence auditor & early checkpoint
│   └── manuscript_grounding_verify.py    # Script 3: Independent strict grounding & contract verifier
├── resources/
│   ├── imrad_writing_rubric.json         # Machine-readable IMRaD rubric, style & overclaim rules
│   └── imrad_manuscript_template.md      # Bilingual EN & ZH editable IMRaD templates
└── examples/
    └── minimal_example.md                # Illustrative end-to-end walkthrough (NOT a formal case)
```

---

## 3. Installation & Dependency Matrix

No third-party packages are required to run the core pipeline. All three CLI scripts operate on **Python 3.8+ standard library only** and automatically accelerate when optional packages or binaries are installed in the container:

| Capability | Baseline (Zero-Dependency Stdlib) | Optional Accelerator(s) | Behavior When Absent |
|---|---|---|---|
| CSV / TSV / JSON / MD / TXT / TEX / PY / LOG / BIB / RIS | Built-in (`csv`, `json`, `re`) | — | Full functionality |
| YAML configs (`.yaml`, `.yml`) | Built-in line-aware YAML subset parser | `PyYAML` (`yaml`) | Automatic fallback to built-in parser |
| Word documents (`.docx`) | Built-in `zipfile` + `xml.etree.ElementTree` | `python-docx` | Full paragraph, heading, table, footnote & media extraction |
| PDF documents (`.pdf`) | `pdftotext` CLI fallback | `pymupdf` (`fitz`) → `pdfplumber` → `pypdf`/`PyPDF2` | Graceful cascade; emits `[UNREADABLE:pdf_no_extractor_available]` if all absent |
| Image dimensions (`.png`/`.jpg`/`.svg`) | Built-in header/SVG parser | — | Extracts dimensions & checks caption linkage |
| Office / LaTeX visual previews | Editable `.md`/`.tex`/`.docx` always preserved | `soffice` (LibreOffice), `pdflatex`/`xelatex`, `pdftoppm` | Logs honest note in `result.json["uncertainty"]` |

To install optional accelerators locally (optional):

```bash
pip install pymupdf pdfplumber pypdf pyyaml
```

---

## 4. Quickstart (Harbor Runtime or Local)

```bash
# 1. Index all source materials under /input
python3 /skills/weekly-skill/scripts/manuscript_materials_intake.py \
  --input-dir /input \
  --work-dir /app/work

# 2. Initialize Stage-2 early checkpoint for /app/output/result.json
python3 /skills/weekly-skill/scripts/imrad_coherence_audit.py \
  --materials-index /app/work/materials_index.json \
  --case-brief /app/work/case_brief.json \
  --init-checkpoint /app/output/result.json \
  --output /app/work/imrad_audit.json

# 3. Draft/revise /app/output/manuscript.md + /app/output/evidence_ledger.json
#    following resources/imrad_manuscript_template.md & resources/imrad_writing_rubric.json

# 4. Audit IMRaD cross-section coherence & academic prose quality
python3 /skills/weekly-skill/scripts/imrad_coherence_audit.py \
  --manuscript /app/output/manuscript.md \
  --materials-index /app/work/materials_index.json \
  --case-brief /app/work/case_brief.json \
  --rubric /skills/weekly-skill/resources/imrad_writing_rubric.json \
  --output /app/work/imrad_audit.json \
  --strict

# 5. Run final independent zero-fabrication & output_contract verification
python3 /skills/weekly-skill/scripts/manuscript_grounding_verify.py \
  --manuscript /app/output/manuscript.md \
  --materials-index /app/work/materials_index.json \
  --result-json /app/output/result.json \
  --case-json /input/case.json \
  --evidence-ledger /app/output/evidence_ledger.json \
  --imrad-audit /app/work/imrad_audit.json \
  --output /app/work/verification_report.json \
  --strict
```

---

## 5. Limitations & Honest Boundaries

- **No External Web Lookup**: Bibliography verification validates against `/input/` files only. External DOI resolution or checking claims against papers whose full text is absent from `/input/` is honestly marked `[UNVERIFIED]` for human review.
- **Scanned Figures & Plots**: The stdlib image inspector verifies image presence and pixel dimensions, not plot pixel data; uncaptioned images are explicitly flagged `[MISSING_IN_SOURCE:figure_caption_*]` rather than guessed.
- **Complex Multi-Step Derived Math**: Script 1 automatically verifies raw numbers, column stats (`min`/`max`/`mean`/`std`), row counts, and pairwise/baseline absolute & percentage deltas. Custom multi-formula derived quantities not listed in `/input/` should either be logged into a computation note or documented in `evidence_ledger.json`.
- **Discipline Customization**: Default rules cover general STEM, biomedical, computer science, and social science IMRaD conventions in English and Chinese. Venue-specific section orderings or custom prose rules can be adapted directly by editing `resources/imrad_writing_rubric.json` without changing any Python code.

---

## 6. Reuse & Adaptation Guide

- **Custom Venues / Journals**: Edit `resources/imrad_writing_rubric.json` (`imrad_sections`, `citation_styles`, `prose_quality_patterns`) and pass `--rubric <custom_rubric.json>` to `imrad_coherence_audit.py`.
- **Standalone CI Gate for Existing Drafts**: Point `--input-dir` at a research project's `data/` + `refs/` folder and run Scripts 1 → 2 → 3 against any `.md` or `.tex` manuscript to catch numeric drift, dangling figures, or broken citations before journal submission.
- **Bilingual Revision & Localization**: Use Template A (EN) and Template B (ZH) in `resources/imrad_manuscript_template.md` while keeping the same `materials_index.json` so both language versions pass identical numeric and citation grounding gates.
