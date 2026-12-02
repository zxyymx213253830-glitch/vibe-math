---
name: w5-exp-diagram
description: >-
  Source-grounded compiler, surgical SVG editor, and dual visual-geometry + scientific-fidelity
  verifier for Experimental Apparatus Schematics, Numbered Process Flowcharts, and Multi-Phase
  Technical Roadmaps. Delivers true layered editable vector SVG (+ Mermaid mirror), real 300-DPI
  PNG and embedded-font vector PDF previews, and full element-to-source provenance mapping under
  the Harbor runtime contract.
---

# Experimental Apparatus Schematic & Technical Roadmap Skill (`w5-exp-diagram`)

## 1. Purpose & Scope

This skill converts actual scientific source materials (methods sections, apparatus inventories, biological protocols, engineering assembly sheets, tabular source data, or existing SVG figures) into **publication-ready, source-faithful, fully editable vector diagrams** with real rendered PNG/PDF previews and auditable element-level provenance.

### Supported Diagram Families
1. **Experimental Apparatus & Measurement Schematics (`apparatus_schematic`)**: Subsystem zones, equipment vector glyphs (`reactor`, `bioreactor`, `pump`, `valve`, `tank`, `filter`, `separator`, `laser`, `mirror`, `lens`, `sensor`, `detector`, `controller`, `daq`, `thermal_bath`, `sample_stage`, `microscope`, `chromatograph`), interface port distribution, local zoom/detail insets, operating parameter badges (with `[NOT_REPORTED]` honesty markers), and Okabe-Ito colorblind-safe typed flow lines (`fluid`, `gas`, `optical`, `electrical`, `data`, `feedback`, `thermal`, `waste`, `biological`).
2. **Multi-Phase Technical Roadmaps (`technical_roadmap`)**: Phased column banners, horizontal swimlane tracks, numbered task cards, method/input/output badges, decision/QC gate diamonds, parallel tracks, milestone checkpoints, and bottom-gutter feedback/iteration loops.
3. **Numbered Process Flowcharts (`process_flowchart`)**: Sequential step numbering matching source narrative 1-to-1, parallel branches, split/merge/reflux/waste paths, and explicit termination criteria.
4. **Source-Preserving Surgical SVG Editing (`--edit-svg --patch`)**: When `/input/` supplies an existing `.svg` to revise, applies declarative DOM patches (`replace_text`, `set_attr`, `update_style`, `reverse_arrow`, `relabel_legend`, `add_annotation`, `remove_element`, `expand_viewbox`) while preserving untouched layers, IDs, coordinates, and styles.

### Out of Scope (Respect Boundaries)
- Does **not** perform statistical regression, numerical curve fitting, or synthetic data generation.
- Does **not** critique or alter the scientific validity of the user's experimental protocol; faithfully represents what is stated in the source and flags ambiguities/omissions honestly.
- Does **not** fabricate missing specifications (temperatures, wavelengths, flow rates, concentrations, pressures, voltages, timings) or undocumented connections.

---

## 2. Harbor Runtime Contract & Execution Budget

| Contract Item | Mandatory Runtime Path / Rule |
|---|---|
| Installed skill root | `/skills/weekly-skill/` (`scripts/`, `resources/`, `examples/`) |
| Authoritative inputs | `/input/case.json`, `/input/task.md`, and **all actual source files** under `/input/` (PDF, Markdown, TXT, TeX, XML/JATS, DOCX, JSON, YAML, CSV/TSV, XLSX, existing SVG). Never infer content from filenames or domain labels. |
| Scratch workspace | `/app/work/` (`diagram_source_index.json`, `case_brief.json`, `diagram_spec.json` or `svg_patch.json`, `verify_report.json`) |
| Final deliverables | `/app/output/diagram.svg` (editable layered vector source), `/app/output/diagram.mmd` (Mermaid mirror when compiled from spec), `/app/output/diagram.png` (300-DPI raster preview), `/app/output/diagram.pdf` (vector PDF preview), `/app/output/diagram_provenance.json` (entity/edge/parameter-to-source ledger), `/app/output/result.json` |
| `result.json` schema | Must preserve exact verbatim `case_id` and populate **every** field declared in `/input/case.json` `output_contract`, plus honest `status` (`completed`/`partial`/`failed`), `sources`, `uncertainty`, and `change_records`. |
| Budget discipline | **64 model requests / 900 seconds / 16,384 tokens per response.** Save an honest `partial` checkpoint to `/app/output/result.json` immediately after Stage 3 compiles the first valid SVG/PNG/PDF, then refine and promote to `completed` only after Stage 4 `--strict` verification passes. |

