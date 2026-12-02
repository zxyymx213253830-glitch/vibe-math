# Academic Paper-to-PPTX Skill (`w4_ppt_from_paper`)

A self-contained, reproducible Agent Skill for turning academic papers (`.pdf`, `.tex`, `.md`, `.txt`, `.xml`) and optional conference/institutional `.pptx` templates into **structured, assertion-evidence, editable PowerPoint decks** backed by rendered PDF/PNG previews, non-duplicative speaker notes, and automated slide-to-paper provenance verification.

## Package Layout

```text
submission/
├── SKILL.md                                   # Agent operational manual & Harbor contract
├── README.md                                  # Installation, methodology, dependency matrix, reuse guide
├── GITHUB_URL.txt                             # Public repository link
├── scripts/
│   ├── paper_to_deck_intake.py                # Script 1: Multi-format paper, figure, template & font intake
│   ├── pptx_deck_compiler.py                  # Script 2: Editable .pptx compiler, chart & PDF/PNG renderer
│   └── pptx_visual_grounding_verify.py        # Script 3: Zero-dep OOXML visual + scientific grounding verifier
├── resources/
│   ├── academic_deck_themes.json              # 16:9 / 4:3 grids, Okabe-Ito safe palettes, font fallbacks, presets
│   └── pptx_quality_rubric.json               # Thresholds for typography, overlap, density, notes & grounding
└── examples/
    └── minimal_example.md                     # Illustrative end-to-end walkthrough (not a formal case)
```

## Dependencies & Graceful Degradation Matrix

Python 3.8+ standard library is the strict baseline for intake, pure-stdlib OOXML `.pptx` compilation, and full verification. Optional packages/binaries accelerate extraction, native template editing, charting, and Office rendering cleanly when present:

| Capability | Primary Accelerator | Fallback Chain | Behavior When Unavailable |
|---|---|---|---|
| **PDF Text & Figure Extraction** | `pymupdf` (`fitz`) | `pdfplumber` -> `pypdf` -> `pdftotext` -> `tesseract` OCR | Flags `LOW_TEXT_LAYER` / `PDF_ENCRYPTED` / `FIGURE_EXTRACTION_UNAVAILABLE` honestly without crashing |
| **Editable `.pptx` Generation** | `python-pptx` (full master/layout preservation) | Built-in **pure-Python stdlib OOXML (`zipfile` + XML)** builder | Always emits a valid, editable PowerPoint `.pptx` with native `<a:tbl>` tables, `<p:pic>` visuals, and `<p:notes>` speaker notes |
| **Template & Starting-Deck Inspection** | Python stdlib (`zipfile` + `xml.etree.ElementTree`) | Always available | Extracts canvas dimensions, theme colors/fonts, slide layouts, placeholders, footers, and existing slide content |
| **Grounded Comparison Charts** | `matplotlib` + `numpy` | Structured editable PPTX table or caption card | Never invents data; only plots numbers explicitly passed from verified paper tables |
| **PDF & Per-Slide PNG Previews** | `libreoffice`/`soffice` + `pdftoppm`/`pymupdf` | Built-in `matplotlib` OOXML-XML slide renderer | Always renders real `%PDF-` and `\x89PNG` previews for visual inspection and logs actual `render_backend` |
| **Font Availability Audit** | `fc-list` | Deterministic fallback map in `academic_deck_themes.json` | Maps missing Windows/macOS fonts (e.g. Calibri, SimHei) to open-source Linux equivalents (`Carlito`/`DejaVu Sans`/`Noto Sans CJK SC`) |
| **Dual Visual + Grounding Verification** | Python stdlib only | Zero external dependencies | Audits actual `.pptx` XML geometry, overlaps, font sizes, word density, PNG headers, notes duplication, metrics, citations, and Harbor contract |

### Optional Accelerator Installation

