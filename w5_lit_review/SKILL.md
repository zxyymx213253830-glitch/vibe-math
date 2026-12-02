---
name: w5-lit-review
description: >-
  Evidence-bounded, taxonomic literature review generation and verification workflow
  (文献综述生成：综合证据，也说明边界). Ingests heterogeneous multi-format corpora
  (.pdf, .bib, .ris, .json, .jsonl, .csv, .tsv, .xml, .md, .txt, .tex, .docx),
  deduplicates records, enforces prospective screening, builds corpus-derived thematic
  taxonomies and shared-dimension comparison matrices, detects paper-by-paper abstract
  concatenation, separates consensus vs. conflicts vs. evidence gaps, and strictly
  verifies every citation, year, metric, evidence-depth boundary, and Harbor output
  contract before completion.
---

# Evidence-Bounded Taxonomic Literature Review Skill (`w5-lit-review`)

> **Core Principle**: A literature review is **not** concatenated abstracts (*文献综述不是把摘要连起来*). Every run executes four auditable stages in strict order:
> 1. **Corpus Intake & Prospective Screening** (deduplicate, classify evidence depth, define inclusion/exclusion rules *before* writing)
> 2. **Corpus-Derived Taxonomic Planning & Early Checkpointing** (derive `>= 2` conceptual/methodological themes from actual corpus distribution, never hard-code generic boilerplate)
> 3. **Comparative Synthesis & Evidence-Matrix Drafting** (synthesize `>= 2` studies per analytical paragraph across shared dimensions, separate consensus vs. conflicts vs. evidence gaps, state corpus scope boundaries)
> 4. **Independent Grounding, Attribution & Contract Verification** (zero fabricated citations, zero cross-paper metric misattribution, strict evidence-depth honesty, verbatim `case_id` + `output_contract`)

---

## 1. Harbor Runtime Contract & Execution Budget Discipline

1. **Read Actual Inputs**: Read `/input/case.json`, `/input/task.md`, and ALL actual source literature files under `/input/` (including subdirectories). PDF files arrive as real PDFs without pre-extracted answer layers; NEVER assume file contents from filenames, domain labels, or titles.
2. **Installed Skill Path**: Scripts and reusable templates reside under `/skills/weekly-skill/`:
   - `/skills/weekly-skill/scripts/review_corpus_intake.py`
   - `/skills/weekly-skill/scripts/taxonomy_synthesis_audit.py`
   - `/skills/weekly-skill/scripts/review_grounding_verify.py`
   - `/skills/weekly-skill/resources/lit_review_rubric.json`
   - `/skills/weekly-skill/resources/lit_review_template.md`
3. **Working & Deliverable Paths**:
   - Scratch & audit intermediates -> `/app/work/` (`review_corpus_index.json`, `case_brief.json`, `screening_scaffold.json`, `review_plan.json`, `taxonomy_audit.json`, `verification_report.json`).
   - Final editable deliverables -> `/app/output/`:
     - `/app/output/literature_review.md` (primary review narrative with comparison matrix, consensus/conflict/gap sections, scope boundaries, and verified references; also generate `.tex` / `.pdf` / `.docx` + rendered PDF/PNG previews if explicitly requested by `case.json`/`task.md`)
     - `/app/output/synthesis_matrix.json` (structured per-paper evidence table with exact source locators and evidence depth)
     - `/app/output/result.json` (verbatim `case_id`, ALL `output_contract` required fields from `/input/case.json`, plus honest `status`, `sources`, `uncertainty`, and `change_records`)
4. **Budget Discipline (64 model requests / 900s / 16,384 tokens per response)**:
   - Run **Stage 1** and **Stage 2 (`--init-checkpoint /app/output/result.json`)** within the first 5–8 turns so an honest, schema-compliant partial checkpoint exists early on disk.
   - Reserve the remaining budget for deep reading of full-text sections, iterative synthesis improvement, and Stage 4 strict verification retries.
   - NEVER invent benchmark scores, whiteboard scores, completed experiments, global completeness, or global novelty.

