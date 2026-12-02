# Academic PPT Template & Format Adaptation Skill (`academic-ppt-template-adapter`)

A deterministic, reproducible Agent Skill for **Bohrium `ppt-710fbc72` (学术 PPT 模板与格式适配)**. It adapts legacy academic slide decks or research papers into target institutional/conference `.pptx`/`.potx` templates or brand style guides while guaranteeing:

1. **Genuine OOXML template inheritance** (`slide` -> `slideLayout` -> `slideMaster` -> `theme1.xml`, logos, footers, safe margins, and automatic `.potx` -> `.pptx` MIME normalization) across **every slide from 1 to N**.
2. **Mathematical 4:3 ↔ 16:9 safe-zone reflow** with CJK + Latin line-wrap estimation, WCAG 2.1 contrast protection, aspect-ratio-locked image scaling (`<= 3%` distortion), and zero-loss overflow auto-splitting (never shrinking body text below `14pt`).
3. **100% verbatim scientific content conservation** (numbers, units, table cells, equations, figure/table references, citations, and speaker notes) paired with slide-level evidence locators.
4. **Independent OOXML, visual preview, and Harbor contract verification** producing real editable `.pptx`, rendered `.pdf`, per-slide `.png` previews, `adaptation_diff.json`, `adaptation_report.md`, and `result.json`.

---

## Package Structure

```text
submission/
├── SKILL.md                                 # Agent runtime instructions & Harbor contract
├── README.md                                # Engineering documentation & reuse guide
├── GITHUB_URL.txt                           # Public repository link
├── scripts/
│   ├── template_style_extract.py            # Script 1: OOXML template, font, source deck & paper extractor
│   ├── deck_template_adapter.py             # Script 2: Template migration, safe-zone reflow & PDF/PNG renderer
│   └── template_adaptation_verify.py        # Script 3: Independent OOXML, visual & content-conservation verifier
├── resources/
│   ├── template_adaptation_rubric.json      # Quantitative geometry, typography, WCAG & conservation thresholds
│   └── academic_template_presets.json       # Reusable 16:9 / 4:3 academic palettes & CJK/Latin font fallback chains
└── examples/
    └── minimal_example.md                   # Illustrative 4:3 -> 16:9 adaptation walkthrough (not a formal case)
```

---

## Dependency Matrix (Zero-Dependency Baseline + Optional Accelerators)

All three scripts run on **Python 3.8+ standard library** for core OOXML template extraction, master-inheriting `.pptx` compilation, and structural/content verification, and automatically accelerate when optional scientific/office tools are present:

| Component | Baseline (Stdlib Only) | Optional Accelerators (Auto-Detected) | Behavior When Missing |
|---|---|---|---|
| Template & source `.pptx`/`.potx` parsing | `zipfile` + `xml.etree.ElementTree` | — | Full OOXML support natively |
| `.pptx` template-inheriting compilation | Built-in `stdlib-ooxml` engine | `python-pptx` (`pip install python-pptx`) | Seamlessly falls back to `stdlib-ooxml` |
| Source `.pdf` text extraction | `.md`/`.txt`/`.tex` natively | `pymupdf` -> `pdfplumber` -> `pypdf` -> `pdftotext` | Flags `[UNREADABLE]` cleanly if all absent |
| System font probing | OS font directory scan | `fc-list` (`fontconfig`) | Deterministic fallback chain + `[FONT_SUBSTITUTED]` |
| Exported PDF + PNG slide previews | — | Tier 1: `soffice` + `pdftoppm`/`pymupdf`; Tier 2: `matplotlib` + `Pillow` (parses serialized `.pptx` XML directly) | Records `[RENDER_FALLBACK]` on Tier 2 |
| Image dimensions & PNG blank check | Pure-stdlib PNG/JPEG/GIF/BMP header parser | `Pillow` (`PIL`) | Pure-stdlib parser handles dimensions & size check |

Install optional accelerators on Ubuntu/Debian containers if desired:

```bash
pip install python-pptx pymupdf pypdf matplotlib pillow
apt-get install -y libreoffice poppler-utils fontconfig fonts-noto-cjk fonts-dejavu-core
```

---

## Quickstart (End-to-End Local or Container Run)

```bash
# 1. Extract target template geometry, theme, fonts (fc-list), source deck & paper evidence
python3 scripts/template_style_extract.py \
  --input-dir /input \
  --extract-media-dir /app/work/source_media \
  --out-index /app/work/template_source_index.json \
  --out-brief /app/work/case_brief.json

# 2. Adapt deck/plan into target template, render PDF + PNG previews, write diff/report & checkpoint
python3 scripts/deck_template_adapter.py \
  --index /app/work/template_source_index.json \
  --emit-draft-plan /app/work/slide_plan.json \
  --engine auto \
  --out-pptx /app/output/adapted_presentation.pptx \
  --out-pdf /app/output/adapted_presentation.pdf \
  --preview-dir /app/output/slide_previews \
  --out-diff /app/output/adaptation_diff.json \
  --out-report /app/output/adaptation_report.md \
  --init-checkpoint /app/output/result.json

# 3. Independently verify template fidelity, layout geometry, previews, content conservation & contract
python3 scripts/template_adaptation_verify.py \
  --pptx /app/output/adapted_presentation.pptx \
  --index /app/work/template_source_index.json \
  --diff /app/output/adaptation_diff.json \
  --result /app/output/result.json \
  --case-json /input/case.json \
  --pdf /app/output/adapted_presentation.pdf \
  --preview-dir /app/output/slide_previews \
  --out-audit /app/work/verify_audit.json
```

