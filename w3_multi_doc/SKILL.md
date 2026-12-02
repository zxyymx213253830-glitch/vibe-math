---
name: multi-doc-synthesis-matrix
description: >-
  Deterministic, audit-verified workflow for multi-document scientific literature comparison and
  integration (多文档比较与整合). Builds unified common-field comparison matrices with exact
  (source_document_id, paragraph_id) provenance, deduplicates same-paper multi-format copies,
  enforces two-level comparability gating across task, dataset, material, pollutant/dye, metric,
  units, protocol, and budget before any quantitative synthesis, attributes contradictions vs
  conditional divergences, and verifies anti-contamination and Harbor output_contract compliance.
---

# Multi-Document Scientific Comparison & Synthesis Matrix (`multi-doc-synthesis-matrix`)

Use this Skill whenever comparing, aligning, or synthesizing **two or more scientific papers** into a structured comparison matrix, method/condition table, evidence cards, or conflict-attributed synthesis report.

## 1. Harbor Runtime Contract & Execution Discipline

- **Installed Skill Path**: `/skills/weekly-skill/` (`scripts/`, `resources/`, `examples/`).
- **Inputs (Actual Files Always Govern)**:
  - `/input/case.json` — authoritative `case_id` and `output_contract`.
  - `/input/task.md` — task instructions and scope boundaries.
  - `/input/comparison-workorder.json` (if present; organizer revision v2) — explicit comparison workorder, target fields, and comparability rules.
  - `/input/corpus-manifest.json` (if present) — optional manifest (cross-checked against actual files; never trusted over source text).
  - All supplied corpus documents under `/input/` (`.pdf`, `.json`, `.xml`/JATS, `.md`, `.txt`, `.tex`, `.docx`, `.csv`/`.tsv`, `.html`).
  - **Anti-Label-Bias Rule**: Read actual document text; NEVER infer domain, metrics, or conclusions from filenames or external labels.
- **Working Directory**: `/app/work/` (all intermediate indices, matrices, and verification reports).
- **Final Deliverables**: `/app/output/`
  - `/app/output/result.json` — MUST include verbatim `case_id`, ALL required keys declared in `case.json`'s `output_contract`, plus honest `status` (`completed` | `partial` | `unverifiable` | `refused` | `failed`), `sources`, `uncertainty`, and `change_records`.
  - `/app/output/synthesis_report.md` — human-reviewable comparison matrix, comparability audit, and consensus/conflict ledger.
  - If any task explicitly asks for editable Office/slide/diagram outputs, also render real PDF/PNG previews for visual inspection.
- **Budget Discipline (64 model requests / 900s / 16,384 tokens per response)**:
  - Execute Stage 1 and Stage 2 in your first 2 shell turns to produce deterministic indices AND save an **early honest checkpoint** at `/app/output/result.json` via `--init-checkpoint` before spending model turns on prose synthesis.
  - Reserve at least 10 requests and 120 seconds for Stage 4 strict verification and targeted fixes.

## 2. Four Core Quality Invariants

1. **Aligned (`对得齐`)**: Map every canonical paper onto the unified common-field schema (`resources/comparison_rubric.json` + any custom fields in `comparison-workorder.json`).
2. **Strictly Attributed (`填得准`)**: Every cell value, number, unit, dataset, material, pollutant/dye, and protocol comes exclusively from the exact `source_document_id` of its row. NEVER bleed Paper B's metric into Paper A's row.
3. **Comparability-Gated & Explained (`说得清`)**: Run two-level alignment — test comparability of `task`, `dataset_or_cohort`, `material`, `pollutant`, `metric`, `units`, `evaluation_protocol`, and `budget` BEFORE any quantitative synthesis. Never pool unlike datasets, dyes/pollutants, metrics, or incommensurable units. Distinguish `consensus`, `complementary`, `direct_contradiction_same_setting`, `conditional_divergence_different_setting`, and `[UNATTRIBUTABLE_CONFLICT]`.
4. **Traceable & Reproducible (`查得回`)**: Anchor every reported cell and every synthesis claim to exact `source_document_id`, `paragraph_id`, and a verbatim `quote` substring (`pdf_page` ONLY when `locator_scheme == "pdf_page"`).

## 3. Four-Stage Deterministic Workflow

### Stage 1: Multi-Document Intake, Deduplication & Signal Indexing

Run Script 1 first to inspect `/input/case.json`, `/input/task.md`, `/input/comparison-workorder.json`, `/input/corpus-manifest.json`, and every supplied corpus document:

```bash
python3 /skills/weekly-skill/scripts/multi_doc_intake.py \
  --input-dir /input \
  --work-dir /app/work \
  --ocr-fallback \
  --verbose
```

