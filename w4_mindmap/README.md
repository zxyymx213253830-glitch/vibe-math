# Academic Mindmap Provenance Builder (`w4_mindmap`)

A self-contained, deterministic Harbor Agent Skill that transforms raw scientific documents (papers, multi-document surveys, experimental proposals, project plans, meeting minutes, or domain knowledge bases) into **true editable multi-format mindmaps** (`JSON`, Markmap `Markdown`, `Mermaid`, `OPML 2.0`, layered `SVG`) plus **real rendered `PNG` & `PDF` visual previews**, backed by strict source-locator provenance and automated verification.

## Why This Skill Exists (Gaps in Baseline Agents)

Baseline LLM agents generating mindmaps directly in prose or raw Mermaid/SVG frequently fail in five reproducible ways:
1. **Unverified claims & metric drift**: numbers are altered, rounded inconsistently, or fabricated without exact page/paragraph provenance, and inferences are presented as direct facts.
2. **Wall-of-text nodes & broken hierarchy**: entire paragraphs get stuffed into diagram nodes, sibling granularity mixes macro sections with tiny details, or key sections (e.g., *Limitations*, *Methods*) are silently dropped.
3. **Visual collisions & clipping**: hand-written SVG coordinates cause overlapping text boxes, clipped CJK labels, or unreadable low-contrast colors.
4. **Syntax-broken or uneditable outputs**: unescaped characters break Mermaid parsers, or outputs are flat text lacking importable mindmap formats (OPML 2.0 / layered SVG).
5. **Hidden input failures**: scanned/garbled PDF pages or contradictory numbers across sources are silently glossed over instead of flagged.

This skill decouples **semantic structuring** (performed by the Agent over a compact indexed brief) from **deterministic source indexing, zero-overlap tree geometry, multi-format serialization, preview rendering, and adversarial verification** (performed by 3 standalone Python CLI tools).

## Architecture Overview

```text
submission/
  SKILL.md                                # Harbor Agent instructions & runtime contract
  README.md                               # Documentation, dependency matrix & reuse guide
  GITHUB_URL.txt                          # Public repository link
  scripts/
    mindmap_source_intake.py              # Script 1: Multi-format intake, locators, metrics & conflict cues
    mindmap_compile_render.py             # Script 2: Zero-overlap layout, 5 editable formats + PNG/PDF previews
    mindmap_grounding_verify.py           # Script 3: Strict structural, visual, grounding & contract verifier
  resources/
    mindmap_presets_rubric.json           # 6 academic archetypes, grammar limits, WCAG palettes & rubric
    mindmap_spec_template.md              # Declarative mindmap_spec.json blueprint & self-audit checklist
  examples/
    minimal_example.md                    # Illustrative end-to-end synthetic walkthrough (non-formal)
```

## Dependency Matrix (Zero-Dependency Baseline + Optional Accelerators)

All three scripts run on **Python 3.8+ standard library alone** without crashing when optional libraries or system binaries are absent. Optional packages/CLIs automatically accelerate PDF parsing, OCR, and raster/vector preview rendering:

| Capability | Stdlib Baseline | Optional Accelerators (Auto-Detected Cascade) |
|---|---|---|
| Markdown / TXT / LaTeX / XML / JATS / HTML / CSV / JSON / DOCX intake | Pure stdlib (`re`, `xml.etree`, `zipfile`, `csv`, `json`, `html.parser`) | `python-docx` (richer DOCX tables/styles) |
| PDF text extraction & scanned-page OCR | Graceful `[UNREADABLE]` fallback if no PDF backend exists | `pymupdf` (`fitz`) -> `pdfplumber` -> `pypdf` -> `pdftotext`; OCR via `pymupdf`/`pdftoppm` + `tesseract` |
| Layout & Editable exports (`.json`, `.md`, `.mmd`, `.opml`, `.svg`) | 100% pure stdlib deterministic engine | None required |
| Rendered `PNG` & `PDF` previews | Pure-Python zlib `PNG` + vector `%PDF-1.4` fallback | `cairosvg` -> `rsvg-convert` -> `inkscape` -> `matplotlib` (auto CJK font discovery via `font_manager` / `fc-list`) |
| Strict Grounding, SVG Geometry, WCAG & Contract Verifier | 100% pure stdlib (`xml.etree`, `struct`, `re`, `json`) | None required |

Optional install (if running outside the pinned Harbor scientific-python image):
```bash
pip install pymupdf matplotlib python-docx cairosvg
```

## Quickstart