---

## 3. Deterministic 6-Stage Execution Workflow

### Stage 1 — Multi-Format Source Intake & Environment Probe
Extract every actual file under `/input/` (with automatic PDF fallback `pymupdf -> pdfplumber -> pypdf -> pdftotext -> tesseract OCR` and full DOM inspection of any input `.svg`), plus discover installed CJK fonts and rendering backends:

```bash
python3 /skills/weekly-skill/scripts/diagram_source_intake.py \
  --input-dir /input \
  --out /app/work/diagram_source_index.json \
  --brief-out /app/work/case_brief.json
```

Read `/app/work/case_brief.json` first (and inspect relevant segments of `/app/work/diagram_source_index.json` or actual source files directly when nuance is needed). Check:
- `case_id` and `output_contract_fields`
- `recommended_mode` (`apparatus_schematic`, `technical_roadmap`, `process_flowchart`, or `svg_edit`)
- `existing_svgs` (if non-empty and the task asks to revise/edit an existing figure, **use Branch B: Surgical SVG Editing**, do NOT redraw from scratch!)
- `top_components`, `top_parameters`, `steps_detected`, `connections_detected`, `tabular_files`, `environment.recommended_cjk_font`.

---

### Stage 2 — Build Grounded Spec (Branch A) OR Surgical Patch (Branch B)

#### Branch A — Authoring a New Diagram (`apparatus_schematic` / `technical_roadmap` / `process_flowchart`)
Generate a provenance-linked starter spec:

```bash
python3 /skills/weekly-skill/scripts/schematic_roadmap_compiler.py \
  --scaffold \
  --source-index /app/work/diagram_source_index.json \
  --mode auto \
  --out /app/work/diagram_spec.json
```

Refine `/app/work/diagram_spec.json` directly against `/app/work/diagram_source_index.json` and `/input/task.md`:
- **Every node** must have `id`, `label`, `glyph` (from `/skills/weekly-skill/resources/diagram_symbols_palettes.json`), explicit `col`/`row` (or `phase`/`track` for roadmaps), verified `params` (verbatim values + units from source; write `"[NOT_REPORTED]"` if a requested parameter is absent from source), optional `step_num`, and a real `source_locator` (e.g. `protocol.md:L14` or `paper.pdf:p.3:b2`).
- **Every edge** must have `id`, `from`, `to` (exact upstream -> downstream direction matching the source!), `flow_type` (`fluid`, `gas`, `optical`, `electrical`, `data`, `feedback`, `thermal`, `waste`, `biological`, `dependency`), concise `label`, and a real `source_locator`.
- Group coupled apparatus into `zones` (for schematics) or ordered `phases` + optional `tracks` + `milestone` footers (for technical roadmaps). Add `insets` for local zoom details (e.g., microreactor bed cross-section or optical head geometry) when the source gives sub-component dimensions/details.
- If tabular source data (`.csv`/`.tsv`/`.xlsx`/`.json`) is supplied for chart/data callouts, map exact verified summary values with row locators; never guess or interpolate missing data.

#### Branch B — Source-Preserving Surgical SVG Editing (`svg_edit`)
When `/input/` contains an existing `.svg` to revise, author `/app/work/svg_patch.json` containing targeted operations (`replace_text`, `set_attr`, `update_style`, `reverse_arrow`, `relabel_legend`, `add_annotation`, `remove_element`, `expand_viewbox`), each carrying `source_locator` and `rationale`:

```json
{
  "case_id": "<exact case_id>",
  "operations": [
    {
      "op": "replace_text",
      "target_id": "temp-label",
      "new_text": "Reactor: 350 °C",
      "source_locator": "methods.md:L18",
      "rationale": "Update temperature to match revised methods table."
    },
    {
      "op": "reverse_arrow",
      "target_id": "edge-e3",
      "source_locator": "methods.md:L24",
      "rationale": "Correct reflux direction back to feed reservoir."
    }
  ],
  "uncertainty": []
}
```

---

### Stage 3 — Compile Editable SVG, Render Real 300-DPI PNG & Vector PDF + Early Checkpoint

#### Branch A (Compile from Spec):
```bash
python3 /skills/weekly-skill/scripts/schematic_roadmap_compiler.py \
  --spec /app/work/diagram_spec.json \
  --source-index /app/work/diagram_source_index.json \
  --out-dir /app/output \
  --dpi 300 \
  --renderer auto \
  --case-json /input/case.json \
  --init-checkpoint /app/output/result.json \
  --checkpoint-status partial
```

#### Branch B (Apply Surgical SVG Edit):
```bash
python3 /skills/weekly-skill/scripts/schematic_roadmap_compiler.py \
  --edit-svg /input/<existing_figure>.svg \
  --patch /app/work/svg_patch.json \
  --out-dir /app/output \
  --dpi 300 \
  --renderer auto \
  --case-json /input/case.json \
  --init-checkpoint /app/output/result.json \
  --checkpoint-status partial
```

**Why Early Checkpointing Matters:** Immediately after Stage 3, `/app/output/` already holds valid `diagram.svg`, `diagram.png`, `diagram.pdf`, `diagram_provenance.json`, and an honest `partial` `result.json` before spending extra turns on polish.

---

### Stage 4 — Independent Visual-Geometry, Scientific-Grounding & Contract Audit
Run the pure-stdlib verifier in `--strict` mode:

```bash
python3 /skills/weekly-skill/scripts/diagram_visual_grounding_verify.py \
  --svg /app/output/diagram.svg \
  --png /app/output/diagram.png \
  --pdf /app/output/diagram.pdf \
  --provenance /app/output/diagram_provenance.json \
  --source-index /app/work/diagram_source_index.json \
  --case-json /input/case.json \
  --result-json /app/output/result.json \
  --report /app/work/verify_report.json \
  --strict
```

The verifier independently enforces all 5 gates:
1. **Editable Vector SVG**: Valid XML, `viewBox`, semantic `<g id="...">` layers, real `<text>` nodes, zero raster-screenshot cheats, CJK font-stack declaration whenever CJK text is used.
2. **Visual Geometry**: Zero text-box overlaps, zero canvas clipping, readable typography (`>= 11px`), WCAG 2.1 contrast ratio (`>= 4.5:1` normal / `>= 3.0:1` large), and complete matching legend whenever `>= 2` flow types appear.
3. **Preview Integrity**: Valid non-empty PNG (`\x89PNG` + IHDR dimensions) and PDF (`%PDF-` ... `%%EOF`).
4. **Scientific Grounding**: Zero fabricated numeric parameters/units (`FABRICATED_PARAMETER`), valid `source_locator` on every node & edge (`UNGROUNDED_ELEMENT` / `INVALID_LOCATOR`), directed flow consistency (`REVERSED_FLOW_DIRECTION`), zero dangling edges, and full coverage of any `required_components`.
5. **Harbor `result.json` Contract**: Exact `case_id`, every `output_contract` field present and non-empty, plus honest `status`, `sources`, `uncertainty`, and `change_records`.

---

### Stage 5 — Visual Inspection & Targeted Iteration
If `--strict` reports any ERROR or WARNING:
- Read `/app/work/verify_report.json` to inspect exact conflicting elements, fabricated numbers, or missing fields.
- Visually inspect `/app/output/diagram.png` (if multimodal image viewing is available) to verify hierarchy, routing clarity, CJK rendering, and whitespace balance.
- Fix root causes in `/app/work/diagram_spec.json` (or `/app/work/svg_patch.json`), re-run Stage 3 and Stage 4 until `error_count == 0`.

