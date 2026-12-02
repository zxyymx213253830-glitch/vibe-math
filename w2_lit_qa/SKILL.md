---
name: literature-qa
description: >-
  Grounded scientific literature question-answering workflow for reading supplied papers
  (structured case JSON, PDF, JATS XML, LaTeX, Markdown, TXT, DOCX, CSV/TSV), synthesizing
  multi-span cross-section evidence with exact locators and verbatim quotes, disclosing internal
  source conflicts, and enforcing strict abstention ([NOT_REPORTED], [UNVERIFIABLE], [UNREADABLE])
  on unsupported or unreadable questions.
---

# Literature Intelligent Q&A Skill (`w2_lit_qa` / `literature-qa`, v1.0.0)

## 1. Purpose & Applicability

This Skill guides an agent through **reading supplied scientific literature and questions -> deterministic indexing & bilingual multi-hop evidence retrieval -> grounded question-by-question synthesis -> automated grounding & contract verification**.

- **Core guarantee**: Every factual claim traces to an exact source locator (`paper_id`/`source_id`, `paragraph_id`, `section_id`, optional `table_id`/`figure_id`, and `page` **only** for genuine PDF inputs) and a verbatim quote verified against the indexed text.
- **Strict closed-world scope**: Answer **only** from the materials supplied under `/input/`. Never invent external facts, browse the web, assume unprovided supplementary files, or read image pixels when only captions/text are supplied.
- **Strict abstention & conflict discipline**: Explicitly disclose missing information (`[NOT_REPORTED]` / `[UNVERIFIABLE]`), unreadable/garbled inputs (`[UNREADABLE]`), and internal paper contradictions (`[CONFLICT_IN_SOURCE]`) rather than guessing or silently smoothing discrepancies.

---

## 2. Harbor Runtime Contract (Non-Negotiable)

| Contract Item | Specification |
|---|---|
| **Inputs** | `/input/case.json` (`case_id`, `paper_id`, `material_version`, paragraphs/sections/tables/figures/references, `questions`, optional `output_contract`), `/input/task.md`, and any supplied source files under `/input/` (`.pdf`, `.tex`, `.md`, `.txt`, `.xml`/JATS, `.json`, `.csv`/`.tsv`, `.docx`). Read actual files; never assume content from filenames or titles. |
| **Skill Mount Path** | Platform mounts this Skill at `/skills/literature-qa` (or `/skills/weekly-skill`). Resolve dynamically at runtime:<br>`SKILL_DIR="/skills/literature-qa"; [ -d "$SKILL_DIR/scripts" ] || SKILL_DIR="/skills/weekly-skill"` |
| **Scratch Workspace** | `/app/work/` (`qa_index.json`, `case_brief.json`, `evidence_bundle.json`, `verify_report.json`). |
| **Primary Deliverables** | 1) `/app/output/result.json` (authoritative structured output with verbatim `case_id`, `paper_id`, `material_version`, all `answers[]`, `coverage`, `sources`, `uncertainty`, `change_records`, and any `output_contract` required fields).<br>2) `/app/output/qa_answers.md` (human-readable grounded Q&A report following `$SKILL_DIR/resources/qa_answer_template.md`). |
| **Runtime Environment** | Zero external runtime dependencies required (pure Python 3.8+ / 3.12 stdlib baseline). Optional PDF/OCR accelerators (`pymupdf`, `pdfplumber`, `pypdf`, `pdftotext`, `pdftoppm + tesseract`) are auto-detected with graceful fallback. Do not install packages at evaluation time. |
| **Budget Discipline** | Official DSH budget: **64 model requests / 16,384 output tokens / 900s** (also fits comfortably within 32 requests / 600s). Run Stage 1–2 in the first 2–3 turns and **always write the Stage-2 early checkpoint** to `/app/output/result.json` before drafting full answers. |
| **Integrity** | Never pre-bake formal case answers, fabricate execution logs, write to grading directories, or claim unverified metrics. |

---

## 3. Bundled Scripts & Reusable Resources

Resolve `SKILL_DIR` first (supports `/skills/literature-qa` and `/skills/weekly-skill`):

