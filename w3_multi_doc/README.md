# Multi-Document Scientific Comparison & Synthesis Skill (`multi-doc-synthesis-matrix`)

A self-contained, deterministic, audit-verified Agent Skill for **multi-document scientific paper comparison and integration** (`多文档比较与整合`). It turns heterogeneous collections of scientific papers (`.pdf`, `.json`, `.xml`/JATS, `.md`, `.txt`, `.tex`, `.docx`, `.csv`/`.tsv`, `.html`) into unified, provenance-locked comparison matrices with two-level comparability gating, conflict attribution, and automated anti-contamination verification.

## 1. Directory Layout

```text
.
├── SKILL.md                                  # Agent runtime contract, 4-stage workflow & boundary rules
├── README.md                                 # Installation, methodology, usage & reuse guide
├── GITHUB_URL.txt                            # Public repository link
├── scripts/
│   ├── multi_doc_intake.py                   # Stage 1: Multi-format parser, dedup & signal indexer
│   ├── cross_doc_matrix_engine.py            # Stage 2: Common-field matrix, comparability gate & checkpoint
│   └── synthesis_grounding_verify.py         # Stage 4: Anti-contamination, locator, pooling & contract verifier
├── resources/
│   ├── comparison_rubric.json                # Reusable 9-field schema, 8 comparability axes & rules
│   └── synthesis_matrix_template.md          # Reusable Markdown comparison & conflict-ledger template
└── examples/
    └── minimal_example.md                    # Illustrative synthetic 3-paper walkthrough
```

## 2. Requirements & Dependency Matrix

The entire 3-script pipeline runs on **Python 3.8+ standard library with zero required third-party packages**. Optional PDF/OCR tools act as automatic graceful accelerators when present in the environment:

| Capability | Baseline (Zero Dependencies) | Optional Accelerators (Auto-Detected Fallback Order) |
|---|---|---|
| JSON / JATS XML / Markdown / TXT / LaTeX / DOCX / CSV / TSV / HTML | Python 3.8+ stdlib (`json`, `xml.etree.ElementTree`, `zipfile`, `csv`, `html.parser`, `re`) | None needed |
| Native PDF text & table extraction | Graceful `[UNREADABLE]` tagging if no PDF backend installed | `pymupdf` (`fitz`) -> `pdfplumber` -> `pypdf` / `PyPDF2` -> `pdftotext` (poppler-utils) |
| Scanned / garbled PDF page OCR | Explicit `[OCR_REQUIRED]` / `[UNREADABLE]` per-page tagging | `pdftoppm` + `tesseract` (enabled with `--ocr-fallback`) |
| Comparability gate, conflict engine & grounding verifier | 100% Python stdlib | None needed |

### Installation (Local / Non-Harbor Reuse)

```bash
# No pip install required for stdlib baseline:
python3 --version  # >= 3.8

# Optional PDF accelerators (only if parsing raw PDFs locally):
pip install pymupdf pdfplumber pypdf
```

In Harbor runtime, the Skill is installed automatically at `/skills/weekly-skill/`.

## 3. Quickstart (End-to-End CLI Pipeline)

```bash
# Stage 1: Parse inputs, deduplicate same-paper copies, index paragraphs & signals
python3 scripts/multi_doc_intake.py \
  --input-dir /input \
  --work-dir /app/work \
  --ocr-fallback \
  --verbose

# Stage 2: Build common-field matrix, comparability audit, conflict ledger & early checkpoint
python3 scripts/cross_doc_matrix_engine.py \
  --corpus-index /app/work/corpus_index.json \
  --case-brief /app/work/case_brief.json \
  --dimensions-file resources/comparison_rubric.json \
  --out-json /app/work/comparison_matrix.json \
  --out-md /app/work/comparison_matrix.md \
  --init-checkpoint /app/output/result.json

# Stage 3: Refine /app/output/result.json and /app/output/synthesis_report.md
#          using resources/synthesis_matrix_template.md (respecting all comparability gates)

# Stage 4: Strictly verify attribution, quotes, locators, pooling rules & output_contract
python3 scripts/synthesis_grounding_verify.py \
  --corpus-index /app/work/corpus_index.json \
  --matrix-json /app/work/comparison_matrix.json \
  --result-json /app/output/result.json \
  --case-json /input/case.json \
  --synthesis-md /app/output/synthesis_report.md \
  --out-report /app/work/verification_report.json \
  --strict
```

