---
name: thesis-long-doc-governor
description: >-
  Deterministic governance, chunked drafting, surgical multi-chapter revision, cross-chapter
  consistency auditing (unified notation/terminology/acronyms, sequential Fig/Table/Eq/Section
  numbering, Abstract-Ch1-Body-Conclusion numeric & claim parity, ripple-impact tracking), and
  strict anti-fabrication verification for graduate theses and long academic documents.
---

# Thesis & Long-Document Academic Writing Governor (`w4_thesis_long`)

This Skill governs multi-chapter theses and long academic manuscripts across four core criteria:
1. **Structural Integrity (`立得住`)**: Chapter outlines, word budgets, and argument chains align 1-to-1 across Abstract, Chapter 1 Contributions/Roadmap, Body Chapters, and Final Conclusion/Limitations.
2. **Cross-Chapter Coherence (`连得上`)**: Global symbol/notation lock (zero conflicting definitions of $\alpha$/$\lambda$/$N$/$L$ across chapters), acronym first-definition tracking, Chinese/English terminology consistency, sequential `Chapter / Section / Fig. X.Y / Table X.Y / Eq. (X.Y)` numbering, valid cross-references, chapter transitions (`承上启下`), and cross-chapter ripple-impact detection.
3. **Surgical Editability (`改得动`)**: Localized edits honor `organizer-edit-workorder.json` and preserve untouched passages verbatim, producing chapter-level diffs, preservation ratios, and reviewer/advisor comment resolution logs.
4. **Source Traceability (`查得清`)**: Every metric, equation, citation, and claim traces deterministically to `/input/` locators (`file:Lstart-Lend` or `file:pN`); missing or conflicting facts are explicitly tagged rather than fabricated.

## Harbor Runtime Contract (Mandatory)

- **Installed Skill path**: `/skills/weekly-skill/` (scripts under `/skills/weekly-skill/scripts/`, reusable templates/rubric under `/skills/weekly-skill/resources/`).
- **Inputs**: Always read actual files under `/input/` — specifically `/input/case.json`, `/input/task.md`, optional `organizer-edit-workorder.json` (which explicitly defines edit targets and offline local workflow scope), and all working chapters (single file or sectioned chapter directory), papers/PDFs, notes, tables, and BibTeX/RIS files. **Never infer source facts from filenames or domain labels; actual input files and original papers are the sole source of truth.**
- **Working & Output Paths**: Put scratch indices, extracted PDF text, diffs, and audit reports under `/app/work/`. Put final editable deliverables (manuscript/chapters, `/app/output/global_glossaries_and_tables.md`, rendered previews if applicable) and `/app/output/result.json` under `/app/output/`.
- **Required `result.json` fields**: Exact verbatim `case_id` from `/input/case.json`, **every** required field in `case.json["output_contract"]`, plus `status` (`completed` | `partial` | `partial_checkpoint` | `blocked` | `failed`), `sources` (with verifiable locators), `uncertainty` (synchronized with every honesty tag in the manuscript), and `change_records`.
- **Budget Discipline**: 64 model requests, 900 seconds wall-clock, 16,384 tokens per response (including reasoning). Draft long documents in chapter-sized chunks, save an honest Stage-2 early checkpoint to `/app/output/result.json` before heavy drafting, and improve incrementally.
- **Visual Previews**: Whenever editable Office (`.docx`/`.pptx`), LaTeX (`.tex`), or diagram artifacts are delivered, render real `.pdf`/`.png` previews using available container tools (`soffice`, `xelatex`/`pdflatex`, `pdftoppm`) if installed, or record renderer absence honestly in `uncertainty`.

## Anti-Fabrication & Honesty Tag Protocol

Never invent numbers, p-values, sample sizes, ablations, citations, DOIs, or software states. Use exact standardized tags inline AND mirror every tag in `/app/output/result.json["uncertainty"]`:
- `[MISSING_IN_SOURCE:<field>]` — Fact, metric, or parameter required by the outline but absent in `/input/`.
- `[TO_BE_CONFIRMED_BY_AUTHOR]` — Structural/editorial choice or uncertain attribution requiring author sign-off.
- `[CONFLICT_IN_SOURCE:<brief_desc>]` — Contradictory figures/definitions found across `/input/` files (cite both locators).
- `[UNREADABLE_SOURCE:<locator>]` — Scanned/garbled PDF page or unsupported binary where text cannot be reliably extracted.
- `[UNVERIFIED_CITATION:<ref>]` — Reference requested or mentioned without verifiable bibliographic evidence in `/input/`.

Never leave informal placeholders (`TODO`, `TBD`, `FIXME`, `Lorem ipsum`, `[待补充]`, `XXX`).

---

## 5-Stage Deterministic Execution Workflow

### Stage 1: Corpus Intake, Workorder Parsing & Conflict Pre-Screen (Budget: 1–2 calls)

