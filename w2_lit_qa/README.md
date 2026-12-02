# Literature Intelligent Q&A Skill (`w2_lit_qa` / `literature-qa`)

- **Version**: `1.0.0`
- **Challenge**: Bohrium AI Product Challenge — Reading 04 (`challenge-15c85674`, `w2_lit_qa`)
- **License / Reuse**: Self-contained, domain-general scientific literature Q&A workflow reusable across STEM domains (Materials & Mechanical Engineering, Computer Science & Machine Learning, Environmental Engineering & Photocatalysis, Physics, Chemistry, Biomedical Engineering, etc.).

---

## 1. Overview & Target Users

This Skill enables an AI Agent to answer scientific questions strictly from supplied literature while providing **auditable paragraph/table/page locators, verbatim source quotes, preserved experimental conditions, conflict disclosures, and honest abstentions**.

- **Target Users**: Researchers performing rapid evidence-checked literature reading, peer reviewers verifying claims against tables/methods, systematic review teams, and automated scientific QA agents.
- **Supported Input Formats**: Structured Harbor `/input/case.json` (preserving exact `paragraph_id`s), `/input/task.md`, PDF (`.pdf`), JATS XML (`.xml`/`.nxml`), LaTeX (`.tex`), Markdown (`.md`), Plain Text (`.txt`), DOCX (`.docx`), CSV/TSV (`.csv`/`.tsv`), and generic JSON (`.json`).

---

## 2. Package Structure & Dependency Matrix

```text
submission/
├── SKILL.md                             # Authoritative agent execution protocol & Harbor runtime contract
├── README.md                            # Usage, methodology, dependency matrix, limitations & reuse guide
├── GITHUB_URL.txt                       # Public repository reference URL
├── scripts/
│   ├── lit_qa_index.py                  # Script 1: Multi-format parser, garble/scanned detector & locator indexer
│   ├── evidence_retrieve_rank.py        # Script 2: Hybrid BM25 + bilingual STEM + multi-hop retriever, conflict/abstention analyzer & checkpointer
│   └── qa_grounding_verify.py           # Script 3: Strict grounding, quote, numeric, locator, abstention & contract auditor
├── resources/
│   ├── qa_rubric.json                   # Reusable answerability taxonomy, Harbor status enums & grounding rules
│   ├── qa_answer_template.md            # Evidence-anchored Markdown Q&A report template
│   └── bilingual_sci_terms.json         # Cross-disciplinary STEM ZH->EN retrieval lexicon
└── examples/
    └── minimal_example.md               # Clearly labeled illustrative synthetic end-to-end example
```

### Dependency & Accelerator Matrix

| Component | Requirement | Fallback Behavior When Unavailable |
|---|---|---|
| **Python 3.8+ (tested on 3.12 / 3.14)** | **Required (stdlib only)** | Core indexing (`case.json`, JATS XML, LaTeX, Markdown, TXT, DOCX, CSV/TSV), hybrid retrieval, conflict detection, negative-search abstention, and grounding verification all run with **zero external packages**. |
| `pymupdf` (`fitz`) | Optional (PDF) | Falls back sequentially to `pdfplumber` -> `pypdf`/`PyPDF2` -> `pdftotext` -> pure-stdlib PDF stream parser. |
| `pdfplumber` / `pypdf` / `pdftotext` | Optional (PDF) | Graceful cascade; never crashes if absent. |
| `pdftoppm` + `tesseract` | Optional (Scanned PDF OCR) | If unavailable on scanned/image-only pages, flags the page `readable: false` (`scanned_no_ocr`) so the agent honestly reports `[UNREADABLE]`. |

No external network access or runtime `pip install` is required.

---

## 3. Quickstart

### A. Harbor Container Execution

```bash
SKILL_DIR="/skills/literature-qa"
[ -d "$SKILL_DIR/scripts" ] || SKILL_DIR="/skills/weekly-skill"

# Stage 1: Parse & index supplied inputs
python3 -B "$SKILL_DIR/scripts/lit_qa_index.py" \
  --input-dir /input \
  --out-index /app/work/qa_index.json \
  --out-brief /app/work/case_brief.json

# Stage 2: Retrieve multi-hop evidence, detect conflicts/abstentions & write early checkpoint
python3 -B "$SKILL_DIR/scripts/evidence_retrieve_rank.py" \
  --index /app/work/qa_index.json \
  --lexicon "$SKILL_DIR/resources/bilingual_sci_terms.json" \
  --top-k 8 \
  --out /app/work/evidence_bundle.json \
  --init-checkpoint /app/output/result.json

# Stage 3: Agent synthesizes grounded /app/output/result.json and /app/output/qa_answers.md

# Stage 4: Strict verification before submission
python3 -B "$SKILL_DIR/scripts/qa_grounding_verify.py" \
  --index /app/work/qa_index.json \
  --result /app/output/result.json \
  --report /app/output/qa_answers.md \
  --case-json /input/case.json \
  --evidence /app/work/evidence_bundle.json \
  --out /app/work/verify_report.json \
  --strict
```

### B. Local Standalone Usage

Replace `/input`, `/app/work`, and `/app/output` with any local directories, or pass explicit files via `--source /path/to/paper.pdf --questions /path/to/questions.md`.

---

## 4. Methodology & Improvements Over a Baseline Agent

A baseline ("whiteboard") LLM agent reading a long English scientific paper to answer multi-part Chinese questions systematically exhibits six failure modes. This Skill counters each one with deterministic tooling:

