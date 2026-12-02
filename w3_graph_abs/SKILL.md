---
name: graphical-abstract-builder
description: >-
  Source-grounded, publication-grade Graphical Abstract (图形摘要) compiler, source-preserving SVG editor,
  multi-backend PNG/PDF preview renderer, and dual visual-geometry + scientific-grounding verifier.
  Activate whenever creating, editing, or auditing a single-page scientific graphical abstract, mechanism
  diagram, schematic workflow, or data-bound figure that requires editable layered SVG source, real
  high-DPI PNG/PDF previews, and strict element-to-paper provenance.
---

# Graphical Abstract Builder & Source-Preserving SVG Verifier

## 1. Scope & Core Principles

This skill converts primary scientific materials (papers, biological/physical descriptions, experimental protocols, CSV/TSV/XLSX chart source data, or existing vector SVGs) into a **reproducible, publication-grade single-page Graphical Abstract** covering the four narrative pillars (**Problem/Context -> Method/Mechanism -> Core Quantitative Outcomes -> Conclusion/Takeaway**) while preserving **full editability** and **element-level source traceability**.

Non-negotiable rules:
1. **Read actual input files first** (`/input/case.json`, `/input/task.md`, and every source PDF/MD/TXT/TeX/XML/CSV/TSV/XLSX/SVG under `/input/`). Never infer scientific numbers, biological pathways, or experimental parameters from filenames or domain labels.
2. **True editable vector source + real rendered previews**: Always deliver layered UTF-8 **SVG** (`/app/output/graphical_abstract.svg`) with semantic `<g id="...">` layers and editable `<text>` nodes **plus** real rendered high-DPI **PNG** (`/app/output/graphical_abstract.png`) and **PDF** (`/app/output/graphical_abstract.pdf`) previews for visual inspection.
3. **Source-preserving edit mode**: When the task asks to revise, re-label, recolor, or annotate an existing `.svg` diagram in `/input/`, use `--edit-svg` with a declarative patch JSON so unmodified vector geometry and layers are preserved verbatim and every change is logged in `change_records`.
4. **Zero fabricated numbers or ungrounded mechanisms**: Every displayed metric, data-bound chart value, entity label, and causal arrow direction must trace back to extracted source locators in `/app/output/element_provenance.json`. Use explicit honesty markers (`[NOT_REPORTED]`, `[UNREADABLE]`, `[UNVERIFIED]`, `[NEEDS_EXPERT_CHECK]`) whenever a requested value is absent or unreadable in source materials.
5. **Scientific judgement vs mechanical audit**: Deterministic scripts verify XML structure, layout collision, canvas clipping, font size, WCAG contrast, PNG/PDF export validity, numeric grounding, and Harbor schema compliance; biological/physical correctness of causal narratives remains a native scientific reasoning responsibility.

---

## 2. Harbor Runtime Contract & Budget Discipline

- **Installed skill root**: `/skills/weekly-skill/`
  - Scripts: `/skills/weekly-skill/scripts/ga_source_extract.py`, `ga_svg_render_engine.py`, `ga_visual_grounding_verify.py`
  - Reusable presets & rubric: `/skills/weekly-skill/resources/journal_ga_presets.json`, `ga_design_rubric.json`
- **Inputs (read-only)**: `/input/case.json`, `/input/task.md`, and source files under `/input/`.
- **Scratch directory**: `/app/work/` (`ga_source_index.json`, `case_brief.json`, `ga_spec.json` or `svg_patch.json`, `verification_report.json`).
- **Final deliverables**: `/app/output/`
  - `/app/output/graphical_abstract.svg` (editable layered vector source)
  - `/app/output/graphical_abstract.png` (rendered high-DPI PNG preview, `>= 300 DPI`)
  - `/app/output/graphical_abstract.pdf` (rendered vector PDF preview)
  - `/app/output/element_provenance.json` (element-to-paper locator & change mapping)
  - `/app/output/result.json` (contains verbatim `case_id`, ALL original `output_contract` fields from `/input/case.json`, honest `status`, `sources`, `uncertainty`, and `change_records`)
  - If `/input/case.json` or `/input/task.md` specifies additional or custom output filenames under `/app/output/`, satisfy those paths in addition to (or linked from) the canonical artifacts above.
- **Budget discipline (`64 model requests / 900s / 16384 tokens per response`)**:
  - Target `<= 6-10` tool turns total.
  - **Mandatory Stage-2 early checkpoint**: Write a valid, verified `/app/output/result.json` plus working SVG/PNG/PDF right after the first clean compile (`--init-checkpoint /app/output/result.json`), then refine layout/visuals incrementally. Never wait until the final turn to write `/app/output/`.

---

## 3. Standard Multi-Stage Workflow

### Stage 1 — Deterministic Source, Data, SVG & Font Extraction (1 call)

Run Script 1 on `/input` to parse all primary papers (PDF/MD/TXT/TeX/XML/JATS/DOCX), tabular chart data (CSV/TSV/XLSX/JSON), existing SVGs, and installed system fonts (`fc-list`):

