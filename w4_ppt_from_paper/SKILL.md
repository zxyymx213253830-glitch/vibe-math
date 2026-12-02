---
name: academic-paper-to-pptx
description: >-
  Convert academic papers and research materials (.pdf, .tex, .md, .txt, .xml) into
  structured, editable, assertion-evidence PowerPoint (.pptx) presentations with
  rendered PDF/PNG previews, non-duplicative speaker notes, organizer template adherence,
  and deterministic slide-to-paper provenance verification.
---

# Academic Paper-to-PPTX Skill (`w4_ppt_from_paper`)

Transform a fixed research paper (plus any organizer-frozen `.pptx` template or starting deck) into a **deliverable, editable, presentation-ready academic slide deck** where:
1. The narrative spine follows the paper's true contribution (**Problem & Gap -> Method Mechanism -> Quantitative Evidence -> Limitations & Takeaways**) rather than chopping paragraphs into slides.
2. Every slide bullet, number, unit, table cell, equation, chart, and figure traces back to an exact source locator (`section_id`, `paragraph_id`, `page`, `figure_id`, `table_id`, `verbatim_quote`), with strict separation between **empirical data vs schematic diagrams** and **this paper vs prior work**.
3. The final `.pptx` is genuinely editable, adheres to template canvas/theme/footer constraints, has zero overlapping or clipped boxes, enforces readable typography (`>= 22pt` titles, `>= 14pt` body/tables), includes non-verbatim oral speaker notes inside PPTX notes slides, and ships with **real rendered PDF & per-slide PNG previews** verified by an independent OOXML + grounding auditor.

---

## 1. Harbor Runtime Contract & Execution Budget

- **Inputs (read actual files; never guess from filenames or domain labels)**:
  - `/input/case.json` — verbatim `case_id`, `output_contract` required fields/paths, audience, time limit, slide-count bounds, and language constraints.
  - `/input/task.md` — case-specific presentation instructions.
  - Source paper(s) under `/input/` (`.pdf`, `.tex`, `.md`, `.txt`, `.xml`, `.json`), standalone figures, and any organizer-provided `.pptx` template or starting deck.
- **Installed Skill path**: `/skills/weekly-skill/` (`scripts/`, `resources/`, `examples/`).
- **Working directory**: `/app/work/` (indices, extracted figure crops, charts, `deck_spec.json`, `verify_report.json`).
- **Final deliverables under `/app/output/`**:
  - `/app/output/presentation.pptx` (or custom path declared in `case.json` `output_contract`) — real editable PPTX with embedded speaker notes.
  - `/app/output/presentation.pdf` — real rendered PDF export.
  - `/app/output/slide_previews/slide_01.png` ... `slide_NN.png` — real rendered per-slide PNGs for visual inspection.
  - `/app/output/slide_evidence_map.json` — slide-by-slide provenance ledger linking claims/visuals to verbatim quotes & exact locators.
  - `/app/output/speaker_notes.md` — full oral script with pacing, transitions, emphasis, and Q&A backups.
  - `/app/output/render_manifest.json` — exact backend, template, font-substitution, and SHA-256 reproducibility record.
  - `/app/output/result.json` — contains verbatim `case_id`, ALL `output_contract` fields, plus honest `status`, `sources`, `uncertainty`, and `change_records`.
- **Budget & Early Checkpointing Discipline** (`64 model requests`, `900s`, `16384 tokens/turn`):
  - Complete Stage 1 (Intake) + Stage 2 (Scaffold + Initial Compile + `--init-checkpoint /app/output/result.json`) within the first 25% of budget so a valid, schema-complete deliverable exists on disk early.
  - Spend remaining budget refining slide assertions, visual hierarchy, grounded tables/charts, and speaker notes, then re-compile and run Stage 3 strict verification + Stage 4 finalization.
  - Never fabricate missing numbers, benchmark scores, unreadable formulas, or software states. Use explicit honesty tags (Section 4).

