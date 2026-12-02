# `w2-logic-review` — Scientific Paper Logic & Argumentation Review Skill

A self-contained, deterministic-backed Harbor Agent Skill for **论文逻辑与论证审查 (Scientific Paper Logic & Argumentation Review)**. It grounds every reported logical gap to exact sentence/table locators and verbatim quotes, distinguishes verified defects from calibrated limitations and protected contexts (cited prior work, intentional controls, declared hypotheticals), calibrates severity on three explicit axes, generates sentence-level actionable revisions, and enforces a strict anti-hallucination and zero-planted-defect verification pass.

---

## 1. Package Structure

```text
submission/
├── SKILL.md                             # Main Harbor Agent Skill instructions & 4-stage workflow
├── README.md                            # Architecture, installation, usage, methodology, limitations
├── GITHUB_URL.txt                       # Public repository reference URL
├── scripts/
│   ├── argument_graph_extract.py        # Script 1: Multi-format ingestion & 9-node argument spine indexer
│   ├── logic_chain_audit.py             # Script 2: Deterministic logic/consistency auditor & early checkpoint
│   └── logic_review_verify.py           # Script 3: Quote/locator grounding, calibration & contract verifier
├── resources/
│   ├── argument_audit_rubric.json       # Reusable 6-dimension, 4-category, 3-axis severity & guardrail schema
│   └── logic_review_template.md         # Reusable Markdown report & revision plan template
└── examples/
    └── minimal_example.md               # Illustrative end-to-end input, commands, and output (non-official)
```

---

## 2. Requirements & Dependency Matrix

### Zero-Dependency Baseline (Always Available)
- **Python 3.8+ Standard Library only** (`argparse`, `csv`, `hashlib`, `html`, `json`, `os`, `re`, `shutil`, `subprocess`, `tempfile`, `xml.etree.ElementTree`, `zipfile`, `zlib`).
- Supports `.md`, `.txt`, `.tex`/`.latex`, `.xml`/`.jats`, `.html`, `.docx`, `.csv`, `.tsv`, `.json`, plus basic uncompressed/FlateDecode `.pdf` fallback out of the box with zero `pip install` steps.

### Optional Accelerators (Auto-Detected with Graceful Fallback)

| Accelerator | Role | Install / System Package | Fallback When Absent |
|---|---|---|---|
| `pymupdf` (`fitz`) | Fast, high-fidelity PDF text extraction | `pip install pymupdf` | Falls back to `pdfplumber` -> `pypdf` -> `pdftotext` -> stdlib PDF stream parser |
| `pdfplumber` | Structured PDF text & layout extraction | `pip install pdfplumber` | Falls back to `pypdf` -> `pdftotext` -> stdlib PDF stream parser |
| `pypdf` / `PyPDF2` | Pure-Python PDF text extraction | `pip install pypdf` | Falls back to `pdftotext` -> stdlib PDF stream parser |
| `pdftotext` | Poppler CLI PDF text extraction | `apt-get install poppler-utils` | Falls back to stdlib PDF stream parser |
| `pdftoppm` + `tesseract` | Per-page OCR fallback for scanned PDFs | `apt-get install poppler-utils tesseract-ocr tesseract-ocr-chi-sim` | Marks image-only pages as `[UNREADABLE]` in `unchecked_items` & `uncertainty` |

---

## 3. Quickstart (Standalone or Harbor Container)

```bash
# Stage 1: Extract argument graph, tables, locators, and case contract
python3 scripts/argument_graph_extract.py \
  --input-dir /input \
  --work-dir /app/work \
  --case-json /input/case.json \
  --task-md /input/task.md

# Stage 2: Run deterministic logic-chain audit + write early partial result.json checkpoint
python3 scripts/logic_chain_audit.py \
  --argument-index /app/work/argument_index.json \
  --case-brief /app/work/case_brief.json \
  --out /app/work/logic_audit.json \
  --rubric resources/argument_audit_rubric.json \
  --init-checkpoint /app/output/result.json

# Stage 3: Agent synthesizes final /app/output/result.json and /app/output/logic_review_report.md
#          using /app/work/logic_audit.json, /app/work/argument_index.json, and resources/logic_review_template.md

# Stage 4: Strict verification of verbatim quotes, locators, actionability, calibration, and output_contract
python3 scripts/logic_review_verify.py \
  --argument-index /app/work/argument_index.json \
  --logic-audit /app/work/logic_audit.json \
  --result-json /app/output/result.json \
  --report-md /app/output/logic_review_report.md \
  --case-json /input/case.json \
  --out /app/work/verify_report.json \
  --strict
```