```bash
# 1. Index all source materials under /input/
python3 scripts/mindmap_source_intake.py \
  --input-dir /input \
  --case-json /input/case.json \
  --task-md /input/task.md \
  --out-index /app/work/mindmap_source_index.json \
  --out-brief /app/work/case_brief.json

# 2. Generate a provenance-anchored starter spec
python3 scripts/mindmap_compile_render.py \
  --scaffold \
  --source-index /app/work/mindmap_source_index.json \
  --case-brief /app/work/case_brief.json \
  --out-spec /app/work/mindmap_spec.json

# 3. After refining /app/work/mindmap_spec.json, compile all formats + PNG/PDF previews + checkpoint
python3 scripts/mindmap_compile_render.py \
  --spec /app/work/mindmap_spec.json \
  --source-index /app/work/mindmap_source_index.json \
  --case-brief /app/work/case_brief.json \
  --out-dir /app/output \
  --layout auto \
  --mermaid-style auto \
  --palette okabe_ito \
  --init-checkpoint /app/output/result.json

# 4. Run strict grounding, visual collision, WCAG contrast & Harbor contract audit
python3 scripts/mindmap_grounding_verify.py \
  --mindmap-dir /app/output \
  --source-index /app/work/mindmap_source_index.json \
  --case-json /input/case.json \
  --result-json /app/output/result.json \
  --out-report /app/work/verify_report.json \
  --update-result \
  --strict
```

## Mindmap Structural Grammar & Visual Engineering

- **Zero-Overlap Layout Theorem**: Both `radial` (LPT-balanced left/right tree around a central root) and `lr` (left-to-right orthogonal tree) assign every depth level a strictly disjoint horizontal column band (`h_gap >= 56px`) and partition vertical spans per subtree bottom-up (`v_gap >= 18px`) using CJK-aware `unicodedata.east_asian_width` wrapping. Pairwise node bounding-box overlap is mathematically `0`, and Script 3 independently re-parses SVG `<rect>` coordinates to verify `0` overlaps and `0` canvas clips.
- **Cross-Branch Relation Separation**: Hierarchical parent-child edges use solid branch-colored cubic Beziers; non-hierarchical typed relations (`supports`, `causes`, `depends_on`, `contrasts_with`, `precedes`, `cites`, `conflicts_with`, `mitigates`) use dashed arrow curves plus a structured non-overlapping footer legend panel.
- **Colorblind-Safe WCAG Accessibility**: Ships two palettes (`okabe_ito` and `tol_muted`) with dedicated visual styling for `[NOT_REPORTED]` (dashed amber) and `[CONFLICT]` (dashed crimson). Every card foreground/background pair meets WCAG AA (>= 4.5:1; body labels exceed 7:1).
- **Scannability Limits**: Enforces concise labels (`<= 25` EN words / `<= 45` ZH chars hard gate; `<= 16` EN / `<= 28` ZH target), keeping verbose details in `note` and verbatim excerpts in `source_refs[].quote`.

## Editable Multi-Format Interoperability

| Output File | Editable In | Key Preserved Structure |
|---|---|---|
| `mindmap.json` | Any script / API / downstream agent | Full tree, `cross_links`, `epistemic_type`, `source_refs` (`source_id`, `section_id`, `paragraph_id`, `page`, `quote`), `bbox`, `uncertainties` |
| `mindmap.md` | Markmap, Obsidian, VS Code, Typora | YAML `markmap` header, `#`/`##`/`###`/`-` hierarchy, inline provenance/epistemic badges, cross-links & uncertainty appendix |
| `mindmap.mmd` | Mermaid Live, GitHub, Notion, GitLab | Valid `mindmap` or `flowchart LR` (with styled branch classes & dashed labeled cross-links) |
| `mindmap.opml` | XMind, MindNode, FreeMind, OmniOutliner | Valid OPML 2.0 XML with `_note`, `node_id`, `category`, `epistemic`, `source_ref` attributes |
| `mindmap.svg` | Inkscape, Adobe Illustrator, Figma | Layered semantic `<g>` groups (`layer_edges`, `layer_cross_links`, `layer_nodes`, `branch_0..N`, `node_N*`) |
| `mindmap.png` / `mindmap.pdf` | Any image/PDF viewer, PR review, paper appendix | High-resolution visual inspection snapshots |

## Scope, Limitations & Reuse Guide

- **Limitations**:
  - Pure-Python fallback rendering (used only if `cairosvg`, `rsvg-convert`, `inkscape`, and `matplotlib` are ALL unavailable) renders crisp structural geometry and ASCII labels in PDF, while non-ASCII CJK glyphs require `matplotlib` + a CJK font or an SVG renderer (`cairosvg`/`rsvg-convert`/`inkscape`).
  - Automatic quantitative grounding verifies numerical presence in cited source text; complex unit conversions (e.g., `0.5 s` rewritten as `500 ms`) should preserve the original source unit in `label` or `note` to avoid false alarms.
  - Scanned PDF pages without `tesseract` OCR installed cannot be read and are explicitly tagged `[UNREADABLE]`.
- **Reusing Outside Harbor**: All CLI paths are parameterized (`--input-dir`, `--spec`, `--out-dir`, etc.). Researchers and teams can directly import `resources/mindmap_presets_rubric.json` and call the three scripts in local literature-review pipelines, lab notebooks, or CI documentation checks.