```bash
pip install python-pptx pymupdf matplotlib pillow numpy
# Linux system tools for native Office PDF/PNG export & font checks:
# apt-get install -y libreoffice poppler-utils fontconfig fonts-dejavu fonts-liberation fonts-noto-cjk
```

## Methodology & Visual-Hierarchy Design

1. **Assertion-Evidence Narrative Rewrite**: Slides are structured around a five-part academic arc (`title` -> `problem_or_motivation` -> `method` -> `results_or_evidence` -> `limitations_or_takeaway`), avoiding raw paragraph slicing.
2. **Non-Overlapping Single-Shape Cards**: Rather than stacking separate background rectangles beneath text boxes, each card uses a single OOXML `<p:sp>` shape carrying both fill/border and text frame on a non-overlapping safe grid (`y in [1.44", 6.68"]`, leaving clean header and citation-footer bands).
3. **Colorblind-Safe Palettes & Readable Typography**: Default palettes follow Okabe-Ito contrast guidelines; titles are enforced `>= 22pt`, body/table text `>= 14pt`, and citations `>= 10pt`.
4. **Schematic vs Empirical Separation**: Script 1 classifies extracted figures by caption cues (`schematic_architecture`, `empirical_data`, `qualitative_example`); Script 2 renders explicit visual-type badges; Script 3 rejects any deck that mislabels a schematic diagram as empirical evidence.
5. **Oral Notes Separated from Slide Text**: Every slide stores structured speaker notes (`[Transition]`, `[Oral Script]`, `[Emphasis]`, `[Q&A Backup]`, `[Pacing Budget]`) inside `ppt/notesSlides/notesSlideK.xml` and `speaker_notes.md`. Script 3 enforces lexical separation (`Jaccard <= 0.72`) so notes guide delivery instead of parroting slide bullets.

## Quickstart

```bash
# 1. Extract paper index, template profile, and font audit
python3 scripts/paper_to_deck_intake.py \
  --input-dir /input --work-dir /app/work \
  --out-index /app/work/paper_deck_index.json \
  --out-brief /app/work/case_brief.json

# 2. Scaffold starter deck spec (or author /app/work/deck_spec.json directly)
python3 scripts/pptx_deck_compiler.py \
  --index /app/work/paper_deck_index.json \
  --case-brief /app/work/case_brief.json \
  --scaffold /app/work/deck_spec.json

# 3. Compile editable .pptx + rendered PDF/PNG previews + evidence map + speaker notes
python3 scripts/pptx_deck_compiler.py \
  --spec /app/work/deck_spec.json \
  --index /app/work/paper_deck_index.json \
  --case-brief /app/work/case_brief.json \
  --out-pptx /app/output/presentation.pptx \
  --out-pdf /app/output/presentation.pdf \
  --preview-dir /app/output/slide_previews \
  --out-evidence-map /app/output/slide_evidence_map.json \
  --out-notes /app/output/speaker_notes.md \
  --out-manifest /app/output/render_manifest.json \
  --init-checkpoint /app/output/result.json

# 4. Verify OOXML layout, typography, PNGs, notes separation, and paper grounding
python3 scripts/pptx_visual_grounding_verify.py \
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

## Known Limitations & Reuse Notes

- **Complex vector PDF figure cropping**: When a PDF contains vector-drawn multi-panel figures without embedded rasters, Script 1 crops the region adjacent to the figure caption; complex floating two-column pages should be visually inspected via rendered `slide_NN.png` previews.
- **LibreOffice vs Matplotlib preview parity**: The `matplotlib` OOXML fallback renderer faithfully checks bounding boxes, text placement, tables, and embedded images when LibreOffice is absent, though final font kerning in Microsoft PowerPoint or LibreOffice Impress should be confirmed via `soffice` whenever available.
- **Extensibility**: `resources/academic_deck_themes.json` and `resources/pptx_quality_rubric.json` can be reused directly across labs, conference workshops, or institutional templates by adding new palette entries or tightening rubric thresholds.