### Incremental Paper Addition (Reuse Without Redoing Full Table)

To add a newly published paper later without re-indexing your existing corpus:

```bash
python3 scripts/multi_doc_intake.py --input-dir ./new_paper_dir --work-dir ./work_new
python3 scripts/cross_doc_matrix_engine.py \
  --corpus-index /app/work/corpus_index.json \
  --append-index ./work_new/corpus_index.json \
  --case-brief /app/work/case_brief.json \
  --out-json /app/work/comparison_matrix.json \
  --out-md /app/work/comparison_matrix.md
```

## 4. Methodology: Addressing the Four Core Literature-Synthesis Pitfalls

1. **Common-Field Alignment (`对得齐`)**: Standardizes every paper onto 9 core fields (`research_question`, `method_paradigm`, `dataset_or_cohort`, `material_and_pollutant`, `evaluation_protocol`, `metric_and_unit`, `main_findings`, `assumptions_conditions`, `limitations`) plus any workorder-specific fields from `/input/comparison-workorder.json`.
2. **Anti-Contamination & Strict Per-Document Provenance (`填得准` & `查得回`)**:
   - Every cell carries `(source_document_id, paragraph_id, locator_scheme, quote)`.
   - `pdf_page` is populated **only** for genuine PDF files (`locator_scheme == "pdf_page"`).
   - `synthesis_grounding_verify.py` cross-checks every numeric value+unit and verbatim quote against the row's owning paper — catching cross-document leakage where Paper B's metric is accidentally placed in Paper A's row (`CROSS_DOC_METRIC_CONTAMINATION` / `CROSS_DOC_MISATTRIBUTION`).
3. **Two-Level Comparability Gating (`说得清`)**:
   - Pairwise tests across 8 explicit axes (`task`, `dataset_or_cohort`, `material`, `pollutant`, `metric`, `units`, `evaluation_protocol`, `budget`).
   - Distinguishes convertible same-family units (`ms` vs `s`, `h-1` vs `min-1`) from incommensurable units (`%` vs `mg/g`).
   - Partitions the corpus into `comparable_clusters` and explicitly blocks quantitative pooling across unlike datasets, dyes/pollutants, metrics, or units (`ILLEGAL_INCOMPARABLE_POOLING`).
4. **Same-Paper Multi-Format Deduplication & Conflict Attribution**:
   - Merges duplicate formats/versions of the same paper via normalized content SHA-256, DOI, title overlap, and 5-gram shingle Jaccard (`SAME_PAPER_MULTI_FORMAT_NOT_CORROBORATION`) so duplicate files never inflate independent study counts.
   - Separates `direct_contradiction_same_setting`, `conditional_divergence_different_setting`, and `[UNATTRIBUTABLE_CONFLICT]`.

## 5. Scope, Limitations & Self-Audit

- **Intended Scope**: Multi-document comparison of 2–20 scientific papers across empirical CS/ML, materials/chemistry/environmental science, and clinical/experimental research.
- **Known Limitations**:
  - Stage 1/2 regex-based signal extractors capture structured metrics, units, datasets, materials, pollutants, and common experimental conditions deterministically, but nuanced implicit assumptions or complex multi-panel plot trends still benefit from Stage-3 analytical reading (always validated afterward by Stage 4).
  - Scanned PDF figures without machine-readable text cannot be read numerically unless OCR or vision inspection succeeds; the pipeline honestly emits `[UNREADABLE]` / `[OCR_REQUIRED]` instead of guessing.
  - Lexical out-of-scope screening (`[OUT_OF_SCOPE_CANDIDATE]`) is conservative and heuristic; reviewers should confirm before excluding a cross-disciplinary paper.
- **Extensibility**: Edit `resources/comparison_rubric.json` to add domain-specific fields (or supply them in `/input/comparison-workorder.json`) and reuse `resources/synthesis_matrix_template.md` across projects.

## 6. Maintenance & Provenance

- Package format: Harbor Agent Skill (`<= 50` UTF-8 LF text files, zero binaries, zero symlinks).
- Public repository: see `GITHUB_URL.txt`.
