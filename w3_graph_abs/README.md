# Graphical Abstract Skill Package (`graphical-abstract-builder`)

A deterministic, reproducible, source-grounded Agent Skill for authoring, surgically editing, rendering, and auditing publication-grade scientific **Graphical Abstracts** (图形摘要).

## Key Capabilities

1. **Multi-Format Source & Data Extraction (`scripts/ga_source_extract.py`)**:
   - Reads Harbor contracts (`/input/case.json`, `/input/task.md`) plus primary papers (`.pdf`, `.md`, `.txt`, `.tex`, `.xml`/JATS, `.docx`, `.json`), tabular source data for charts (`.csv`, `.tsv`, `.xlsx`), existing editable `.svg` diagrams, and image assets.
   - Multi-backend PDF extraction cascade (`pymupdf -> pdfplumber -> pypdf -> pdftotext -> pdftoppm+tesseract OCR`) with CID/PUA garble detection.
   - Builds `ga_source_index.json` with stable locators (`file:p1:s02`, `data.csv:row3`), 4-pillar narrative candidates, figure/table captions, entity inventory, and a fast `numeric_index`.
   - Probes installed runtime tools and system fonts (`fc-list`) into `case_brief.json`.

2. **Parametric SVG Compiler, Source-Preserving Editor & Preview Renderer (`scripts/ga_svg_render_engine.py`)**:
   - Compiles declarative `ga_spec.json` into clean, layered, editable UTF-8 **SVG** with semantic `<g id="layer_...">` groups (`layer_background`, `layer_header`, `layer_panels`, `layer_connectors`, `layer_visuals`, `layer_charts`, `layer_annotations`, `layer_legend`, `layer_footer`).
   - Supports **6 journal presets** (`elsevier_wide` 1328x531, `nature_single` 1200x675, `cell_square` 1200x1200, `acs_banner` 1300x520, `science_wide` 1280x720, `ieee_wide` 1200x600) plus custom `WxH`.
   - Supports **4 layout archetypes**: `left_to_right_pipeline`, `before_vs_after_comparison`, `top_to_bottom_mechanism`, and `hub_and_spoke`.
   - Includes **9 editable geometric scientific primitives** (`molecule`, `cell_membrane`, `layered_device`, `crystal_lattice`, `pathway_chain`, `microfluidic_reactor`, `nanoparticle_core_shell`, `metric_callout`, `comparison_split`) and **4 data-bound embedded vector mini-charts** (`bar`, `grouped_bar`, `line`, `lollipop`) that bind directly to CSV/TSV source data with grayscale-safe dash/marker encoding.
   - Supports **Source-Preserving Surgical SVG Edit Mode (`--edit-svg --patch`)** for modifying existing vector figures without destroying original layers or paths, logging every edit in `change_records`.
   - Automatically exports **real PNG (`>= 300 DPI`) and vector PDF previews** via multi-backend cascade (`cairosvg -> rsvg-convert -> inkscape -> chromium -> built-in Matplotlib SVG-DOM vector renderer -> pure-Python PNG fallback`).
   - Emits `element_provenance.json` and early-checkpoint `result.json` matching every `output_contract` key.

3. **Dual Visual-Geometry & Scientific-Grounding Verifier (`scripts/ga_visual_grounding_verify.py`)**:
   - Pure-stdlib SVG XML parser auditing editable structure, aspect ratio, CJK-aware text bounding-box overlaps, canvas clipping, minimum font size (`>= 11px`), word-count clutter budget (`<= 160` words default), and exact **WCAG 2.1 contrast ratios** (`>= 4.5:1` normal / `>= 3.0:1` large text).
   - Verifies real exported PNG (`\x89PNG` magic bytes + IHDR pixel dimensions + aspect ratio) and PDF (`%PDF-` header) previews.
   - Verifies every quantitative metric displayed inside the SVG back to `ga_source_index.json` (catching fabricated statistics) and validates all `element_provenance.json` locators and `result.json` Harbor contract fields.

---

## Directory Structure

```text
submission/
├── SKILL.md                               # Agent operational workflow & Harbor runtime contract
├── README.md                              # Documentation, dependency matrix & design grammar
├── GITHUB_URL.txt                         # Public repository URL
├── scripts/
│   ├── ga_source_extract.py               # Script 1: Multi-format extractor + font/tool probe
│   ├── ga_svg_render_engine.py            # Script 2: SVG compiler, surgical editor, PNG/PDF renderer
│   └── ga_visual_grounding_verify.py      # Script 3: Visual-geometry, export & grounding verifier
├── resources/
│   ├── journal_ga_presets.json            # Journal canvas specs, WCAG-AA Okabe-Ito/Tol palettes, layers
│   └── ga_design_rubric.json              # Machine-readable visual & scientific fidelity rubric
└── examples/
    └── minimal_example.md                 # Illustrative end-to-end walkthrough
```

---

## Dependency & Optional-Accelerator Matrix

All three scripts run on **Python 3.8+ standard library** for text/CSV/TSV/XLSX/DOCX/XML/SVG parsing, SVG compilation, surgical SVG editing, provenance tracking, and dual verification. Optional libraries/CLI tools accelerate PDF parsing and raster/vector preview export gracefully:

| Capability | Baseline (Stdlib) | Optional Accelerators (Auto-Detected in Cascade Order) |
|---|---|---|
| Text / Markdown / LaTeX / XML / CSV / TSV / XLSX / DOCX / SVG extraction | Built-in (`csv`, `zipfile`, `xml.etree.ElementTree`, `re`) | `openpyxl` (fast `.xlsx`) |
| PDF text extraction & scanned OCR | Graceful `[UNREADABLE]` flag | `pymupdf` -> `pdfplumber` -> `pypdf` -> `pdftotext` -> `pdftoppm` + `tesseract` |
| Font discovery (Latin & CJK) | Safe generic stacks | `fc-list` (`fontconfig`) |
| SVG -> PNG (`>= 300 DPI`) & PDF preview export | Pure-Python valid PNG fallback | `cairosvg` -> `rsvg-convert` -> `inkscape` -> `chromium`/`chrome` -> `matplotlib` (built-in SVG-DOM vector renderer for both crisp PNG & searchable PDF) |
| Visual-geometry, WCAG contrast & grounding audit | 100% Python stdlib | None required |

Optional installation (if running outside Harbor):
```bash
pip install pymupdf pypdf matplotlib pillow cairosvg
```

---

## Visual Design Grammar & Reusable Standards

Defined in [resources/journal_ga_presets.json](resources/journal_ga_presets.json) and [resources/ga_design_rubric.json](resources/ga_design_rubric.json):

- **Journal Dimensions**:
  - **Elsevier** (`elsevier_wide`): `1328 x 531 px` (2.5:1, 300 DPI)
  - **Nature** (`nature_single`): `1200 x 675 px` (16:9, 300 DPI)
  - **Cell Press** (`cell_square`): `1200 x 1200 px` (1:1, 300 DPI)
  - **ACS** (`acs_banner`): `1300 x 520 px` (2.5:1, 300 DPI)
  - **Science** (`science_wide`): `1280 x 720 px` (16:9, 300 DPI)
  - **IEEE** (`ieee_wide`): `1200 x 600 px` (2.0:1, 300 DPI)
- **Colorblind-Safe, WCAG-AA Verified Palettes**:
  - `okabe_ito_clean`: Deepened Okabe-Ito hues (`#006BA6`, `#B84A00`, `#007B5A`, `#8F3D6F`) mathematically verified to clear `>= 5.2:1` WCAG contrast against `#FFFFFF` and `>= 4.8:1` against pastel panel fills.
  - `tol_muted_science`, `nature_editorial`, and `high_contrast_grayscale`: All verified `>= 4.7:1` contrast, paired with line dash patterns and distinct marker shapes for grayscale printing.
- **Legibility & Anti-Clutter Rules**:
  - Minimum font size `>= 11 px` (body `11.5-12 px`, panel headers `13.5-14.5 px`, title `17-20 px`).
  - Target `35-120` words per figure (hard default ceiling `160` words) to prevent cluttered text slides.
  - Semantic SVG layer order (`layer_background` -> `layer_footer`) ensures immediate editability in Inkscape, Adobe Illustrator, or Figma.

---

## Quickstart

```bash
# 1. Extract paper narrative, numeric anchors, data tables, and font capabilities
python3 scripts/ga_source_extract.py --input-dir /input --out-dir /app/work

# 2. Scaffold starter spec (edit /app/work/ga_spec.json with verified source content)
python3 scripts/ga_svg_render_engine.py --scaffold \
  --source-index /app/work/ga_source_index.json \
  --case-brief /app/work/case_brief.json \
  --spec /app/work/ga_spec.json

# 3. Compile editable SVG + render 300-DPI PNG & PDF previews + write provenance & result.json
python3 scripts/ga_svg_render_engine.py \
  --spec /app/work/ga_spec.json \
  --data-dir /input \
  --svg-out /app/output/graphical_abstract.svg \
  --png-out /app/output/graphical_abstract.png \
  --pdf-out /app/output/graphical_abstract.pdf \
  --provenance-out /app/output/element_provenance.json \
  --case-brief /app/work/case_brief.json \
  --init-checkpoint /app/output/result.json

# 4. Run dual visual-geometry, export, scientific-grounding & contract verification
python3 scripts/ga_visual_grounding_verify.py \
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

---

## Known Limitations & Honest Scope Boundaries

- **Complex organic illustrations**: Built-in primitives focus on clean schematic geometry (molecules, bilayers, device stacks, lattices, core-shell particles, reactors, pathways, and data-bound charts). Hand-drawn anatomical artwork still benefits from downstream refinement in Inkscape/Illustrator—which is why layered editable SVG output is prioritized.
- **Approximate font metrics**: Bounding-box overlap estimation uses CJK-aware glyph width models rather than full HarfBuzz shaping; always inspect the rendered PNG preview alongside the automated geometry gate.
- **Scientific truth vs structural verification**: Automated checks guarantee numeric/locator traceability and visual compliance, while domain accuracy of mechanistic summaries remains the responsibility of the reasoning Agent and human reviewers.
- **Fallback Matplotlib DOM renderer**: Handles standard SVG shapes, rounded boxes, arrows, polylines, basic polygons/paths, and text; complex CSS filters, gradients, or Bézier clip paths in third-party SVGs render with highest fidelity when `cairosvg`, `rsvg-convert`, `inkscape`, or `chromium` is installed.