---

## 2. Mandatory 4-Stage Workflow (Exact Runnable CLI Commands)

### Stage 1 — Multi-Format Corpus Intake, Deduplication & Locator Indexing
Run Script 1 first before reading files ad hoc or forming conclusions:

```bash
python3 /skills/weekly-skill/scripts/review_corpus_intake.py \
  --input-dir /input \
  --out-index /app/work/review_corpus_index.json \
  --out-brief /app/work/case_brief.json \
  --out-screening /app/work/screening_scaffold.json
```

**Inspect `/app/work/case_brief.json` and `/app/work/review_corpus_index.json` immediately**:
- Verify exact `case_id`, `research_question`, `detected_language`, `constraints` (citation style, language, time window), and `required_output_fields` from `output_contract`.
- Review `corpus_profile`: `raw_record_count` vs. `unique_paper_count`, `deduplication_log`, `evidence_depth_counts` (`full_text`, `abstract_only`, `metadata_only`, `unreadable`), `temporal_span`, `scope_boundaries`, and `potential_conflict_candidates`.
- Read full-text source sections directly (via extracted locators or source files under `/input/`) for every `full_text` paper before designing themes. Never infer experimental details from titles or metadata.

---

### Stage 2 — Prospective Screening Protocol, Taxonomic Plan & Early Checkpoint
Generate the starter review plan and persist an honest Stage-2 checkpoint to `/app/output/result.json`:

```bash
python3 /skills/weekly-skill/scripts/taxonomy_synthesis_audit.py \
  --index /app/work/review_corpus_index.json \
  --brief /app/work/case_brief.json \
  --scaffold /app/work/review_plan.json \
  --init-checkpoint /app/output/result.json
```

**Refine `/app/work/review_plan.json` before writing prose**:
1. **Prospective Screening Protocol**: Lock `screening_protocol` (`research_question`, `inclusion_criteria`, `exclusion_criteria`, `evidence_depth_policy`) and record an explicit `decision` (`included`, `included_with_caveat`, `excluded`, `duplicate_merged`) + `reason` for EVERY canonical paper (`P01`–`P<N>`).
2. **Corpus-Derived Taxonomy (`>= 2` themes)**: Replace scaffold labels with domain-specific conceptual/methodological axes grounded in the actual corpus (avoid generic boilerplate-only headings like *Background / Methods / Challenges / Future Work* and avoid 1-paper-per-theme fragmentation). State explicit boundaries for each theme.
3. **Shared Comparison Dimensions**: Define `>= 3` shared comparative axes (e.g., *Method / Paradigm*, *Dataset / Setting*, *Key Quantitative / Qualitative Findings*, *Evidence Depth & Limitations*, *Source Locator*).
4. **Triad Preparation**: Populate `consensus_points`, `conflict_and_tension_points` (checking `potential_conflict_candidates` from Stage 1), `evidence_gaps_and_future_directions` (anchored to specific papers and `[NOT_REPORTED]` matrix cells), and `corpus_scope_boundaries`.

---

### Stage 3 — Evidence Matrix Construction, Taxonomic Drafting & Anti-Concatenation Audit
Refer to `/skills/weekly-skill/resources/lit_review_template.md` and `/skills/weekly-skill/resources/lit_review_rubric.json` while authoring:

1. **Write `/app/output/synthesis_matrix.json`** containing `"records"` with one verified row per included study:
   - Required fields per row: `paper_id`, `cite_key`, `title`, `year`, `theme_id`, `method_paradigm`, `dataset_setting`, `key_findings`, `evidence_depth` (MUST match `review_corpus_index.json` verbatim — NEVER upgrade `metadata_only`/`abstract_only` to `full_text`), `evidence_strength` (`established_within_corpus` | `suggestive` | `contested` | `insufficient_evidence` | `bibliographic_only`), `limitations`, `locator` (exact `file:page` or `file:line` from Stage 1).
   - Mark any unprovided dimension explicitly as `"[NOT_REPORTED]"`.