| Baseline Failure Mode | Deterministic Mechanism in This Skill | Expected Gain & Boundary |
|---|---|---|
| **1. Cross-lingual retrieval misses** (Chinese question vs English paper) | `evidence_retrieve_rank.py` combines BM25, exact-anchor matching (numbers, units, chemical/model symbols, Table/Fig IDs), section-intent priors, and a curated STEM `bilingual_sci_terms.json` lexicon (plus optional agent `--query-expansions`). | Reduces multi-turn scanning and improves recall on Methods/Tables; rare domain jargon outside the lexicon can be added via `--query-expansions`. |
| **2. Dropped sub-questions in compound prompts** | Automatic compound question decomposition (`Q1.1`, `Q1.2`, ...) retrieves and scores evidence per sub-question independently before merging. | Prevents partial answers from silently skipping trailing "是否/以及/并说明" clauses. |
| **3. Missing experimental conditions / table cross-references** | `lit_qa_index.py` extracts `cross_refs` (`Table N`, `Fig. N`, `Section X.Y`, `Eq. (k)`), and Script 2 executes **Hop-2 cross-reference expansion** to pull referenced tables/sections alongside narrative hits. | Ensures numbers from Results are always paired with experimental conditions and comparators. |
| **4. Silent smoothing of internal paper contradictions** | Cross-passage numeric discrepancy & polarity conflict detector flags matching-unit/shared-context contradictions across distinct passages (e.g., Abstract vs Table 2). | Surfaces `[CONFLICT_IN_SOURCE]` alerts for human-auditable disclosure; heuristic alerts still require agent confirmation that conditions match. |
| **5. Hallucinating answers to unanswerable questions** | Full-document negative-search probe scans **all** readable passages and attaches a `negative_search_receipt` (`document_hits: 0`) when requested concepts are absent. | Distinguishes true `[NOT_REPORTED]` absence from shallow retrieval misses; Script 3 rejects unsubstantiated `"answered"` claims lacking abstention markers. |
| **6. Quote drift, metric drift, and fabricated PDF page numbers** | `qa_grounding_verify.py` verifies every `paragraph_id`, verbatim `quote`, exact PDF `page` (forbidding fabricated pages on non-PDF inputs), numeric/unit/p-value traceability, `case_id`, and `output_contract`. | Catches locator/quote/number hallucinations before final delivery; cannot verify claims requiring unprovided figure pixels or external literature. |

> **Verification Honesty Note**: Formal evaluation cases, baseline ("whiteboard") runs, and official scores are executed and graded exclusively by the Bohrium Harbor platform. This package ships **no** pre-baked formal answers or whiteboards and does not claim pre-verified formal benchmark scores. All bundled examples and local regression tests use clearly labeled synthetic inputs.

---

## 5. Abstention, Conflict & Epistemic Policy

Defined formally in `resources/qa_rubric.json`:

1. **Four Official Harbor Status Values**: `answered`, `partial`, `insufficient_evidence`, `input_error`.
2. **Five Answerability Classes**: `directly_answered`, `synthesized_multi_span`, `conflicting_evidence`, `unanswerable_not_reported`, `unreadable_source`.
3. **Five Canonical Honesty Markers**:
   - `[NOT_REPORTED]` — requested fact/parameter absent from the supplied material.
   - `[UNVERIFIABLE]` — requires external sources, raw data, supplementary files, or figure pixel inspection not supplied.
   - `[UNREADABLE]` — relevant passage/page is garbled (CID/PUA/`U+FFFD`) or image-only without OCR.
   - `[CONFLICT_IN_SOURCE]` — genuine contradiction between two or more spans in the supplied material.
   - `[DERIVED]` — arithmetic difference/ratio computed strictly from cited raw source numbers (`kind: "inferred"`).
4. **Epistemic Separation**: Every claim sets `kind` to `"reported"` or `"inferred"` and optionally records `epistemic_basis` (`empirical_result`, `author_interpretation`, or `agent_inference`) so empirical measurements are never conflated with authors' hypotheses or agent inferences.

---

## 6. Self-Check & Acceptance Criteria

Before finalizing any run, verify:
- `lit_qa_index.py` exits `0` and `case_brief.json` accurately reflects `case_id`, `paper_id`, `material_version`, and all questions.
- `evidence_retrieve_rank.py` exits `0` and writes both `evidence_bundle.json` and the Stage-2 checkpoint.
- `qa_grounding_verify.py --strict` exits `0` (`[VERIFY_PASS]`, `error_count == 0`, `warning_count == 0`).
- `/app/output/result.json` contains no leftover `checkpoint_stage2_retrieval` placeholder and matches every `output_contract` requirement.

---

## 7. Known Limitations & Reuse Guide

- **Known Limitations**:
  - Does not perform visual chart digitizing or image pixel reading; if a metric appears only inside a plot curve with no text/table value, the Skill honestly reports `[UNVERIFIABLE]`.
  - Pure-stdlib PDF fallback covers uncompressed/FlateDecode text streams only; complex CFF/CID-encoded PDFs work best when `pymupdf` or `pdftotext` is present, and scanned PDFs require `pdftoppm + tesseract` (otherwise honestly flagged `[UNREADABLE]`).
  - Conflict detection is a deterministic lexical+unit heuristic; nuanced semantic contradictions without shared metric units still rely on the agent's careful reading of the retrieved passages.
- **Reuse & Customization**:
  - Add discipline-specific ZH->EN terminology to `resources/bilingual_sci_terms.json` (e.g., biomedical, finance, law) without changing any Python script.
  - Customize `resources/qa_answer_template.md` for lab reading logs or peer-review memos while keeping `qa_grounding_verify.py` as an automated fact-check gate.
  - Adapt `resources/qa_rubric.json` as a standalone QA evaluation rubric in other Harbor or local pipelines.