```bash
SKILL_DIR="/skills/literature-qa"
[ -d "$SKILL_DIR/scripts" ] || SKILL_DIR="/skills/weekly-skill"
```

- **Script 1 (`$SKILL_DIR/scripts/lit_qa_index.py`)**: Multi-format parser & indexer for `/input/case.json`, `/input/task.md`, and raw source files. Preserves verbatim `paragraph_id` from `case.json`, performs column-aware PDF parsing, flags CID/PUA/`U+FFFD` garbling and scanned pages (with optional `pdftoppm + tesseract` OCR), emits `page` **only** for genuine PDFs, and writes `/app/work/qa_index.json` + `/app/work/case_brief.json`.
- **Script 2 (`$SKILL_DIR/scripts/evidence_retrieve_rank.py`)**: Deterministic hybrid BM25 + bilingual STEM lexicon + exact-anchor (numbers, units, chemical/model symbols, acronyms, table/figure IDs) + Hop-2 cross-reference retriever. Decomposes compound questions into atomic sub-questions, flags cross-passage numeric/polarity conflicts, runs full-document negative-search abstention probes, and initializes the Stage-2 checkpoint via `--init-checkpoint /app/output/result.json`.
- **Script 3 (`$SKILL_DIR/scripts/qa_grounding_verify.py`)**: Strict verifier auditing `/app/output/result.json` and `/app/output/qa_answers.md` against `qa_index.json`, `/input/case.json`, and `evidence_bundle.json` (verbatim identifiers & `output_contract`, locator existence, no fabricated PDF pages on non-PDFs, verbatim quote match, numeric/unit/p-value traceability, abstention honesty, and conflict disclosure).
- **Reusable Resources**:
  - `$SKILL_DIR/resources/qa_rubric.json` — canonical answerability taxonomy, Harbor status enums, epistemic basis rules, and honesty markers.
  - `$SKILL_DIR/resources/qa_answer_template.md` — structured Markdown template for `/app/output/qa_answers.md`.
  - `$SKILL_DIR/resources/bilingual_sci_terms.json` — general cross-disciplinary STEM ZH->EN retrieval lexicon.

---

## 4. Standard 4-Stage Execution Workflow

Follow these four stages in order. Total typical footprint: **6–10 model requests**.

### Stage 1: Parse & Index All Supplied Inputs (Turns 1–2)

Run Script 1 to parse `/input/case.json`, `/input/task.md`, and any extra source files under `/input/`:

```bash
python3 -B "$SKILL_DIR/scripts/lit_qa_index.py" \
  --input-dir /input \
  --out-index /app/work/qa_index.json \
  --out-brief /app/work/case_brief.json
```

*(Explicit path equivalents: `/skills/literature-qa/scripts/lit_qa_index.py` or `/skills/weekly-skill/scripts/lit_qa_index.py`.)*

Inspect `/app/work/case_brief.json` immediately to verify:
1. Exact verbatim `case_id`, `paper_id`, `material_version`, and `output_contract`.
2. Full list of `questions` and `sections_toc` / `tables_and_figures`.
3. Any `input_errors` or `unreadable_spans` (scanned/garbled passages).

### Stage 2: Hybrid Multi-Hop Retrieval, Conflict/Abstention Scan & Early Checkpoint (Turn 3)

Run Script 2 with `--init-checkpoint /app/output/result.json` so a schema-valid early checkpoint is immediately persisted:

```bash
python3 -B "$SKILL_DIR/scripts/evidence_retrieve_rank.py" \
  --index /app/work/qa_index.json \
  --lexicon "$SKILL_DIR/resources/bilingual_sci_terms.json" \
  --top-k 8 \
  --out /app/work/evidence_bundle.json \
  --init-checkpoint /app/output/result.json
```

*(If domain-specific English acronyms or rare terms in a Chinese question need extra recall, optionally write `/app/work/query_expansions.json` mapping `{"Q1": ["term1", "term2"]}` and re-run with `--query-expansions /app/work/query_expansions.json`.)*