---

## 2. Deterministic 4-Stage Workflow

### Stage 1: Paper, Template & Font Intake (`paper_to_deck_intake.py`)

Run Script 1 first to inspect all actual files under `/input/` — extracting paper sections, quantitative tables, figure captions (+ PDF embedded rasters or vector figure crops into `/app/work/extracted_figures/`), equations, metrics inventory, limitations, `.pptx` template/starting-deck layouts/themes/footers, and installed OS fonts (`fc-list`):

```bash
python3 /skills/weekly-skill/scripts/paper_to_deck_intake.py \
  --input-dir /input \
  --case-json /input/case.json \
  --task-md /input/task.md \
  --work-dir /app/work \
  --out-index /app/work/paper_deck_index.json \
  --out-brief /app/work/case_brief.json
```

Inspect `/app/work/case_brief.json` and `/app/work/paper_deck_index.json` before authoring any slide:
- Check `case_brief.json` -> `case_id`, `constraints` (`audience`, `language`, `duration_minutes`, `min_slides`, `max_slides`, `output_contract_keys`), `template_profile` / `starting_deck_profile`, `font_audit`, and `edge_cases`.
- Check `paper_deck_index.json` -> `sections`, `tables`, `figures` (note `visual_type`: `schematic_architecture` vs `empirical_data` vs `qualitative_example`), `metrics_inventory` (note `attribution`: `this_paper` vs `prior_work`), `limitations`, and `garbled_math_hits`.

### Stage 2: Scaffold, Author Declarative `deck_spec.json`, Compile & Early Checkpoint (`pptx_deck_compiler.py`)

First generate a grounded starter `/app/work/deck_spec.json` calibrated to the talk preset (`5min`, `12min`, or `20min`):

```bash
python3 /skills/weekly-skill/scripts/pptx_deck_compiler.py \
  --index /app/work/paper_deck_index.json \
  --case-brief /app/work/case_brief.json \
  --scaffold /app/work/deck_spec.json
```

Now refine `/app/work/deck_spec.json` using the **Academic Slide Authoring Rules**:
1. **Assertion-Evidence Titles**: Every content slide title states a concrete claim or takeaway (not a bare label like "Experiments"). Keep titles `<= 95` EN chars / `<= 36` ZH chars.
2. **Narrative Spine**: Cover all 5 stages cleanly: `title` -> `problem_or_motivation` -> `method` -> `results_or_evidence` -> `limitations_or_takeaway` (plus optional `backup_qa` when slide budget permits). Respect `min_slides` / `max_slides` from `case_brief.json`.
3. **Choose Purpose-Built Layouts** (defined in `/skills/weekly-skill/resources/academic_deck_themes.json`):
   - `title_slide`, `motivation_gap`, `method_pipeline` (3-4 horizontal stage cards + equation strip), `two_column_evidence`, `results_table` (native editable PowerPoint table, `<= 6 cols x 7 rows`, preserving exact units), `figure_spotlight` (embeds extracted figure image OR generates a grounded `chart` from exact table values, with an explicit `visual_type` badge), `limitations_takeaway`, `backup_qa`.
4. **Control Density**: Keep non-table slide body text concise (`<= 60` EN words / `<= 110` CJK chars target; hard cap `<= 75` EN words / `<= 140` CJK chars; `<= 6` bullets). Rewrite paragraphs into scannable phrases — never paste raw paper prose.
5. **Preserve Evidence & Attribution**:
   - Every slide MUST declare `source_refs` containing exact `section_id`, `paragraph_id` (or `figure_id`/`table_id`), `page`, `evidence_type`, and a `verbatim_quote` copied from `paper_deck_index.json`.
   - Never label a `schematic_architecture` figure as `empirical_data`.
   - Never attribute prior-work/baseline numbers as this paper's own result; distinguish baselines clearly in tables and text.
   - Never invent, interpolate, or silently alter units or decimal values; quote verbatim reported pairs (e.g., `83.9% vs 84.1%`, `19.4 ms vs 48.2 ms`) rather than introducing unprinted mental-arithmetic deltas.