2. **Write `/app/output/literature_review.md`** following strict synthesis rules:
   - **Prospective Screening & Scope Section**: Report raw vs. deduplicated counts, screening criteria, screening ledger, temporal window, evidence-depth counts, and explicit non-claim of global completeness/novelty.
   - **Anti-Concatenation Discipline**: Synthesize and contrast `>= 2` papers per analytical paragraph along shared dimensions using explicit comparative discourse (*whereas, in contrast, compared with / 相比之下、不同于、与之相反*). NEVER write 3+ consecutive single-paper summary paragraphs (`"Smith (2021) proposed... Lee (2022) proposed..."`) or copy-paste abstracts.
   - **Explicit Markdown Comparison Table**: Include at least one Markdown table with `>= 4` columns (Study + `>= 3` shared dimensions) covering the included papers.
   - **Consensus vs. Conflict vs. Evidence Gaps**: Dedicate distinct, citation-anchored subsections separating (a) corpus-supported consensus, (b) genuine conflicts / methodological trade-offs / negative results, and (c) evidence-grounded research gaps tied directly to cited limitations or `[NOT_REPORTED]` cells (no cliché closing paragraphs).
   - **Verified References Section**: Every cited work and every reference entry must trace verbatim to `review_corpus_index.json`.

3. **Run Script 2 Audit on the draft & matrix**:

```bash
python3 /skills/weekly-skill/scripts/taxonomy_synthesis_audit.py \
  --index /app/work/review_corpus_index.json \
  --brief /app/work/case_brief.json \
  --plan /app/work/review_plan.json \
  --draft /app/output/literature_review.md \
  --matrix /app/output/synthesis_matrix.json \
  --out /app/work/taxonomy_audit.json
```

*(If a LaTeX `.tex` deliverable is also produced, add `--tex /app/output/literature_review.tex`.)*
Fix every `ERROR` (e.g., `SEQUENTIAL_ABSTRACT_CONCATENATION`, `MISSING_COMPARISON_MATRIX`, `MISSING_CONFLICT_SYNTHESIS`, `UNEXPLAINED_CORPUS_OMISSION`) before proceeding to Stage 4.

---

### Stage 4 — Finalize `result.json` & Independent Strict Grounding Verification
1. Update `/app/output/result.json` to final status (`"completed"`, or `"partial"` if blocked by unreadable/empty sources) ensuring:
   - `case_id` matches `/input/case.json` verbatim.
   - EVERY field declared in `case_brief.json -> required_output_fields` (`output_contract`) is present, populated with real final content (zero `[PARTIAL_CHECKPOINT...]` placeholders left behind), and self-consistent with `literature_review.md` and `synthesis_matrix.json`.
   - Mandatory Harbor fields `status`, `sources`, `uncertainty`, and `change_records` are complete and honest.
2. **Run Script 3 Independent Strict Verifier**:

```bash
python3 /skills/weekly-skill/scripts/review_grounding_verify.py \
  --index /app/work/review_corpus_index.json \
  --brief /app/work/case_brief.json \
  --draft /app/output/literature_review.md \
  --matrix /app/output/synthesis_matrix.json \
  --result /app/output/result.json \
  --taxonomy-audit /app/work/taxonomy_audit.json \
  --strict \
  --out /app/work/verification_report.json
```

**Gate Condition**: Do NOT finish while `verification_report.json` has `verdict != "PASS"` (unless blocked by genuine unrecoverable input absence, in which case document exact limits honestly in `status` and `uncertainty`).

---

## 3. Honesty Markers & Epistemic Calibration Rules