Inspect `/app/work/evidence_bundle.json` carefully for every question:
- Review every decomposed `sub_questions[]` item so **no sub-question is missed**.
- Read the full text of Hop-1 and Hop-2 `candidate_passages[]` (especially Methods conditions + Results tables + Discussion limitations).
- Check every `conflict_alerts[]` entry: verify whether the two passages refer to the same condition/sample (real conflict -> disclose both with `[CONFLICT_IN_SOURCE]`) or different experimental conditions (explain both conditions explicitly).
- Check every `support.abstention_trigger` and `negative_search_receipt`: when full-document search shows `document_hits == 0` for a requested metric/condition, verify against `qa_index.json` if needed, then abstain honestly with `[NOT_REPORTED]` or `[UNVERIFIABLE]`.

### Stage 3: Grounded Synthesis of Final Deliverables (Turns 4–6)

Write BOTH `/app/output/result.json` (replacing the Stage-2 checkpoint) and `/app/output/qa_answers.md` (following `$SKILL_DIR/resources/qa_answer_template.md`).

Enforce these synthesis rules on **every question**:
1. **Language & completeness**: Answer in the language of the question (e.g., Chinese for Chinese questions) while keeping verbatim English quotes in `evidence[].quote`. Cover every question and every sub-question; **never omit unanswerable questions**.
2. **Conditions, numbers & comparators**: Preserve exact numbers, units, uncertainty bounds (`±`, SD, CI, p-value), sample size (`n`), baseline/control comparators, experimental parameters (temperature, loading, illumination, dataset split, hardware), and conclusion scope.
3. **Epistemic separation**:
   - `kind: "reported"` + `epistemic_basis: "empirical_result"` for direct measurements/experimental results.
   - `kind: "reported"` + `epistemic_basis: "author_interpretation"` for mechanisms, hypotheses, or explanations proposed by the paper's authors (explicitly attribute: "作者解释/认为……").
   - `kind: "inferred"` + `epistemic_basis: "agent_inference"` for cross-span synthesis or arithmetic differences/ratios computed strictly from cited raw numbers; mark derived numbers explicitly with `[DERIVED]` and show the raw source operands.
4. **Locator & quote discipline**:
   - Copy `paragraph_id` verbatim from `qa_index.json`.
   - Copy `quote` verbatim (exact substring) from `passage["text"]` in `qa_index.json`.
   - Include `page` **only** when `passage["source_is_pdf"] == true` (or `qa_index.json` has an integer `page`). **Never invent `page: 1` for structured JSON, Markdown, XML, LaTeX, DOCX, or CSV inputs.**
5. **Honest coverage**: Populate `coverage.read_sections` and `coverage.unread_sections` accurately from `case_brief.json` and your actual reading scope.

### Stage 4: Strict Grounding Verification & Repair Loop (Turns 7–8)

Run Script 3 to audit both deliverables against the index, case contract, and retrieval bundle:

```bash
python3 -B "$SKILL_DIR/scripts/qa_grounding_verify.py" \
  --index /app/work/qa_index.json \
  --result /app/output/result.json \
  --report /app/output/qa_answers.md \
  --case-json /input/case.json \
  --evidence /app/work/evidence_bundle.json \
  --out /app/work/verify_report.json \
  --strict
```

If `[VERIFY_FAIL]` is reported, inspect `/app/work/verify_report.json`, fix every flagged locator, quote, number, abstention marker, conflict disclosure, or missing `output_contract` key, append a concise entry to `change_records`, and re-run Script 3 until `[VERIFY_PASS]` (`error_count == 0`).

---

## 5. Required Output Schema (`/app/output/result.json`)

