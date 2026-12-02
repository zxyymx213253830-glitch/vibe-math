---
name: sci-data-chart-studio
description: >-
  Deterministic publication-grade scientific data chart generation, journal styling,
  source-preserving SVG/spec surgical editing, bidirectional data-to-primitive provenance,
  and automated visual-integrity & data-grounding verification. Activate for any scientific
  plotting, figure revision, journal formatting, or chart-auditing task.
---

# Scientific Data Chart Studio (`sci-data-chart-studio`)

## 1. Harbor Runtime Contract & Execution Discipline

- **Installed skill root**: `/skills/weekly-skill/`
  - `scripts/chart_data_intake.py` — Multi-format source profiler, stats engine, entity & font detector
  - `scripts/sci_chart_compiler.py` — Publication chart compiler (`matplotlib` Agg + pure-stdlib SVG fallback) & source-preserving surgical editor (`--patch-spec`, `--edit-svg`)
  - `scripts/chart_visual_data_verify.py` — Independent 7-gate visual-integrity, raw-data recomputation, and contract verifier
  - `resources/journal_chart_presets.json` — Nature/Science/Cell/IEEE presets, Okabe-Ito/Tol palettes, dual-encoding & CJK/Latin font stacks
  - `resources/chart_integrity_rubric.json` — Six-checkpoint verification rubric & tolerance spec
- **Authoritative inputs**: Read `/input/case.json`, `/input/task.md`, and all real source files under `/input/` (`.csv`, `.tsv`, `.xlsx`, `.json`, `.jsonl`, `.md`, `.pdf`, `.svg`, `.py`). Never guess values from filenames or domain labels; never fabricate missing observations, p-values, or software state.
- **Working & deliverable directories**:
  - Scratch files: `/app/work/` (`chart_data_index.json`, `case_brief.json`, `chart_spec.json`, `verify_report.json`)
  - Final deliverables: `/app/output/`
    1. `chart.svg` — Layered editable vector SVG (`<text>` preserved, never converted to outlined `<path>` curves)
    2. `chart.pdf` — Editable vector PDF (`pdf.fonttype=42` TrueType embedding)
    3. `chart.png` — Real 300-DPI raster preview for visual inspection
    4. `plot_spec.json` — Normalized declarative chart specification (or `svg_edit_ops.json` for SVG-edit cases)
    5. `reproduce_chart.py` — Standalone deterministic script regenerating identical exports from `/input/`
    6. `chart_provenance.json` — Bidirectional map (`primitives_to_source` + `source_to_primitives`), SHA-256 hashes, font audit, and `change_records`
    7. `result.json` — Exact verbatim `case_id`, every required field in `/input/case.json` `output_contract`, plus honest `status`, `editable_sources`, `exports`, `sources`, `uncertainty`, and `change_records`
- **Budget discipline (64 requests / 900 s / 16384 tokens)**: Save an honest `status: "partial"` checkpoint via `--init-checkpoint /app/output/result.json` immediately in Stage 2, then refine, verify, visually inspect `chart.png`, and promote to `status: "completed"`. Always run Python with `-B` (`python3 -B`) so no `__pycache__` is created.

## 2. Non-Negotiable Scientific Visualization Standards

1. **Data-to-Pixel Exactness**: Every bar height, error bar, jittered point, line vertex, regression slope/$R^2$, and heatmap cell MUST be computed deterministically from `/input/` raw files. Zero hardcoded/hallucinated data points.
2. **Statistical Honesty**:
   - Bar charts encoding magnitude MUST include zero (`0`) in `y_lim` unless an explicit scientific `zero_baseline_justification` is documented in `plot_spec.json` and `result.json`.
   - Every error bar or uncertainty band MUST explicitly state its definition (`SD`, `SEM`, `95% CI`, or `IQR`) in rendered figure text.
   - Summary figures MUST disclose sample size `n` (e.g., `n = 5/group`) and document any excluded `NaN`/missing rows in `uncertainty`.
   - Do not invent statistical test claims; only display significance brackets grounded in `/input/` materials or explicit workorder specs.
