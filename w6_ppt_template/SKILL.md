---
name: academic-ppt-template-adapter
description: >-
  Deterministic academic PPT template inheritance, 4:3/16:9 safe-zone reflow, CJK/Latin font
  substitution auditing, figure/table adaptation, and content-conservation verification workflow
  (ppt-710fbc72). Adapts existing academic decks or research papers into institutional/conference
  .pptx/.potx templates or brand guides while preserving slide masters, layouts, theme palettes,
  100% of scientific data, and real rendered PDF/PNG previews.
---

# Academic PPT Template & Format Adaptation Skill (`ppt-710fbc72`)

## 1. Harbor Runtime Contract (Mandatory)

- **Actual Inputs**: Always inspect real files under `/input/` — starting with `/input/case.json` and `/input/task.md`, plus any target `.pptx`/`.potx` template, starting `.pptx` deck, source paper (`.pdf`/`.md`/`.txt`/`.tex`), figure images, CSV/TSV tables, or brand style guide. Never fabricate scientific numbers, figures, citations, or metadata from filenames or topic labels.
- **Installed Skill Path**: `/skills/weekly-skill/` (scripts at `/skills/weekly-skill/scripts/`, reusable rubric & presets at `/skills/weekly-skill/resources/`).
- **Working Scratch Directory**: `/app/work/` (indices, unpacked source media, editable `slide_plan.json`, verification audit logs).
- **Final Deliverables (`/app/output/`)**:
  1. `/app/output/adapted_presentation.pptx` — genuine editable OOXML presentation inheriting target `slideMaster`, `slideLayouts`, `theme1.xml`, logos, footers, native tables, aspect-ratio-locked images, and speaker notes (use any custom filename mandated by `/input/case.json` `output_contract` if different).
  2. `/app/output/adapted_presentation.pdf` — real exported PDF matching `.pptx` slide count.
  3. `/app/output/slide_previews/slide_NN.png` — real per-slide PNG visual previews (`slide_01.png` .. `slide_NN.png`) for direct visual inspection.
  4. `/app/output/adaptation_diff.json` — machine-readable record of layout mapping, 4:3↔16:9 reflow deltas, font substitutions, image scaling, WCAG contrast, and content conservation.
  5. `/app/output/adaptation_report.md` — structured human-readable report covering all six required elements (paper mainline, slide structure, figure/table mapping, speaker notes logic, template constraints, export rendering).
  6. `/app/output/result.json` — structured Harbor output containing verbatim `case_id`, ALL required `output_contract` fields from `/input/case.json`, plus honest `status`, `sources`, `slide_evidence_map`, `render_records`, `change_records`, and `uncertainty`.
- **Execution Budget & Early Checkpointing**: Budget is **64 model requests / 900 seconds / 16,384 tokens per response**. Complete Stage 1 and Stage 2 within the first 2–4 turns so a valid, verified partial/full checkpoint is written early to `/app/output/result.json` and `/app/output/adapted_presentation.pptx`, then refine content/layout incrementally and re-verify.

---

## 2. Three Non-Negotiable Quality Litmus Tests

1. **True Template Inheritance (真实套用模板)**: Output `.pptx` MUST preserve the target template's `slideMaster`, `slideLayout` links, `theme1.xml` (`clrScheme` + `fontScheme`), slide dimensions (`16:9` vs `4:3`), logos, and footer safe zones across **every slide from 1 to N** (never leaving slides 4+ in an old layout, never shipping `.potx` MIME in `.pptx`).
2. **100% Source Fidelity & Evidence Mapping (内容与证据对齐)**: Preserve **100% of source scientific numbers, units, equations, table cells, figure/table numbers, citations, and speaker notes** verbatim. Every slide carries an explicit `source_locator` (`paper.pdf:p4`, `legacy.pptx:slide_3`, `data.csv:R1-R8`).
3. **Reproducible Layout & Export Verification (可复跑逐页核对)**: Zero canvas clipping, zero footer/logo collisions, zero shape overlaps, zero stretched images (`<= 3%` AR error), readable typography (`>= 22pt` title, `>= 14pt` body — auto-split overflowing slides instead of shrinking text to 8pt!), WCAG contrast compliance, and real PDF/PNG previews matching `.pptx`.