| Tag / Calibration Marker | Exact Meaning & Mandatory Usage |
|---|---|
| `[ABSTRACT_ONLY_LIMITATION]` | Mandatory whenever citing or summarizing an `abstract_only` paper; prohibits asserting unprovided full-text artifacts (Table/Figure numbers, hyperparameters, ablations not in the abstract). |
| `[METADATA_ONLY_LIMITATION]` | Mandatory whenever citing a `metadata_only` paper; restricts claims strictly to bibliographic/scope mapping and prohibits asserting experimental outcomes or methodological internals. |
| `[NOT_REPORTED]` | Mandatory in comparison tables, `synthesis_matrix.json`, and prose when a shared comparison dimension is absent from a paper's provided source text. |
| `[NEEDS_FULLTEXT_VERIFICATION]` | Use when a candidate claim or conflict requires inspecting full text not present in `/input/`. |
| `[UNVERIFIED_EXTERNAL]` | Mandatory immediately beside any contextual mention of an external paper NOT present in `/input/`; keep external mentions minimal or zero. |
| `[UNREADABLE_SOURCE]` | Mandatory for scanned/corrupt files yielding zero extractable text without OCR. |
| `[DERIVED]` | Use beside arithmetic deltas or corpus-level ratios computed directly from cited source metrics. |

---

## 4. Exception & Boundary Playbook

| Runtime Edge Case | Detection Signal | Required Handling |
|---|---|---|
| **Duplicate records across files** (e.g., `.bib` + `.pdf` of same paper) | `deduplication_log` in Stage 1 | Automatically merged keeping richest `evidence_depth`; report raw vs. unique count in Screening Protocol. |
| **Abstract-only papers** | `evidence_depth == "abstract_only"` | Include as `included_with_caveat`, restrict claims strictly to abstract, tag `[ABSTRACT_ONLY_LIMITATION]`, mark missing table cells `[NOT_REPORTED]`. |
| **Metadata-only records** | `evidence_depth == "metadata_only"` | Include only for scope/bibliographic mapping (`bibliographic_only`) or exclude per protocol; tag `[METADATA_ONLY_LIMITATION]`; NEVER infer findings/metrics. |
| **Scanned / garbled PDF or missing PDF libs** | `extraction_backend == "unreadable"` or `[GARBLED_TEXT_WARNING]` | Stage 1 degrades gracefully (`pymupdf -> pdfplumber -> pypdf -> pdftotext -> stdlib_pdf_fallback`). If text remains empty, try OCR tool if installed in environment; otherwise exclude with `[UNREADABLE_SOURCE]` and record in `uncertainty`. |
| **Conflicting findings or negative results** | `potential_conflict_candidates` or manual reading | Present opposing studies side-by-side in a dedicated Conflict/Tension subsection with `contested` strength; explain methodological/dataset causes instead of smoothing over. |
| **Oversized corpus / context limit** | `unique_paper_count > 25` or large PDFs | Rely on Script 1's indexed section locators, quantitative claims, and limitations; prioritize full-text reading of representative/conflicting papers, checkpoint early, and disclose reading depth per paper. |
| **Empty or out-of-scope corpus** | `status == "empty_corpus"` or all papers excluded | Do NOT fabricate literature. Write honest `status: "partial"` (or `"insufficient_corpus"`) in `result.json`, report exact screening log, and pass contract verification honestly. |
| **Editable Office / LaTeX outputs requested** | `case.json` or `task.md` requests `.tex`/`.docx`/`.pdf` | Compile/render real PDF/PNG previews using environment tools (`latex-compiler`, `office-renderer`, `pdf-render-tool`) and inspect before finalizing. |
| **Scope Boundaries (Non-Goals)** | Out-of-topic tasks | This Skill handles screening, taxonomic organization, evidence matrix back-linking, and grounded review synthesis. It does **not** perform full-paper translation, copy-editing/polishing, journal venue selection, or external web fact-checking. |