3. **Six-Checkpoint Publication Rigor**:
   - *Scientific entities*: Preserve exact spelling/casing of genes, proteins, species, compounds, and units from primary sources.
   - *Spatial layout*: Zero overlapping `<text>` bounding boxes, zero canvas clipping, clear `(a)`/`(b)` multi-panel alignment.
   - *Data encoding*: Colorblind-safe Okabe-Ito or Paul Tol palettes paired with dual encoding (distinct markers/linestyles) and WCAG AA contrast (`>= 4.5:1`).
   - *Annotations & CJK safety*: Explicit axis labels with exact units (`(uM)`, `(h)`, `(mV)`, `%`); use discovered CJK sans-serif font stack whenever Chinese/CJK text is present to avoid tofu boxes.
   - *Editable source*: Keep SVG text as `<text>` (`svg.fonttype='none'`), PDF fonts as TrueType (`pdf.fonttype=42`), and preserve untouched layers/IDs during `--edit-svg` surgical edits.
   - *Export quality*: Deliver all three exports (`chart.svg`, `chart.pdf`, `chart.png` at `>= 300 DPI`) and inspect `chart.png` before finalizing.

## 3. Five-Stage Executable Workflow

### Stage 1 — Multi-Format Intake, Stats Profiling & Font Discovery

```bash
python3 -B /skills/weekly-skill/scripts/chart_data_intake.py \
  --input-dir /input \
  --out-dir /app/work
```

Read `/app/work/case_brief.json` and `/input/task.md` completely:
- Confirm `case_id`, all `output_contract` required fields, and whether the task is (A) **from-data chart generation**, (B) **declarative spec revision**, or (C) **source-preserving edit of an existing `/input/*.svg`**.
- Inspect `/app/work/chart_data_index.json` for exact column names, units, per-group `n`/`mean`/`sd`/`sem`/`ci95_half` with row locators, extracted primary-PDF biological entities, existing SVG layers, and discovered Latin/CJK fonts.

### Stage 2 — Scaffold Spec, Compile First Draft & Write Early Checkpoint

For **from-data generation** (Paths A/B):

```bash
python3 -B /skills/weekly-skill/scripts/sci_chart_compiler.py \
  --index /app/work/chart_data_index.json \
  --scaffold /app/work/chart_spec.json
```

Review and refine `/app/work/chart_spec.json` to match `/input/task.md` verbatim (panel layout, exact journal preset, axis titles & units, error-bar definition, significance brackets, scientific entity labels, and figure caption), then compile + save an early checkpoint:

```bash
python3 -B /skills/weekly-skill/scripts/sci_chart_compiler.py \
  --spec /app/work/chart_spec.json \
  --input-dir /input \
  --out-dir /app/output \
  --presets-file /skills/weekly-skill/resources/journal_chart_presets.json \
  --init-checkpoint /app/output/result.json \
  --case /input/case.json \
  --status partial
```

*(If `matplotlib` is unavailable in the container, `sci_chart_compiler.py` automatically falls back to `--stdlib-svg` pure-Python vector SVG + PNG/PDF export.)*

### Stage 3 — Surgical Source-Preserving Edits (When Revising Specs or Existing SVGs)

- **Declarative chart revision (`--patch-spec`)**: Write `/app/work/spec_patch.json` with targeted operations (`update_palette`, `set_journal_preset`, `update_axis`, `set_panel_field`, `add_significance_bracket`, `remove_significance_bracket`, `update_entity_label`, `update_title`, `update_caption`) and run:

```bash
python3 -B /skills/weekly-skill/scripts/sci_chart_compiler.py \
  --spec /app/work/chart_spec.json \
  --patch-spec /app/work/spec_patch.json \
  --in-place \
  --input-dir /input \
  --out-dir /app/output \
  --presets-file /skills/weekly-skill/resources/journal_chart_presets.json \
  --init-checkpoint /app/output/result.json \
  --case /input/case.json \
  --status partial
```

- **Existing SVG figure revision (`--edit-svg`, Path C)**: Write `/app/work/svg_ops.json` using `replace_text`, `set_attr`, `update_style_palette`, `add_annotation`, or `inject_provenance` (preserving all untouched layers, IDs, and geometry) and run:

```bash
python3 -B /skills/weekly-skill/scripts/sci_chart_compiler.py \
  --edit-svg /input/<existing_figure>.svg \
  --svg-ops /app/work/svg_ops.json \
  --out-dir /app/output \
  --init-checkpoint /app/output/result.json \
  --case /input/case.json \
  --status partial
```

### Stage 4 — Independent 7-Gate Verification & Visual Inspection

Run Script 3 in `--strict` mode to independently recompute every plotted value from `/input/` raw files and audit visual/layout/contract gates:

```bash
python3 -B /skills/weekly-skill/scripts/chart_visual_data_verify.py \
  --out-dir /app/output \
  --index /app/work/chart_data_index.json \
  --case /input/case.json \
  --input-dir /input \
  --report /app/work/verify_report.json \
  --strict
```