---

## 3. Five-Stage Deterministic Workflow

### Stage 1 — Template, Font & Source Evidence Extraction (Preflight)

Run Script 1 to inspect `/input/case.json`, `/input/task.md`, target `.pptx`/`.potx` (or brand guide), source `.pptx` deck, source papers (`.pdf`/`.md`/`.txt`/`.tex`), images, and tables, and run `fc-list` font probing:

```bash
python3 /skills/weekly-skill/scripts/template_style_extract.py \
  --input-dir /input \
  --extract-media-dir /app/work/source_media \
  --out-index /app/work/template_source_index.json \
  --out-brief /app/work/case_brief.json
```

If `/input/` contains ambiguous filenames, pass explicit overrides: `--template /input/<target.pptx|potx>`, `--source-deck /input/<legacy.pptx>`, `--source-paper /input/<paper.pdf>`, or `--brand-guide /input/<brand.json>`.

Inspect `/app/work/case_brief.json` immediately to confirm:
- `case_id`, `required_result_keys`, `audience`, `duration_minutes`, `target_slide_count`.
- `migration_mode` (e.g., `aspect_ratio_migration:4:3->16:9` or `new_deck_from_paper`).
- `target_template_summary` (`dimensions_in`, `colors`, `layout_roles`, `protected_zone_count`, `font_substitutions` tagged `[FONT_SUBSTITUTED]`).
- Any unreadable PDF pages flagged `[UNREADABLE]`.

### Stage 2 — Safe-Zone Template Adaptation & Early Checkpoint

Compile a first working, template-faithful deck, emit an editable `/app/work/slide_plan.json`, render real PDF + PNG previews, and save an early Stage-2 checkpoint to `/app/output/result.json`:

```bash
python3 /skills/weekly-skill/scripts/deck_template_adapter.py \
  --index /app/work/template_source_index.json \
  --emit-draft-plan /app/work/slide_plan.json \
  --engine auto \
  --out-pptx /app/output/adapted_presentation.pptx \
  --out-pdf /app/output/adapted_presentation.pdf \
  --preview-dir /app/output/slide_previews \
  --out-diff /app/output/adaptation_diff.json \
  --out-report /app/output/adaptation_report.md \
  --init-checkpoint /app/output/result.json
```

> Use `--stdlib-ooxml` to force the zero-dependency pure-stdlib OOXML master-inheriting compiler (also used automatically if `python-pptx` is absent). If no `.pptx`/`.potx` template or brand guide exists, select a preset with `--style-preset academic_16x9_navy` (or `conference_16x9_clean`, `symposium_4x3_classic`).

### Stage 3 — Six-Element Academic Refinement (Paper Mainline & Evidence Grounding)

When organizing from a research paper or refining a source deck, read `/app/work/template_source_index.json` and edit `/app/work/slide_plan.json` to ensure all **six required elements** are crisp and faithful:
1. **Paper Mainline (论文主线)**: Clear progression — Cover -> Research Problem & Motivation -> Method/Architecture -> Key Quantitative Results -> Limitations & Conclusions.
2. **Slide Structure (页结构)**: Respect target `slide_count`, `audience`, and `duration_minutes` from `/input/case.json`; one clear claim per slide; concise bullets (never dumping raw paragraphs).
3. **Figure & Table References (图表引用)**: Link actual extracted figures/tables from `/input/` with exact captions and matching body citations (`Fig. 1`, `Table 1`, `图 1`, `表 1`); never alter a single data number or table cell.
4. **Speaker Notes Logic (讲解逻辑)**: Populate `notes` on every slide with talking points, transitions, and explicit source locators.
5. **Template Constraints (模板约束)**: Keep `source_locator` accurate on every slide; let Script 2 handle safe-zone geometry, 2-column widescreen reflow, WCAG contrast, and `>= 14pt` auto-splitting.
6. **Export Rendering (导出渲染)**: Re-compile with your refined plan:

```bash
python3 /skills/weekly-skill/scripts/deck_template_adapter.py \
  --index /app/work/template_source_index.json \
  --plan /app/work/slide_plan.json \
  --engine auto \
  --out-pptx /app/output/adapted_presentation.pptx \
  --out-pdf /app/output/adapted_presentation.pdf \
  --preview-dir /app/output/slide_previews \
  --out-diff /app/output/adaptation_diff.json \
  --out-report /app/output/adaptation_report.md \
  --init-checkpoint /app/output/result.json
```

