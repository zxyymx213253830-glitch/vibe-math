# Experimental Apparatus Schematic & Technical Roadmap Skill (`w5-exp-diagram`)

A self-contained, source-grounded Harbor Agent Skill for generating and surgically editing **Experimental Apparatus Schematics**, **Numbered Process Flowcharts**, and **Multi-Phase Technical Roadmaps** as true layered editable vector SVG (+ Mermaid mirror) alongside real 300-DPI PNG and embedded-font vector PDF previews.

---

## 1. Key Capabilities

- **Multi-Format Source Intake (`scripts/diagram_source_intake.py`)**: Extracts provenance-anchored apparatus components, operating parameters and units, numbered process steps, directed connections, decision/feedback branches, tabular data summaries, and existing SVG DOM inventories from `.pdf`, `.md`, `.txt`, `.tex`, `.xml`/JATS, `.html`, `.docx`, `.json`, `.yaml`, `.csv`/`.tsv`, `.xlsx`, and `.svg`.
- **Layered Editable Vector Compiler (`scripts/schematic_roadmap_compiler.py`)**:
  - **Apparatus Schematic Mode (`apparatus_schematic`)**: Subsystem zones, 20+ vector equipment glyphs (`reactor`, `bioreactor`, `pump`, `valve`, `tank`, `filter`, `separator`, `laser`, `mirror`, `lens`, `sensor`, `detector`, `controller`, `daq`, `thermal_bath`, `sample_stage`, `microscope`, `chromatograph`), distributed interface ports, local detail insets, parameter spec badges (`[NOT_REPORTED]` honesty support), and Okabe-Ito colorblind-safe typed flow connectors.
  - **Technical Roadmap Mode (`technical_roadmap`)**: Phased column banners, horizontal swimlane tracks, numbered task cards, decision diamonds, milestone footers, and dedicated bottom-gutter feedback/iteration channels.
  - **Surgical SVG Editing (`--edit-svg --patch`)**: Preserves untouched layers, IDs, coordinates, and styles on existing SVGs while applying auditable DOM patches (`replace_text`, `set_attr`, `update_style`, `reverse_arrow`, `relabel_legend`, `add_annotation`, `remove_element`, `expand_viewbox`).
  - **Real PNG & Vector PDF Export**: Multi-backend renderer (`rsvg-convert -> cairosvg -> inkscape -> built-in matplotlib SVG-DOM vector renderer -> stdlib fallback`) with CJK font auto-detection and Type-42 TrueType PDF font embedding.
- **Independent Dual Verifier (`scripts/diagram_visual_grounding_verify.py`)**: Pure Python stdlib auditor verifying editable SVG structure, zero text-box overlap, zero canvas clipping, font size `>= 11px`, WCAG 2.1 contrast (`>= 4.5:1` / `3.0:1`), multi-flow legend completeness, valid PNG/PDF binaries, zero fabricated parameters/units, provenance locator validity, flow direction consistency, and Harbor `result.json` output contract compliance.

---

## 2. Package Layout

```text
submission/
├── SKILL.md                                     # Harbor Agent Skill specification & workflow
├── README.md                                    # Documentation, dependency matrix & reuse guide
├── GITHUB_URL.txt                               # Public repository URL
├── scripts/
│   ├── diagram_source_intake.py                 # Script 1: Multi-format source & SVG DOM indexer
│   ├── schematic_roadmap_compiler.py            # Script 2: Layered SVG compiler, patcher & renderer
│   └── diagram_visual_grounding_verify.py       # Script 3: Pure-stdlib visual + grounding verifier
├── resources/
│   ├── diagram_symbols_palettes.json            # Reusable equipment glyphs, Okabe-Ito flows, WCAG pairs
│   └── diagram_quality_rubric.json              # Visual & scientific fidelity checklist + failure catalog
└── examples/
    └── minimal_example.md                       # Clearly labeled illustrative end-to-end walkthrough
```

---

## 3. Dependency & Optional Accelerator Matrix

All three scripts run cleanly on **Python 3.8+ standard library** for SVG compilation, surgical XML patching, Mermaid export, and independent verification. Optional packages/CLIs accelerate PDF extraction and raster/PDF rendering gracefully without ever crashing if absent:

| Capability | Stdlib Baseline | Optional Accelerators (Auto-Detected in Priority Order) |
|---|---|---|
| SVG Compilation & Surgical Patching | `xml.etree.ElementTree`, `json`, `re`, `math` | None required |
| Visual & Grounding Verification | 100% Python stdlib (`struct`, `xml`, `re`) | None required |
| PNG (300 DPI) & Vector PDF Rendering | Emergency minimal stdlib PNG/PDF writer | `rsvg-convert` -> `cairosvg` -> `inkscape` -> `matplotlib` (built-in SVG-DOM vector renderer, embeds Type-42 CJK/Latin fonts) |
| PDF Source Extraction | Graceful fallback warning if absent | `pymupdf` (`fitz`) -> `pdfplumber` -> `pypdf` -> `pdftotext` -> `tesseract` OCR (scanned PDFs) |
| DOCX / XLSX / CSV / XML / SVG Intake | Pure stdlib (`zipfile`, `xml`, `csv`) | `python-docx`, `pyyaml` |
| CJK Font Discovery | Safe fallback stack in SVG `<style>` | `fc-list` (fontconfig), `matplotlib.font_manager` |

---

## 4. Quickstart

```bash
# 1. Extract and index actual sources under /input/
python3 scripts/diagram_source_intake.py \
  --input-dir /input \
  --out /app/work/diagram_source_index.json \
  --brief-out /app/work/case_brief.json

# 2. Generate a starter declarative spec (then refine against case_brief.json)
python3 scripts/schematic_roadmap_compiler.py \
  --scaffold \
  --source-index /app/work/diagram_source_index.json \
  --mode auto \
  --out /app/work/diagram_spec.json

# 3. Compile layered SVG + Mermaid + 300-DPI PNG + Vector PDF + Provenance + result.json
python3 scripts/schematic_roadmap_compiler.py \
  --spec /app/work/diagram_spec.json \
  --source-index /app/work/diagram_source_index.json \
  --out-dir /app/output \
  --dpi 300 \
  --case-json /input/case.json \
  --init-checkpoint /app/output/result.json \
  --checkpoint-status completed

# 4. Run strict independent visual-geometry + scientific-grounding + contract verification
python3 scripts/diagram_visual_grounding_verify.py \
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

### Surgical Editing of an Existing SVG

```bash
python3 scripts/schematic_roadmap_compiler.py \
  --edit-svg /input/existing_figure.svg \
  --patch /app/work/svg_patch.json \
  --out-dir /app/output \
  --dpi 300 \
  --case-json /input/case.json \
  --init-checkpoint /app/output/result.json \
  --checkpoint-status completed
```

---

## 5. Visual Grammar & Design Principles

- **Semantic SVG Layering**: Every compiled `diagram.svg` separates `layer-background`, `layer-zones`, `layer-edges`, `layer-nodes`, `layer-edge-labels`, `layer-insets`, `layer-annotations`, `layer-legend`, and `layer-header` so human reviewers can select, edit, restyle, or hide layers directly in Inkscape, Adobe Illustrator, or Figma.
- **Okabe-Ito Colorblind-Safe Flow Coding**: Distinct hues + distinct dash patterns + WCAG-AA-verified (`>= 4.5:1`) label text colors ensure unambiguous readability in both color and grayscale printouts.
- **Zero-Overlap Orthogonal Layout**: Staggered multi-edge face ports, obstacle-detouring Manhattan routing, bottom-gutter feedback channels, and a greedy 2D AABB edge-label collision solver eliminate tangled arrows and colliding labels.
- **Zero Hallucination**: Every number+unit appearing in the SVG is audited against the raw source index; unspecified values render explicitly as `[NOT_REPORTED]`.

---

## 6. Known Limitations & Reuse Guide

- **Complex arbitrary CSS / SVG filters**: When rendering third-party SVGs via the built-in `matplotlib` SVG-DOM fallback (when `rsvg-convert`/`cairosvg`/`inkscape` are not installed), complex SVG `<filter>` blurs, `<linearGradient>` meshes, and elliptical arc `A` curves are simplified; install `rsvg-convert` or `cairosvg` for full CSS/filter fidelity on heavily stylized third-party SVGs.
- **Heuristic intake vs. LLM grounding**: Script 1's regex/keyword extractor creates a high-recall provenance-indexed scaffold, while final entity names, directional flow verification, and scientific layout grouping should always be reviewed and refined in `diagram_spec.json` against the indexed source segments before compiling.
- **Reusing & Extending**: Add custom equipment glyphs or institutional palettes directly in `resources/diagram_symbols_palettes.json`, or integrate `diagram_visual_grounding_verify.py --strict` as a CI pre-commit gate for manuscript figures.