Run Script 1 immediately on `/input` to inventory all chapters, parse `case.json` + `task.md` + `organizer-edit-workorder.json`, extract PDF/DOCX/BibTeX/RIS/CSV content with exact locators, probe container rendering tools, and detect pre-existing cross-chapter symbol/acronym/terminology conflicts:

```bash
python3 /skills/weekly-skill/scripts/thesis_corpus_intake.py \
  --input-dir /input \
  --work-dir /app/work
```

Inspect `/app/work/case_brief.json` and `/app/work/global_registry.json` (plus `/app/work/thesis_index.json` chapter coverage):
1. Note exact `case_id`, `required_output_contract_fields`, formatting/language rules, and `workorder` edit targets / protected files.
2. Check whether `/input/` provides **sectioned editable working chapters** (`is_sectioned_working_chapters: true`) or raw notes/papers for drafting.
3. Review pre-existing `symbol_conflicts`, `acronym_conflicts`, `term_conflicts`, and `intake_warnings` (e.g. OCR-recommended PDF pages, encoding fallbacks).

### Stage 2: Master Spine Lock & Early Checkpoint (Budget: 2–3 calls)

Before drafting or revising prose, establish the single source of truth for the entire document (refer to `/skills/weekly-skill/resources/thesis_master_template.md` and `/skills/weekly-skill/resources/thesis_governance_rubric.json`):
- Lock one canonical meaning per symbol (e.g., $\lambda$ = regularization weight everywhere; rename any secondary usage such as wavelength or learning rate to $\lambda_{\mathrm{wave}}$ or $\eta$).
- Lock one canonical Chinese/English terminology mapping and acronym expansion (define on first body appearance; reuse consistently across all chapters).
- Map each Chapter 1 contribution/research question 1-to-1 to a Body Chapter section, supporting evidence locator, and Conclusion summary point.

If working chapters exist, copy them to `/app/output/chapters/` (or create the initial structured manuscript `/app/output/thesis_draft.md`) and run Script 2 with `--init-checkpoint` to establish an early schema-valid `/app/output/result.json` checkpoint:

```bash
python3 /skills/weekly-skill/scripts/cross_chapter_audit.py \
  --manuscript /app/output/thesis_draft.md \
  --index /app/work/thesis_index.json \
  --registry /app/work/global_registry.json \
  --case-brief /app/work/case_brief.json \
  --output /app/work/cross_chapter_audit.json \
  --glossary-out /app/output/global_glossaries_and_tables.md \
  --init-checkpoint /app/output/result.json
```

*(For sectioned multi-file chapters, pass `--manuscript /app/output/chapters` directly — Script 2 and Script 3 accept either a single file or a chapter directory.)*

### Stage 3: Chunked Drafting or Surgical Multi-Chapter Revision (Budget: 5–35 calls)

Choose the execution mode matching `case_brief.json` and `task.md`:

- **Mode A — Multi-Chapter Drafting / Structuring (`立得住`)**:
  - Draft one chapter (or 1–2 sections) per turn to stay comfortably under the 16,384-token response ceiling.
  - Every body chapter (Ch. 2..N-1) must include an opening bridge (`承上`: linking prior chapter output to this chapter's research question) and a closing summary (`本章小结` / `Summary` + forward pointer `启下`).
  - Use chapter-scoped sequential numbering (`Section X.Y`, `Fig. X.Y`, `Table X.Y`, `Eq. (X.Y)`) and verify every figure/table is referenced in prose.
  - Ensure every number in Abstract and Conclusion matches the exact number reported in Body Chapters and `/input/` source tables.
  - Cite ONLY references present in `/app/work/thesis_index.json["bibliography"]` or `/input/` source files.

- **Mode B — Surgical Localized Revision / Advisor Feedback (`改得动`)**:
  - Preserve all untouched chapters/paragraphs byte-for-byte. Modify ONLY spans authorized by `organizer-edit-workorder.json` or `task.md`.
  - If advisor/reviewer comments are present, split them into numbered action items (`R1, R2, ...`), apply each localized edit, and record `{item_id, locator, rationale, status}` in `change_records`.
  - Always pass `--baseline /input/<original_chapters_dir_or_file>` to Script 2 so it computes exact per-chapter preservation ratios, flags any `OUT_OF_SCOPE_EDIT`, and lists all downstream chapters affected by changed symbols, IDs, or metrics (`ripple_impacts`).

- **Optional Rendering Previews**:
  - If deliverables include `.docx`, `.pptx`, or `.tex`, inspect `case_brief.json["capabilities"]` and run `soffice --headless --convert-to pdf` / `xelatex` + `pdftoppm -png -r 150` into `/app/output/previews/`, recording paths in `result.json`.

### Stage 4: Global Cross-Chapter Consistency Audit & Glossary Sync (Budget: 2–6 calls)

Run Script 2 on the complete edited/drafted manuscript (include `--baseline` whenever revising existing source chapters):

```bash
python3 /skills/weekly-skill/scripts/cross_chapter_audit.py \
  --manuscript /app/output/thesis_draft.md \
  --index /app/work/thesis_index.json \
  --registry /app/work/global_registry.json \
  --case-brief /app/work/case_brief.json \
  --baseline /input/chapters \
  --output /app/work/cross_chapter_audit.json \
  --glossary-out /app/output/global_glossaries_and_tables.md \
  --init-checkpoint /app/output/result.json
```

Inspect `/app/work/cross_chapter_audit.json` and resolve **every** `severity == "error"` finding before proceeding:
- `SYMBOL_CONFLICT` / `ACRONYM_CONFLICT` / `TERM_DRIFT`
- `DUPLICATE_ID` / `NUMBERING_GAP` / `CHAPTER_PREFIX_MISMATCH` / `DANGLING_CROSS_REF`
- `CROSS_CHAPTER_METRIC_CONFLICT` / `ORPHANED_CONTRIBUTION` / `OUT_OF_SCOPE_EDIT`
- Review `ripple_impacts` and update any downstream chapter references impacted by localized edits.

### Stage 5: Final `result.json` Assembly & Strict Grounding Verification (Budget: 2–5 calls)

Finalize `/app/output/result.json` so it contains:
1. Exact verbatim `case_id` matching `/input/case.json`.
2. Every field required by `case.json["output_contract"]` (no `[PARTIAL_CHECKPOINT_PENDING:...]` left behind).
3. Verifiable `sources` locators (`relpath:Lstart-Lend` or `relpath:pN`), synchronized `uncertainty` entries covering every inline honesty tag, structured `change_records`, and honest `status`.

Run Script 3 in `--strict` mode:

```bash
python3 /skills/weekly-skill/scripts/thesis_grounding_verify.py \
  --manuscript /app/output/thesis_draft.md \
  --result-json /app/output/result.json \
  --index /app/work/thesis_index.json \
  --case-json /input/case.json \
  --audit-json /app/work/cross_chapter_audit.json \
  --glossary /app/output/global_glossaries_and_tables.md \
  --report-out /app/work/grounding_verify_report.json \
  --strict
```

- Exit code `0` (`[VERIFY PASS]`) confirms zero ungrounded numbers, zero fabricated/dangling citations, zero undisclosed uncertainty markers, zero blocking cross-chapter defects, and full `output_contract` compliance.
- If exit code `1`, inspect `/app/work/grounding_verify_report.json`, fix every reported error, re-run Script 2 & Script 3, and confirm `[VERIFY PASS]` before concluding.

---

## Exception & Boundary Handling Matrix

| Failure / Boundary Condition | Deterministic Detection | Mandatory Action |
| --- | --- | --- |
| Missing required source data/metric | Absent from `/app/work/thesis_index.json` | Insert `[MISSING_IN_SOURCE:<field>]` inline and disclose in `result.json["uncertainty"]`; never guess. |
| Contradictory metrics across `/input/` files | `CROSS_CHAPTER_METRIC_CONFLICT` or `intake_warnings` | Preserve both source values with exact locators using `[CONFLICT_IN_SOURCE:<desc>]`; ask author confirmation rather than silently picking one. |
| Citation lacks verifiable source entry | `FABRICATED_CITATION` / `DANGLING_CITATION` | Remove invented citation or tag `[UNVERIFIED_CITATION:<ref>]` with explanation in `uncertainty`. |
| Scanned / CID-garbled PDF pages | `ocr_recommended_pages` in `thesis_index.json` | Run `tesseract` if `capabilities.tesseract` is true; otherwise mark `[UNREADABLE_SOURCE:<file>:p<N>]` and never fabricate unreadable tables/equations. |
| Missing optional libraries (`pymupdf`, `python-docx`) | Probed in `case_brief.json["capabilities"]` | Script 1 automatically degrades (`pymupdf->pdfplumber->pypdf->pdftotext`; `python-docx->stdlib ZIP+XML`); record any remaining gap in `uncertainty`. |
| Unsupported binary/proprietary format | `role == "unsupported_or_binary"` warning | Do not guess contents; report `[UNREADABLE_SOURCE:<file>]` in `uncertainty`. |
| Very long thesis (>50k words or >200 PDF pages) | `--max-pdf-pages` truncation flag + chapter coverage stats | Process chapter-by-chapter via sectioned files; update checkpoint after each chapter; record exact truncated scope honestly if budget nears limit. |
| Approaching 64 requests or 900s budget | Remaining budget < 8 calls or < 120s | Immediately run Script 2 (`--init-checkpoint`) and Script 3, set `status: "partial"`, list completed vs remaining chapters in `uncertainty`, and deliver clean partial artifacts. |