```bash
python3 /skills/weekly-skill/scripts/ga_source_extract.py \
  --input-dir /input \
  --out-dir /app/work
```

Inspect `/app/work/case_brief.json` and `/app/work/ga_source_index.json`:
- Verify `case_id`, `output_contract`, `workflow_mode` (`graphical_abstract_from_paper`, `data_bound_graphical_abstract`, or `source_preserving_svg_edit`), `canvas_recommendation`, and `environment_capabilities`.
- Review `narrative_candidates`, `figures_and_tables`, `data_tables`, `existing_svg_inventory`, `entity_candidates`, `numeric_index`, and any `warnings` (`[UNREADABLE]` scanned pages or CID/PUA garble).
- For complex biological mechanisms or figures (e.g., primary biological sources for a specific figure), read the relevant raw source paragraphs and actual CSV/TSV/XLSX data rows directly before designing the visual plan.

---

### Stage 2 — Build Declarative Spec (or Surgical SVG Patch) & Render Early Checkpoint

#### Path A: Generating a New Graphical Abstract from Paper / Source Data

1. Optionally generate a schema-valid starter scaffold pre-populated with discovered preset and source locators:

```bash
python3 /skills/weekly-skill/scripts/ga_svg_render_engine.py \
  --scaffold \
  --source-index /app/work/ga_source_index.json \
  --case-brief /app/work/case_brief.json \
  --spec /app/work/ga_spec.json
```

2. Author `/app/work/ga_spec.json` by replacing all `[TO_FILL_FROM_SOURCE...]` items with concise, scientifically accurate, source-grounded content:
   - **Canvas preset**: Choose from `/skills/weekly-skill/resources/journal_ga_presets.json` (`elsevier_wide` 1328x531, `nature_single` 1200x675, `cell_square` 1200x1200, `acs_banner` 1300x520, `science_wide` 1280x720, `ieee_wide` 1200x600) or set explicit `width`/`height` if mandated by `case.json`/`task.md`.
   - **Palette**: Use a colorblind-safe, WCAG-AA verified palette (`okabe_ito_clean`, `tol_muted_science`, `nature_editorial`, or `high_contrast_grayscale`).
   - **Layout archetype**: Pick `left_to_right_pipeline`, `before_vs_after_comparison`, `top_to_bottom_mechanism`, or `hub_and_spoke`.
   - **Panels (`2-4` panels)**: Map the narrative arc (`problem`, `mechanism`, `results`, `takeaway`). Keep text crisp and scannable (`<= 120` words total; never a wall of text).
   - **Embedded scientific visuals**: Attach clean editable vector primitives (`molecule`, `cell_membrane`, `layered_device`, `crystal_lattice`, `pathway_chain`, `microfluidic_reactor`, `nanoparticle_core_shell`, `metric_callout`, `comparison_split`).
   - **Data-bound embedded charts**: When actual source CSV/TSV/JSON data is provided, attach a `chart` block (`bar`, `grouped_bar`, `line`, `lollipop`) referencing `source_csv`, `x_column`, `y_columns`, `unit`, and `source_refs` so values come directly from the raw data file with synced legends and grayscale-safe dash/marker differentiation.
   - **Directional connectors**: Specify `from`, `to`, `label`, `relation` (`activating`, `inhibiting`, `bidirectional`), `style` (`solid`, `dashed`), and `source_refs`.
   - **Annotations & Legend**: Include scale bars (`annotations: [{"type": "scale_bar", "label": "...", "source_refs": [...]}]`), condition badges (`conditions_note`), units, and legend mappings.

3. Compile SVG, render real PNG & PDF previews, emit `element_provenance.json`, and write the Stage-2 early checkpoint `/app/output/result.json`:

```bash
python3 /skills/weekly-skill/scripts/ga_svg_render_engine.py \
  --spec /app/work/ga_spec.json \
  --data-dir /input \
  --svg-out /app/output/graphical_abstract.svg \
  --png-out /app/output/graphical_abstract.png \
  --pdf-out /app/output/graphical_abstract.pdf \
  --provenance-out /app/output/element_provenance.json \
  --case-brief /app/work/case_brief.json \
  --init-checkpoint /app/output/result.json \
  --dpi 300
```

#### Path B: Source-Preserving Surgical Edit of an Existing SVG (`workflow_mode == source_preserving_svg_edit`)

1. Write `/app/work/svg_patch.json` containing only the required grounded operations (`replace_text`, `recolor`, `update_attr`, `add_legend`), each carrying exact `source_refs` locators from `/app/work/ga_source_index.json`.
2. Execute `--edit-svg` to patch the original vector DOM without destroying existing layers, paths, or geometry, and immediately render updated PNG/PDF previews and provenance:

```bash
python3 /skills/weekly-skill/scripts/ga_svg_render_engine.py \
  --edit-svg /input/<existing_figure.svg> \
  --patch /app/work/svg_patch.json \
  --svg-out /app/output/graphical_abstract.svg \
  --png-out /app/output/graphical_abstract.png \
  --pdf-out /app/output/graphical_abstract.pdf \
  --provenance-out /app/output/element_provenance.json \
  --case-brief /app/work/case_brief.json \
  --init-checkpoint /app/output/result.json \
  --dpi 300
```

---

### Stage 3 — Dual Visual-Geometry, Export & Scientific-Grounding Verification

Run Script 3 to audit SVG XML, semantic layers, bounding-box text collisions, canvas clipping, font size (`>= 11px`), word-count clutter budget, WCAG 2.1 contrast (`>= 4.5:1` normal / `>= 3.0:1` large), PNG/PDF magic bytes & dimensions, numeric metric grounding against `ga_source_index.json`, and Harbor `output_contract` compliance:

```bash
python3 /skills/weekly-skill/scripts/ga_visual_grounding_verify.py \
  --svg /app/output/graphical_abstract.svg \
  --png /app/output/graphical_abstract.png \
  --pdf /app/output/graphical_abstract.pdf \
  --provenance /app/output/element_provenance.json \
  --source-index /app/work/ga_source_index.json \
  --result-json /app/output/result.json \
  --case-json /input/case.json \
  --case-brief /app/work/case_brief.json \
  --strict \
  --report-out /app/work/verification_report.json
```

If Script 3 returns `FAIL` (exit code 1):
- Fix EVERY reported error deterministically in `/app/work/ga_spec.json` (or `svg_patch.json`) and re-run Stage 2 -> Stage 3 until `[PASS]` with `errors=0`.
- Visually inspect `/app/output/graphical_abstract.png` if multimodal/image inspection is available, verifying scientific narrative flow, biological/physical accuracy, and legibility.

---

### Stage 4 — Final Result Integrity & Handoff

Before finishing:
1. Confirm `/app/output/result.json` has `status: "completed"` (or `"partial"` with explicit `uncertainty` reasons if source data was genuinely missing/unreadable), verbatim `case_id`, all `output_contract` fields, `sources`, `uncertainty`, and `change_records`.
2. Confirm `/app/output/graphical_abstract.svg`, `/app/output/graphical_abstract.png`, `/app/output/graphical_abstract.pdf`, and `/app/output/element_provenance.json` all exist, are non-empty, and match the latest verified build.

---

## 4. Exception, Boundary & Recovery Matrix

| Failure / Boundary Condition | Detection Signal | Required Recovery Action |
|---|---|---|
| **Missing key metric or condition in paper** | Absent in `ga_source_index.json` / `numeric_index` | Never fabricate. Display `[NOT_REPORTED]` where required, or omit the ungrounded numeric claim and log it under `uncertainty` in `result.json`. |
| **Scanned PDF / garbled CID/PUA glyphs** | `warnings` contains `[UNREADABLE]` or CID/PUA alert | Use `tesseract` OCR fallback (automatic in Script 1 when installed) or inspect rendered PDF pages; tag unreadable items `[UNREADABLE]` rather than guessing. |
| **Entity or pathway direction ambiguity** | Conflicting statements or unspecified causality | Use `style: "dashed"` for hypothesized links, avoid overclaiming causality, and record `[NEEDS_EXPERT_CHECK]` in `uncertainty`. |
| **Text overlap or canvas clipping** | `TEXT_OVERLAP` / `CANVAS_CLIPPING` from Script 3 | Shorten panel bullet text, switch archetype (e.g., `nature_single` or `cell_square` for dense mechanisms), or reduce panel count to 3 clean stages; re-compile and re-verify. |
| **Font too small or wall-of-text clutter** | `FONT_TOO_SMALL` (`< 11px`) or `TEXT_CLUTTER_OVER_BUDGET` | Move verbose details out of the figure into caption/summary text in `result.json`; keep figure labels crisp (`35-120` words). |
| **Low color contrast / colorblind hazard** | `LOW_WCAG_CONTRAST` from Script 3 | Switch to `okabe_ito_clean`, `tol_muted_science`, or `high_contrast_grayscale` from `resources/journal_ga_presets.json`. |
| **Missing CJK font in Linux container** | `font_warnings` in `element_provenance.json` | Script 2 queries `fc-list` automatically; if no CJK font is installed, note the font fallback in `uncertainty` or prefer English scientific notation when allowed by the task. |
| **Missing SVG rasterizer (`cairosvg`/`inkscape`)** | `render_report.warnings` | Script 2 cascades automatically across `cairosvg -> rsvg-convert -> inkscape -> chromium -> matplotlib SVG-DOM vector renderer -> pure-Python PNG fallback` without crashing. |
| **Approaching 900s / 64-call budget** | Budget tracking | Preserve the verified Stage-2 checkpoint under `/app/output/`, update `status` and `uncertainty` honestly, and stop cleanly. |