### Stage 4 — Independent OOXML, Content-Conservation & Visual Preview Verification

Run Script 3 to independently audit the serialized `.pptx`, rendered PDF/PNGs, `adaptation_diff.json`, and `/app/output/result.json`:

```bash
python3 /skills/weekly-skill/scripts/template_adaptation_verify.py \
  --pptx /app/output/adapted_presentation.pptx \
  --index /app/work/template_source_index.json \
  --diff /app/output/adaptation_diff.json \
  --result /app/output/result.json \
  --case-json /input/case.json \
  --pdf /app/output/adapted_presentation.pdf \
  --preview-dir /app/output/slide_previews \
  --out-audit /app/work/verify_audit.json
```

- Every error (`[VERIFY FAIL]`) MUST be fixed before finalizing (aspect-ratio mismatch, footer/logo collision, overlap, text overflow, `< 14pt` body text, stretched image, altered table cell, lost number, undeclared font substitution, missing PNG/PDF, or missing `output_contract` key).
- Visually inspect rendered `/app/output/slide_previews/slide_NN.png` images (cover, table slide, figure slide, dense content slide) to confirm clean typography, readable CJK/Latin glyphs, and zero visual defects.

### Stage 5 — Final Contract Check & Honest Reporting

Verify `/app/output/result.json` reflects the final pass, contains exact `case_id` and every `output_contract` field, and preserves all honest uncertainty disclosures (`[FONT_SUBSTITUTED]`, `[PLACEHOLDER_FALLBACK]`, `[SLIDE_SPLIT_OVERFLOW]`, `[IMAGE_MISSING]`, `[UNREADABLE]`, `[NOT_REPORTED]`, `[RENDER_FALLBACK]`). Do not fabricate benchmark scores or hide partial limitations.

---

## 4. Exception, Boundary & Honest Uncertainty Matrix

| Failure Mode / Boundary Condition | Deterministic Handling | Required Tag |
|---|---|---|
| Target template is `.potx` | Automatically convert `[Content_Types].xml` `template.main+xml` -> `presentation.main+xml` while preserving all masters/layouts/themes | Logged in `adaptation_diff.json` (`is_potx: true`) |
| Template font missing on Linux/Windows host | Probe via `fc-list`; substitute deterministically via CJK/Latin fallback chains in `resources/academic_template_presets.json` | `[FONT_SUBSTITUTED]` in diff, report & `result.json` |
| 4:3 -> 16:9 or 16:9 -> 4:3 reflow overflow | Reflow into safe content box avoiding logos/footers; try 2-column widescreen layout; if still dense at `14pt`, auto-split into `(1/2)`, `(2/2)` with zero text loss | `[SLIDE_SPLIT_OVERFLOW]` |
| Template lacks expected layout or placeholder | Select closest semantic layout and place aligned safe-zone containers inside template margins | `[PLACEHOLDER_FALLBACK]` |
| Low contrast between template accent and background (e.g., dark master/footer bar) | Compute WCAG 2.1 contrast (`>= 4.5:1` body, `>= 3.0:1` title); auto-select compliant dark/light text from palette | Recorded in `wcag_checks` |
| Referenced figure image missing or corrupt | Insert honest bordered placeholder card instead of fabricating plots; preserve caption & locator | `[IMAGE_MISSING]` |
| Source PDF page has CID/PUA garbling or empty OCR | Flag affected page/section in index and slides rather than guessing text | `[UNREADABLE]` |
| `python-pptx` not installed | Seamlessly switch to pure-stdlib OOXML master-inheriting compiler (`stdlib-ooxml`) | Recorded in `compiler.engine` |
| LibreOffice `soffice` unavailable for PDF export | Render real PDF + per-slide PNGs directly from serialized `.pptx` OOXML via Python vector renderer | `[RENDER_FALLBACK]` |
| Metadata/field absent from `/input/` files | Output explicit marker instead of guessing from filename/domain labels | `[NOT_REPORTED]` |