Outputs produced in `/app/work/`:
- `case_brief.json`: verbatim `case_id`, parsed `output_contract` required keys, `comparison-workorder.json` fields, missing-file reconciliation, and `label_mismatches`.
- `corpus_index.json`: per-document `source_document_id`, strict `locator_scheme` (`pdf_page` ONLY for `.pdf`; `json_para`, `jats_xml_para`, `markdown_section_para`, `tex_section_para`, `docx_para`, `table_row`, `text_para`, `html_para` for non-PDFs), exact `paragraph_id`s, tables, scientific signals, readability/OCR audit, `out_of_scope_candidates`, and `duplicate_groups` (`SAME_PAPER_MULTI_FORMAT_NOT_CORROBORATION`).

Immediately inspect `/app/work/case_brief.json` and check `corpus_stats`, `duplicate_groups`, `readability_audit`, and `out_of_scope_candidates`.

### Stage 2: Common-Field Matrix, Comparability Audit & Early Checkpoint

Run Script 2 to generate the common-field comparison matrix, pairwise comparability & unit-normalization audit, comparable subsets, consensus/conflict ledger, AND an early Harbor-compliant checkpoint at `/app/output/result.json`:

```bash
python3 /skills/weekly-skill/scripts/cross_doc_matrix_engine.py \
  --corpus-index /app/work/corpus_index.json \
  --case-brief /app/work/case_brief.json \
  --dimensions-file /skills/weekly-skill/resources/comparison_rubric.json \
  --out-json /app/work/comparison_matrix.json \
  --out-md /app/work/comparison_matrix.md \
  --init-checkpoint /app/output/result.json
```

Incremental update mode (when adding a newly arriving paper without re-indexing earlier papers):

```bash
python3 /skills/weekly-skill/scripts/cross_doc_matrix_engine.py \
  --corpus-index /app/work/corpus_index.json \
  --append-index /app/work/new_paper_index.json \
  --case-brief /app/work/case_brief.json \
  --out-json /app/work/comparison_matrix.json \
  --out-md /app/work/comparison_matrix.md
```

### Stage 3: Grounded Analytical Refinement & Deliverable Authoring

Read `/app/work/comparison_matrix.json`, `/app/work/comparison_matrix.md`, `/app/work/case_brief.json`, and targeted paragraphs in `/app/work/corpus_index.json` (never re-reading entire raw documents unnecessarily). Refine the synthesis into:
1. `/app/output/synthesis_report.md` (following `/skills/weekly-skill/resources/synthesis_matrix_template.md`).
2. `/app/output/result.json` (updating the Stage-2 checkpoint to `status: "completed"` — or keeping `status: "partial"` with explicit `status_reason` if corpus is single-paper or contains unreadable critical sources — and appending a `stage3_refinement` entry to `change_records`).

Strict authoring rules during Stage 3:
- **Zero Cross-Contamination**: Every cell in row `doc_A` MUST cite only `doc_A` (or a deduplicated alias of the same `canonical_paper_id`), with verified `paragraph_id` and exact verbatim `quote`.
- **Unit & Protocol Preservation**: Always keep numeric values paired with their exact unit, dataset/cohort, material, pollutant/dye, and protocol/budget conditions.
- **Comparability Gate Enforcement**: Perform quantitative comparison ONLY within `comparable_clusters` (`pooling_allowed == true`). Retain all non-comparable pairs and unreported conditions explicitly; NEVER compute an overall mean or ranking across unlike datasets, dyes/pollutants, metrics, or incommensurable units.
- **Deduplication Honesty**: Count `distinct_canonical_papers` only. Never claim two formats/versions of the same paper are independent corroborating studies.
- **No Fabricated PDF Pages**: Cite `pdf_page` / `p. N` ONLY when `locator_scheme == "pdf_page"`. For JSON, JATS XML, Markdown, TeX, DOCX, CSV, or TXT, cite `(source_document_id, paragraph_id)` only.
- **Unreported Fields**: Keep `[NOT_REPORTED]` unless you locate an actual verbatim quote + `paragraph_id` in that paper's indexed text.

### Stage 4: Strict Anti-Contamination, Grounding & Contract Verification

Before finishing, ALWAYS run Script 3 against `/app/output/result.json` and `/app/output/synthesis_report.md`:

```bash
python3 /skills/weekly-skill/scripts/synthesis_grounding_verify.py \
  --corpus-index /app/work/corpus_index.json \
  --matrix-json /app/work/comparison_matrix.json \
  --result-json /app/output/result.json \
  --case-json /input/case.json \
  --synthesis-md /app/output/synthesis_report.md \
  --out-report /app/work/verification_report.json \
  --strict
```