- Fix every `ERROR` finding (e.g., `BAR_TRUNCATED_Y_AXIS`, `UNLABELED_ERROR_BAR`, `MISSING_SAMPLE_SIZE`, `MISSING_AXIS_UNIT`, `DATA_MISMATCH`, `TEXT_OVERLAP`, `TEXT_CLIPPED`, `CONTRACT_MISSING_FIELD`) and re-run until `error_count == 0`.
- Visually inspect `/app/output/chart.png` (and `/app/output/chart.svg` text hierarchy) to confirm balanced spacing, publication legibility, CJK rendering, and domain accuracy beyond automated checks.

### Stage 5 — Finalize Deliverables & Promote Contract Status

Re-emit `/app/output/result.json` with `--status completed` (ensuring every custom `output_contract` field from `/input/case.json` is accurately populated with real values and honest uncertainty notes), then re-verify with `--strict`:

```bash
python3 -B /skills/weekly-skill/scripts/sci_chart_compiler.py \
  --spec /app/work/chart_spec.json \
  --input-dir /input \
  --out-dir /app/output \
  --presets-file /skills/weekly-skill/resources/journal_chart_presets.json \
  --init-checkpoint /app/output/result.json \
  --case /input/case.json \
  --status completed

python3 -B /skills/weekly-skill/scripts/chart_visual_data_verify.py \
  --out-dir /app/output \
  --index /app/work/chart_data_index.json \
  --case /input/case.json \
  --input-dir /input \
  --report /app/work/verify_report.json \
  --strict
```

## 4. Exception, Boundary & Honesty Matrix

| Edge Case / Failure Mode | Deterministic Detection | Recovery & Honest Reporting |
|---|---|---|
| Missing / NaN / Inf table cells | Flagged in Script 1 `column_profiles` & Script 2 `excluded_rows` | Exclude non-numeric rows cleanly without inventing imputations; log exact excluded row numbers in `chart_provenance.json` and `result.json` `uncertainty`. |
| Missing column or non-existent source file | Script 2 raises `FileNotFoundError` / Script 3 flags `SOURCE_NOT_FOUND` | Never fabricate values; tag `[MISSING_IN_SOURCE]` in `result.json` and `status: "partial"`. |
| Extreme value span (`>= 3` orders of magnitude) | Script 1 `magnitude_orders >= 3.0` warning | Evaluate `"y_scale": "log"` on line/scatter panels; for bar charts keep linear zero-baseline or switch to box/strip + log axis with explicit disclosure. |
| Long category labels or crowded ticks | Script 1 `max_label_len > 24`; Script 3 `TEXT_OVERLAP` / `TEXT_CLIPPED` | Rotate x-ticks, widen figure (`nature_double` / `presentation_wide`), or adjust `grid_layout` until `TEXT_OVERLAP == 0`. |
| Chinese / CJK labels without CJK font | Script 1 `cjk_ready: false`; Script 3 `GARBLED_TEXT` | Probe installed CJK fonts via `fc-list` / `font_manager`; if none exist, note `[PARTIAL_FALLBACK]` in `uncertainty` and preserve UTF-8 `<text>` in SVG. |
| Scanned PDF with no text layer | Script 1 marks PDF `[UNREADABLE]` | Render pages via `pdftoppm`/`pymupdf` or run OCR tool if installed; tag unverified numeric reads `[UNVERIFIED]`. |
| Existing SVG has outlined text (`0 <text>` nodes) | Script 1 `outlined_text_suspected: true`; Script 3 `OUTLINED_NON_EDITABLE_TEXT` | Preserve background artwork layer and add clean editable `<text>` overlay layer rather than corrupting paths; document in `change_records`. |
| `matplotlib` unavailable in runtime | Script 2 auto-switches to `--stdlib-svg` | Emit pure-Python vector `chart.svg` + `pymupdf`/`rsvg-convert`/stdlib `chart.png` & `chart.pdf`; record `render_backend` honestly in provenance. |

## 5. Standard Uncertainty Tags

Use exact tags in `result.json["uncertainty"]` whenever applicable:
- `[NOT_REPORTED]` — Requested metadata (e.g., statistical test name, unit, or replicate count) is absent from all `/input/` materials.
- `[UNREADABLE]` — Scanned PDF or corrupted input could not be parsed cleanly.
- `[UNVERIFIED]` — Value extracted from prose/OCR could not be independently cross-checked against a tabular source file.
- `[MISSING_IN_SOURCE]` — Referenced file, sheet, or column does not exist under `/input/`.
- `[PARTIAL_FALLBACK]` — Rendered via pure-stdlib fallback or missing system CJK font.