6. **Separate Speaker Notes from Slide Text**: Populate `speaker_notes` (`transition`, `oral_script`, `emphasis`, `qa_backup`) with genuine oral delivery guidance that explains transitions and interpretation without repeating slide bullets verbatim.

Compile the editable `.pptx`, render PDF + PNG previews, emit `slide_evidence_map.json` + `speaker_notes.md` + `render_manifest.json`, and save an early Stage-2 checkpoint to `/app/output/result.json`:

```bash
python3 /skills/weekly-skill/scripts/pptx_deck_compiler.py \
  --spec /app/work/deck_spec.json \
  --index /app/work/paper_deck_index.json \
  --case-brief /app/work/case_brief.json \
  --work-dir /app/work \
  --out-pptx /app/output/presentation.pptx \
  --out-pdf /app/output/presentation.pdf \
  --preview-dir /app/output/slide_previews \
  --out-evidence-map /app/output/slide_evidence_map.json \
  --out-notes /app/output/speaker_notes.md \
  --out-manifest /app/output/render_manifest.json \
  --init-checkpoint /app/output/result.json
```

*(If `python-pptx` is unavailable or you explicitly need zero-dependency OOXML output, `--stdlib-ooxml` forces the pure-Python ZIP+XML compiler; otherwise Script 2 uses `python-pptx` when present and falls back automatically. Pass `--template /input/<template>.pptx` to override auto-detected template inheritance.)*

### Stage 3: Visual Inspection & Dual Visual + Grounding Verification (`pptx_visual_grounding_verify.py`)

Run Script 3 in `--strict` mode to audit the ACTUAL compiled `.pptx` XML, rendered PDF/PNGs, speaker notes, evidence map, and `result.json` against `paper_deck_index.json` and `/input/case.json`:

```bash
python3 /skills/weekly-skill/scripts/pptx_visual_grounding_verify.py \
  --pptx /app/output/presentation.pptx \
  --pdf /app/output/presentation.pdf \
  --preview-dir /app/output/slide_previews \
  --evidence-map /app/output/slide_evidence_map.json \
  --index /app/work/paper_deck_index.json \
  --case-json /input/case.json \
  --case-brief /app/work/case_brief.json \
  --result-json /app/output/result.json \
  --out-report /app/work/verify_report.json \
  --strict
```

Also visually inspect the rendered PNGs in `/app/output/slide_previews/` (if image inspection is supported) to verify human legibility, alignment, figure clarity, and visual balance. If Script 3 reports ANY error (`SHAPE_OVERLAP`, `SHAPE_CLIPPED_OUT_OF_CANVAS`, `BODY_FONT_TOO_SMALL`, `WALL_OF_TEXT_DENSITY`, `NOTES_DUPLICATE_SLIDE_TEXT`, `NONEXISTENT_FIGURE_OR_TABLE_REF`, `UNGROUNDED_METRIC`, `SCHEMATIC_MISLABELED_AS_EMPIRICAL`, `INVALID_EVIDENCE_LOCATOR`, `UNVERIFIED_VERBATIM_QUOTE`, `MISSING_LIMITATIONS_COVERAGE`, or `MISSING_OUTPUT_CONTRACT_KEY`), fix `/app/work/deck_spec.json` and re-run Stage 2 + Stage 3 until `[VERIFY PASS]` with 0 errors.

### Stage 4: Finalize Verified `result.json`

Once Stage 3 passes (or after honestly documenting irreducible source limits), finalize `/app/output/result.json` with the verification summary attached:

```bash
python3 /skills/weekly-skill/scripts/pptx_deck_compiler.py \
  --spec /app/work/deck_spec.json \
  --index /app/work/paper_deck_index.json \
  --case-brief /app/work/case_brief.json \
  --work-dir /app/work \
  --out-pptx /app/output/presentation.pptx \
  --out-pdf /app/output/presentation.pdf \
  --preview-dir /app/output/slide_previews \
  --out-evidence-map /app/output/slide_evidence_map.json \
  --out-notes /app/output/speaker_notes.md \
  --out-manifest /app/output/render_manifest.json \
  --finalize-result /app/output/result.json \
  --verify-report /app/work/verify_report.json
```

---

## 3. Exception & Boundary Handling Matrix

| Condition / Failure Mode | Detection Signal (`case_brief.json` / `verify_report.json`) | Required Handling |
|---|---|---|
| **Encrypted / password-locked PDF** | `PDF_ENCRYPTED` | Do NOT fabricate paper content. Emit honest `status: "partial"` / blocked report in `result.json`, record in `uncertainty`, and use any secondary readable inputs if present. |
| **Scanned / low-text PDF** | `LOW_TEXT_LAYER` | Script 1 invokes `tesseract` OCR when available; tag OCR-derived quotes with `[OCR_ESTIMATED]` or `[UNREADABLE_SOURCE]` if OCR unavailable. |
| **Image-only or garbled math formulas** | `GARBLED_FORMULA_GLYPHS` (`(cid:N)`, PUA, `\ufffd`) | Never guess corrupted symbols. Mark equation strip with `[IMAGE_FORMULA]` and cite exact page/section locator. |
| **Unextractable paper figures** | `FIGURE_EXTRACTION_UNAVAILABLE` | Embed a grounded data chart (`chart` block) if raw numbers exist in paper tables, OR render the clean structured citation card tagged `[FIGURE_EXTRACTION_UNAVAILABLE]` with verbatim figure caption. Never fabricate synthetic curves. |
| **Template placeholder shortage / starting deck adaptation** | `TEMPLATE_PLACEHOLDER_SHORTAGE` or `starting_deck_profile` | Preserve template canvas, theme colors, and footer text; lay out custom cards inside the verified safe content zone and log layout adaptation in `change_records`. |
| **Missing template fonts on Linux/Harbor** | `FONT_MISSING` via `fc-list` | Deterministically substitute metric-compatible safe fonts (`Calibri -> Carlito/Liberation Sans/DejaVu Sans`, `SimHei/YaHei -> Noto Sans CJK SC`) and log substitution in `render_manifest.json` + `uncertainty`. |
| **Slide count or time limit overflow** | `SLIDE_COUNT_OUT_OF_RANGE` | Prioritize the 5 mandatory narrative spine stages; move secondary ablations/details into speaker notes Q&A backup instead of shrinking fonts below `14pt`. |
| **`python-pptx` or `libreoffice` missing** | Automatic detection in Script 2 | Script 2 seamlessly falls back to pure-stdlib OOXML `.pptx` builder and `matplotlib` OOXML-to-PDF/PNG preview renderer, honestly recording actual backends in `render_manifest.json`. |

---

## 4. Honesty & Uncertainty Tags

Use these exact standardized markers whenever source materials lack information or cannot be reliably read:
- `[NOT_REPORTED]` — quantity, author field, or limitation is absent from the provided paper.
- `[UNREADABLE_SOURCE]` — corrupted or encrypted source text cannot be extracted.
- `[IMAGE_FORMULA]` — equation is rasterized or contains garbled glyph mappings in PDF extraction.
- `[SCHEMATIC_ONLY]` — visual is a conceptual/architectural diagram, NOT measured empirical data.
- `[FIGURE_EXTRACTION_UNAVAILABLE]` — figure caption exists in paper, but raster/vector crop could not be extracted.
- `[OCR_ESTIMATED]` — text recovered via OCR from a scanned page.
- `[FONT_FALLBACK_APPLIED]` — requested template font was unavailable and substituted deterministically.