---

### Stage 6 — Finalize Harbor `result.json`
Once Stage 4 passes with `error_count == 0` (and any custom `output_contract` fields in `/app/output/result.json` are enriched with grounded summaries — never `[PENDING_VERIFICATION]`):
- Re-run Stage 3 with `--checkpoint-status completed` (or update `result.json` directly while preserving all `output_contract` fields and real `change_records`), then re-run Stage 4 `--strict` one final time to confirm `PASS`.
- If unresolvable source gaps remain (e.g., unreadable scanned image with no OCR, missing critical equipment spec), keep `status: "partial"` (or `"completed"` with explicit `[NOT_REPORTED]` tags on the figure and detailed entries in `uncertainty`).

---

## 4. Visual Grammar & Reusable Assets

Refer to `/skills/weekly-skill/resources/diagram_symbols_palettes.json` and `/skills/weekly-skill/resources/diagram_quality_rubric.json`:
- **Colorblind-Safe Redundant Flow Encoding**: Every flow type combines a distinct Okabe-Ito hue, a WCAG-AA-verified label color, and a distinct dash pattern (`fluid` solid `#0072B2`, `gas` dashed `#007F99`, `optical` dash-dot `#D55E00`, `electrical` solid `#A66300`, `data` short-dash `#008764`, `feedback` loop-dash `#A84A80`, `thermal` long-dash `#C0392B`, `waste` dotted `#52606D`, `biological` solid `#2E7D32`, `dependency` solid `#1F4E79`).
- **CJK Font Safety**: Script 1 and Script 2 probe `fc-list` and `matplotlib.font_manager` and prepend the detected CJK font (`Noto Sans CJK SC` / `WenQuanYi Micro Hei` / `Microsoft YaHei` / `SimHei`) to SVG `<style>` and PDF Type-42 font embedding so Chinese labels never export as tofu boxes.
- **Orthogonal Port-Distributed Routing**: Multiple edges incident to the same module face receive staggered port slots; backward/feedback loops route cleanly along bottom gutter channels; edge labels use a greedy AABB collision solver with white pill halos.

---

## 5. Exception, Boundary & Failure Handling

| Condition / Failure Mode | Detection Mechanism | Deterministic Handling |
|---|---|---|
| Equipment spec / parameter omitted in source | Absent from `diagram_source_index.json` | Annotate `"[NOT_REPORTED]"` (visually highlighted in soft red pill) and record in `uncertainty`. **Never invent values.** |
| Conflicting connections or ambiguous step order | Multiple contradictory segments in `diagram_source_index.json` | Represent primary documented flow with exact locator, log conflict verbatim in `uncertainty`, do not silently guess. |
| Scanned / image-only PDF with no text layer | Script 1 detects `< 40` extracted chars | Automatically triggers `pymupdf + tesseract` OCR (capped at `--max-ocr-pages 15`); if unavailable, emits `[UNREADABLE]` warning and sets honest `partial` status. |
| Missing `rsvg-convert` / `cairosvg` / `inkscape` | Script 2 renderer probe | Automatically falls back to built-in `matplotlib` SVG-DOM vector renderer (300-DPI PNG + Type-42 embedded-font PDF), with stdlib emergency fallback if matplotlib is also absent. |
| Missing CJK fonts on host | Script 1/2 font probe + Script 3 `MISSING_CJK_FONT_STACK` | Prepends best available font and records exact `cjk_font` status in `export_check` and `uncertainty`. |
| Dense labels / canvas overflow / tiny fonts | Script 2 auto-canvas sizing & greedy label solver + Script 3 `TEXT_OVERLAP`/`CANVAS_CLIPPING`/`MIN_FONT_SIZE` | Compiler auto-expands canvas and staggers edge pills; verifier rejects `< 11px` text, clipping, or overlaps in `--strict` mode. |
| Existing SVG revision request | `existing_svgs` non-empty + revision instructions | Use `--edit-svg --patch` surgical DOM editing; untouched layers/IDs stay intact and every change is logged in `change_records`. |