---

## 4. Methodology & Design Innovations

This Skill directly solves the **seven documented failure modes** of baseline LLM reviewers:

1. **No Impressionistic Summaries**: Script 1 builds a complete 9-node structural argument spine (`research_questions`, `hypotheses`, `method_assumptions`, `evidence_items`, `findings`, `conclusions`, `contributions`, `limitations`, `discourse_markers`) and structured tables before any prose judgment is made.
2. **Sentence-Level Verifiable Locators**: Every sentence and table gets a deterministic locator (`source_id`, `section_id`, `page`, `paragraph_id`, `sentence_id`/`table_id`, `line_start-line_end`, `char_span`). Script 3 rejects coarse section-only locators (`COARSE_LOCATOR_ONLY`).
3. **Epistemic Attribution Protection (Anti-False-Positive Engine)**: Script 1 classifies every sentence into `author_claim`, `cited_other`, `hypothetical_assumption`, `intentional_control`, or `limitation_caveat`, and classifies table rows into `proposed_method`, `baseline_or_entry`, or `intentional_control`. Script 2 protects third-party views, intentional controls/ablations, and declared hypotheticals from being misflagged as author self-contradictions (logging them in `suppressed_false_positives`), and Script 3 blocks attribution misreads (`FALSE_POSITIVE_ATTRIBUTION_MISREAD`).
4. **Explainable 3-Axis Severity Calibration**: Every finding must justify severity across `affects_main_conclusion`, `remediability`, and `affects_reproducibility_or_validity` instead of flattening every flaw to "medium".
5. **Sentence-Level Actionable Revisions**: Script 3 rejects generic boilerplate advice (`"建议补充论证"`, `"建议加强逻辑"`, `"improve the logic"`) and enforces specific sentence locators and concrete edit or evidence actions.
6. **Full-Document Coverage & Truncation Honesty**: Script 1 tracks page counts, empty/scanned pages, OCR pages, CID/PUA glyph garbling, truncation markers, and missing core sections; Script 3 fails any report that hides incomplete coverage (`UNREPORTED_COVERAGE_GAP`).
7. **Zero-Planted-Defect Verification & Reproducible Audit Trail**: All intermediate JSON artifacts remain under `/app/work/`, and Script 3 catches forced reject verdicts on clean papers (`FORCED_REJECT_ON_CLEAN_PAPER`) as well as fabricated quotes (`HALLUCINATED_OR_MISMATCHED_QUOTE`) or fabricated numbers (`FABRICATED_NUMERIC_EVIDENCE`).

---

## 5. Known Limitations & Honest Boundaries

- **External cited literature**: When cited papers are not bundled inside `/input/`, external citation fidelity is transparently tagged `[UNVERIFIED_EXTERNAL_REF]` under `needs_review_items` rather than guessed.
- **Image-embedded plots & tables**: Text-based parsers extract vector/text tables and captions cleanly, but numerical values drawn solely inside raster figures cannot be reliably read without figure-digitization tools and are surfaced via `[NEEDS_VERIFICATION]` / `[UNREADABLE]`.
- **Subtle domain-specific math/theory proofs**: Deterministic Script 2 catches structural gaps, missing proofs for claimed contributions, dropped assumptions, and circularity cues; deep domain-specific theorem checking relies on Stage 3 agent reasoning anchored by Stage 4 quote/locator verification.
- **Out-of-scope tasks**: Prose polishing, plagiarism detection, bibliography punctuation formatting, raw-data statistical recomputation, and venue strategy are intentionally excluded.

---

## 6. Reusing the Assets Outside This Challenge

- **`resources/argument_audit_rubric.json`**: Import directly into custom peer-review pipelines, journal screening checklists, or LLM-as-judge benchmarks to enforce the 6-dimension / 4-category / 3-axis severity taxonomy and false-positive guardrails.
- **`resources/logic_review_template.md`**: Drop-in Markdown review template for research groups, thesis committees, or automated pre-submission CI checks.
- **CLI scripts (`scripts/*.py`)**: All three scripts are path-agnostic, accept explicit CLI arguments, support both English and Chinese manuscripts, and can be integrated directly into CI/CD or local manuscript pre-submission workflows.