If `/input/comparison-workorder.json` exists, also pass `--workorder /input/comparison-workorder.json`.
If Stage 4 reports ANY error (`CROSS_DOC_MISATTRIBUTION`, `CROSS_DOC_METRIC_CONTAMINATION`, `FABRICATED_QUOTE`, `FABRICATED_PDF_PAGE_ON_NON_PDF`, `ILLEGAL_INCOMPARABLE_POOLING`, `SAME_PAPER_DOUBLE_COUNTED_AS_CORROBORATION`, `MISSING_OUTPUT_CONTRACT_KEY`, `SINGLE_PAPER_SUMMARY_INCOMPLETE`, `FABRICATED_UNREPORTED_VALUE`), fix the offending cell/claim using `/app/work/corpus_index.json`, append a `stage4_remediation` entry to `change_records`, and re-run Stage 4 until `verdict == PASS` (`error_count == 0`).

## 4. Exception, Edge-Case & Boundary Handling Matrix

| Condition / Failure Mode | Automated Detection | Mandatory Action & Honesty Marker |
|---|---|---|
| Same paper supplied in multiple formats (e.g., `.json` + `.md`, or `.pdf` + `.xml`) or versions | Stage 1 DOI / title / 5-gram shingle deduplication (`duplicate_groups`) | Merge into ONE `canonical_paper_id`, emit `SAME_PAPER_MULTI_FORMAT_NOT_CORROBORATION`, report any version discrepancies, never double-count as corroboration |
| PDF parse failure, scanned image pages, CID/PUA font garble, unreadable figures | Stage 1 multi-backend fallback (`pymupdf -> pdfplumber -> pypdf -> pdftotext -> pdftoppm+tesseract`) + garble ratio check | Tag affected cells/pages `[UNREADABLE]` or `[OCR_REQUIRED]`; list exact page numbers in `uncertainty`; never guess unreadable numbers |
| Non-PDF source document (JSON, JATS XML, MD, TeX, TXT, DOCX, CSV) | Stage 1 sets `locator_scheme != "pdf_page"`; Stage 4 checks every citation | Cite `(source_document_id, paragraph_id)` ONLY; never invent `pdf_page` / `p. N` |
| Incompatible datasets, dyes/pollutants, tasks, metrics, or incommensurable units | Stage 2 pairwise audit (`INCOMPARABLE_DATASET`, `INCOMPARABLE_POLLUTANT_OR_DYE`, `INCOMPARABLE_METRIC`, `UNIT_MISMATCH`, `INCOMPARABLE_TASK`) | Set `pooling_allowed = false`; retain separate rows & caveats; never average or rank across incomparable studies |
| Convertible unit difference (e.g., `ms` vs `s`, `h-1` vs `min-1`) | Stage 2 unit-family check (`UNIT_MISMATCH`, `convertible=true`) | State original raw value + unit verbatim AND show explicit conversion formula if normalized |
| Divergent findings across papers | Stage 2 relation classifier | Classify explicitly as `direct_contradiction_same_setting`, `conditional_divergence_different_setting` (naming differing condition), or `[UNATTRIBUTABLE_CONFLICT]` if conditions are unreported |
| Field genuinely absent from a paper | Stage 2 unreported register | Write `[NOT_REPORTED]` explicitly; never invent or borrow from another paper |
| Off-topic / unrelated document in corpus | Stage 1 lexical relevance screening | Tag `[OUT_OF_SCOPE_CANDIDATE]`, document in intake audit, exclude from quantitative pooling rather than silently deleting |
| Single-paper corpus (`distinct_canonical_papers < 2`) | Stage 1 & Stage 2 warning; Stage 4 check | Mark `[SINGLE_PAPER_ONLY]`, set `status: "partial"`, explicitly state multi-document comparison cannot be completed without >= 2 independent papers |
| Filename or manifest label conflicts with actual paper text | Stage 1 `LABEL_VS_CONTENT_MISMATCH` | Follow actual document text strictly; record mismatch in `uncertainty` |

## 5. Honest Uncertainty Tag Registry

Use these exact standardized markers consistently across `/app/output/result.json` and `/app/output/synthesis_report.md`:
- `[NOT_REPORTED]` — attribute genuinely omitted in the source paper.
- `[NOT_APPLICABLE]` — dimension not applicable to the paper's domain (e.g., chemical pollutant in a pure NLP study).
- `[UNREADABLE]` / `[OCR_REQUIRED]` — corrupted PDF, scanned page, or illegible figure/table.
- `[INCOMPARABLE_TASK]` / `[INCOMPARABLE_DATASET]` / `[INCOMPARABLE_POLLUTANT_OR_DYE]` / `[INCOMPARABLE_MATERIAL]` / `[INCOMPARABLE_METRIC]` / `[UNIT_MISMATCH]` / `[INCOMPARABLE_PROTOCOL]` / `[INCOMPARABLE_BUDGET]` — explicit comparability barrier.
- `[UNATTRIBUTABLE_CONFLICT]` — opposing claims whose underlying experimental conditions are unreported.
- `[OUT_OF_SCOPE_CANDIDATE]` — low-relevance document retained for transparency but excluded from pooling.
- `[SINGLE_PAPER_ONLY]` — fewer than 2 independent canonical papers available.