---

## Key Methodologies

### 1. True OOXML Template Extraction & `.potx` Normalization
- Follows actual OPC relationships (`presentation.xml.rels` -> `slideMaster` -> `theme1.xml` & `slideLayouts`) rather than hardcoded filenames.
- Detects fixed master/layout logos (`p:pic`), top/bottom accent banners, footer/date/slide-number placeholders (`ftr`, `dt`, `sldNum`), and their fill colors to compute a guaranteed-safe content bounding box.
- Automatically converts `.potx` main MIME type (`presentationml.template.main+xml` -> `presentationml.presentation.main+xml`) and strips stale template sample slides + dangling relationships cleanly.

### 2. Safe-Zone 4:3 ↔ 16:9 Reflow & Zero-Loss Overflow Protection
- Locks ONE canonical title box (clipped horizontally against top-corner logos) and ONE canonical footer/slide-number band across every content slide for batch multi-slide consistency.
- Uses CJK + Latin weighted character widths to estimate multi-line wrapping height before writing XML.
- Reflow ladder: single-column (`18 -> 16 -> 15 -> 14 pt`) -> widescreen two-column (`16 -> 15 -> 14 pt` when width `>= 11.2 in`) -> automatic continuation split `Title (1/2)`, `Title (2/2)` at `14pt` (`[SLIDE_SPLIT_OVERFLOW]`). Never crams text below `14pt`.

### 3. Font Substitution Transparency & WCAG Contrast Guard
- Queries `fc-list` to verify every template Latin and East Asian (`ea` / `Hans`) font.
- Maps missing proprietary fonts deterministically via `resources/academic_template_presets.json` and enforces mandatory `[FONT_SUBSTITUTED]` logging in `adaptation_diff.json`, `adaptation_report.md`, and `result.json`.
- Evaluates WCAG 2.1 relative luminance against actual master backgrounds and dark/light footer bars (`>= 4.5:1` body, `>= 3.0:1` large titles).

### 4. Aspect-Ratio-Locked Figures & Theme-Styled Editable Tables
- Reads true natural `(width_px, height_px)` of every image and applies uniform scaling `min(box_w / w_px, box_h / h_px)` with `noChangeAspect="1"`, guaranteeing `< 1%` aspect-ratio error.
- Generates genuine editable `<a:tbl>` OOXML tables styled with template `accent1` headers and zebra rows while preserving every source table cell verbatim.

### 5. Independent 5-Gate Verification (`template_adaptation_verify.py`)
Audits the serialized `.pptx` independently from Script 2 across:
1. **Template Fidelity** (slide dimensions, aspect ratio, `.potx` guard, `slide -> slideLayout -> slideMaster -> theme` chain, theme colors, declared fonts).
2. **Geometry & Batch Consistency** (canvas bounds, footer/logo collisions, pairwise shape overlaps, text-box overflow, font-size minimums, WCAG contrast, image distortion, title-anchor jitter, batch font/footer consistency).
3. **Content Conservation** (no dropped slides, 100% source numbers & table cells conserved verbatim, speaker notes preserved, figure/table citations grounded).
4. **Export Rendering** (valid `%PDF-` matching slide count, valid non-blank `slide_NN.png` previews matching slide count & aspect ratio).
5. **Harbor Contract** (verbatim `case_id`, all `output_contract` keys, complete `slide_evidence_map`, honest uncertainty disclosures).

---

## Limitations & Reuse

- **Complex SmartArt / Embedded Charts / Animations**: Source `.pptx` SmartArt diagrams, native chart XML (`c:chart`), and custom slide transitions are not rewritten into new chart XML by `stdlib-ooxml`; convert complex charts to high-DPI PNG figures or edit them directly in PowerPoint/LibreOffice after adaptation.
- **Fallback Render Fidelity**: When LibreOffice `soffice` is unavailable, the Tier-2 `matplotlib` renderer parses the serialized `.pptx` XML directly to produce accurate layout/geometry/image/table previews and tags `[RENDER_FALLBACK]`, though exact kerning may differ slightly from Microsoft PowerPoint.
- **Reusing Rubric & Presets**: Customize thresholds in `resources/template_adaptation_rubric.json` or add institutional palettes and font chains in `resources/academic_template_presets.json` without modifying Python scripts.