```json
{
  "case_id": "<verbatim from /input/case.json>",
  "paper_id": "<verbatim from /input/case.json>",
  "material_version": "<verbatim from /input/case.json>",
  "status": "completed",
  "answers": [
    {
      "question_id": "Q1",
      "question": "<original question text>",
      "status": "answered | partial | insufficient_evidence | input_error",
      "answerability": "directly_answered | synthesized_multi_span | conflicting_evidence | unanswerable_not_reported | unreadable_source",
      "answer": "<direct grounded answer preserving conditions, units, comparators, and honesty markers>",
      "conditions": ["<experimental condition / comparator / scope>"],
      "claims": [
        {
          "claim_id": "Q1-C1",
          "text": "<atomic grounded claim>",
          "kind": "reported | inferred",
          "epistemic_basis": "empirical_result | author_interpretation | agent_inference",
          "evidence": [
            {
              "paper_id": "<paper_id>",
              "paragraph_id": "<exact paragraph_id from qa_index.json>",
              "section_id": "<section_id>",
              "table_id": "<optional, only if table>",
              "figure_id": "<optional, only if figure>",
              "quote": "<exact verbatim substring from that paragraph>"
            }
          ]
        }
      ],
      "unanswered_parts": [
        {"part": "<missing sub-question>", "reason": "<why unanswerable>", "marker": "[NOT_REPORTED]"}
      ],
      "conflicts": [
        {
          "description": "<summary of discrepancy>",
          "source_a": {"paragraph_id": "<pid_a>", "quote": "<verbatim quote A>"},
          "source_b": {"paragraph_id": "<pid_b>", "quote": "<verbatim quote B>"}
        }
      ]
    }
  ],
  "coverage": {
    "read_sections": ["Abstract", "2. Methods", "3. Results"],
    "unread_sections": [],
    "total_paragraphs": 18,
    "indexed_paragraphs": 18,
    "notes": "All readable sections indexed and checked."
  },
  "sources": ["case.json"],
  "uncertainty": ["<explicit summary of any [NOT_REPORTED], [CONFLICT_IN_SOURCE], or scope boundaries>"],
  "change_records": [
    {"stage": "stage2_checkpoint", "action": "Initialized checkpoint"},
    {"stage": "stage4_verified", "action": "Passed qa_grounding_verify.py with 0 errors"}
  ]
}
```

---

## 6. Exception, Boundary, Conflict & Abstention Matrix

| Scenario | Required Action | Harbor `status` | `answerability` | Required Tag |
|---|---|---|---|---|
| **Fact/metric absent from supplied text** (confirmed by full-doc scan) | Abstain clearly; cite closest boundary context if helpful (e.g., paper tested 5 cycles, not 10 cycles); record in `unanswered_parts[]`. | `insufficient_evidence` (or `partial` if other sub-questions answered) | `unanswerable_not_reported` | `[NOT_REPORTED]` |
| **Needs external papers, raw supplementary data, or unprovided figure pixels** | Refuse to guess from prior knowledge or inspect unavailable artifacts; state exact boundary in `unanswered_parts[]`. | `insufficient_evidence` or `partial` | `unanswerable_not_reported` | `[UNVERIFIABLE]` |
| **Partial multi-part question** (some sub-questions supported, others absent) | Answer supported sub-questions with full citations/conditions; explicitly list missing sub-questions and reasons in `unanswered_parts[]`. | `partial` | `synthesized_multi_span` | `[NOT_REPORTED]` / `[UNVERIFIABLE]` on missing parts |
| **Internal source contradiction** (e.g., Abstract vs Table numeric mismatch) | Report **both** values/claims with exact `paragraph_id`s and verbatim quotes; populate `conflicts[]`; never average or silently pick one. | `answered` (or `partial` if gaps remain) | `conflicting_evidence` | `[CONFLICT_IN_SOURCE]` |
| **Scanned PDF without OCR / CID or PUA garbled text / corrupted file** | Never guess garbled formulas or missing text; report affected `paragraph_id`/`page` and `quality_flags` honestly. | `input_error` (or `partial` if other readable spans answer part) | `unreadable_source` | `[UNREADABLE]` |
| **Non-PDF input** (`case.json`, `.md`, `.xml`, `.tex`, `.docx`, `.csv`) | Cite `paragraph_id`, `section_id`, `table_id`/`figure_id`. **Never fabricate `page` numbers.** | Normal | Normal | — |
| **Computed difference/ratio from source numbers** | Mark claim `kind: "inferred"`, `epistemic_basis: "agent_inference"`, include `[DERIVED]` and show cited raw source operands. | Normal | `synthesized_multi_span` | `[DERIVED]` |
| **Malformed `/input/case.json` or missing required input** | Record exact parse error in `coverage.notes` and `uncertainty`; return honest `input_error` for affected questions. | `input_error` | `unreadable_source` | `[UNREADABLE]` |
