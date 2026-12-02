# Academic PPT Generation & Surgical Editing Skill (`academic-ppt-generate-and-edit`)

A self-contained, zero-dependency-baseline Agent Skill for Bohrium `ppt-6ad93034` (**学术 PPT 生成与编辑**). It delivers both **from-scratch/template academic slide generation (Mode A)** and **bit-exact surgical editing of existing `.pptx` decks (Mode B)**, backed by real rendered PDF/PNG slide previews, page-level source evidence mapping, slide-by-slide revision diffs, and independent OOXML + grounding verification.

## Directory Structure

```text
submission/
├── SKILL.md                                # Agent contract, dual-mode workflow, exception handling
├── README.md                               # This guide: architecture, dependencies, quickstart, limits
├── GITHUB_URL.txt                          # Public repository link
├── scripts/
│   ├── deck_intake_inspector.py            # Script 1: OOXML + PDF + CSV + figure intake & defect scan
│   ├── pptx_build_and_edit.py              # Script 2: Mode A generator, Mode B surgical editor, PDF/PNG renderer
│   └── pptx_edit_grounding_verify.py       # Script 3: Independent OOXML, visual, diff, grounding & contract verifier
├── resources/
│   ├── pptx_edit_rubric.json               # Reusable quantitative layout, preservation & grounding rubric
│   └── deck_edit_patch_schema.json         # Declarative JSON schemas + example for deck_spec & edit_patch
└── examples/
    └── minimal_example.md                  # Clearly labeled illustrative Mode A & Mode B walkthrough
```

## Runtime Dependencies & Graceful Accelerator Matrix

All three scripts run on **Python 3.8+ standard library alone** (zero required third-party packages) and automatically accelerate when optional tools are installed:

| Capability | Zero-Dependency Baseline (Always Works) | Optional Accelerator (Auto-Detected) |
|---|---|---|
| Existing `.pptx`/`.potx` inspection (shapes, tables, fonts, notes, defects) | Pure-stdlib `zipfile` + `xml.etree.ElementTree` | — (stdlib OOXML is authoritative) |
| Mode A `.pptx` generation (16:9, tables, figures, notes, template inheritance) | Pure-stdlib OOXML ZIP+XML (`--stdlib-ooxml`) | `python-pptx` (`pip install python-pptx`) for native editable charts |
| Mode B surgical `.pptx` editing & bit-exact slide/master preservation | Pure-stdlib surgical OOXML XML patcher | — (preserves untouched slides bit-for-bit!) |
| Data-bound chart rendering | Native editable OOXML `<a:tbl>` data table fallback | `matplotlib` (`pip install matplotlib`) for 200 DPI charts |
| Rendered PDF & per-slide PNG previews | Pure-stdlib PNG wireframe fallback (`zlib`+`struct`) | 1st: `soffice`/`libreoffice` + `pdftoppm`/`pymupdf`; 2nd: `matplotlib` direct OOXML-XML renderer |
| PDF paper text extraction | Honest `[UNREADABLE]` flagging if all absent | Cascade: `pymupdf` -> `pdfplumber` -> `pypdf` -> `pdftotext` |
| Font discovery | Theme & safe fallback (`DejaVu Sans` / CJK system fonts) | `fc-list` |

## Quickstart

### 1. Inspect `/input` Materials & Existing Decks (Always First)
```bash
python3 scripts/deck_intake_inspector.py --input-dir /input --work-dir /app/work
```
Outputs `/app/work/deck_inventory.json` (full OOXML shape/table/defect + source numeric index) and `/app/work/case_brief.json` (recommended mode, constraints, outline).

### 2. Mode A — Generate from Paper / CSV / Figures / Optional Template
```bash
# Optional starter scaffold
python3 scripts/pptx_build_and_edit.py \
  --mode generate --scaffold \
  --inventory /app/work/deck_inventory.json \
  --spec /app/work/deck_spec.json

# Compile editable .pptx, render PDF + PNG previews, and save result.json checkpoint
python3 scripts/pptx_build_and_edit.py \
  --mode generate \
  --spec /app/work/deck_spec.json \
  --inventory /app/work/deck_inventory.json \
  --output-dir /app/output \
  --work-dir /app/work \
  --init-checkpoint /app/output/result.json
```
Pass `--template /input/template.pptx` to inherit an organizer template's canvas, masters, layouts, and theme, or `--stdlib-ooxml` to force the pure-stdlib OOXML compiler.

### 3. Mode B — Surgically Edit an Existing `.pptx` Deck
```bash
python3 scripts/pptx_build_and_edit.py \
  --mode edit \
  --base-pptx /input/existing_deck.pptx \
  --patch /app/work/edit_patch.json \
  --inventory /app/work/deck_inventory.json \
  --output-dir /app/output \
  --work-dir /app/work \
  --init-checkpoint /app/output/result.json
```
Produces `/app/output/presentation.pptx`, `/app/output/deck_diff.json`, `/app/output/deck_diff.md`, `/app/output/slide_evidence_map.json`, `/app/output/presentation.pdf`, `/app/output/slide_previews/slide_NN.png`, and `/app/output/result.json`.

### 4. Verify Layout, Preservation, Previews, Grounding & Contract
```bash
python3 scripts/pptx_edit_grounding_verify.py \
  --pptx /app/output/presentation.pptx \
  --inventory /app/work/deck_inventory.json \
  --result-json /app/output/result.json \
  --case-json /input/case.json \
  --mode edit \
  --base-pptx /input/existing_deck.pptx \
  --patch /app/work/edit_patch.json \
  --diff-json /app/output/deck_diff.json \
  --report-out /app/work/verify_report.json
```

## Methodology & Key Innovations

1. **Bit-Exact Surgical OOXML Editing**: Unlike round-tripping an entire presentation through high-level libraries that risk rewriting untouched slides, dropping animations, or mutating slide masters, Script 2 parses and re-serializes **only** the targeted slide/notes XML parts. Every untouched slide, master, layout, theme, logo, and media file is copied byte-for-byte (`xml_sha256` verified by Script 3).
2. **Closed-Loop OOXML Geometry & Grounding Verification**: Script 3 independently audits the final `.pptx` ZIP/XML for pairwise shape overlaps (`<= 5%`), canvas boundary clipping, minimum readable typography (`>= 14pt` body, `>= 12pt` table), anti-wall-of-text density, image aspect-ratio fidelity, real PNG/PDF preview integrity, patch-operation reflection, and numeric provenance back to `/input/`.
3. **True OOXML-Direct Preview Fallback**: When LibreOffice (`soffice`) is unavailable, the secondary renderer parses the actual output `.pptx` XML shapes, colors, native tables, and embedded `ppt/media/*` binaries directly via `matplotlib` (never bypassing the `.pptx` to render from JSON), ensuring visual inspection catches genuine `.pptx` defects.

## Known Limitations & Boundaries

- **Complex SmartArt / Equation OMML Rendering**: In `matplotlib_ooxml_fallback` preview mode, advanced Office SmartArt or native OMML math equations (`m:oMath`) may not render identically to PowerPoint; use `soffice` (`office-renderer`) when available for pixel-exact Office rasterization.
- **Scanned PDFs without OCR**: If a source PDF is purely scanned bitmaps and OCR text is absent, Script 1 flags affected pages as `[UNREADABLE]` rather than guessing numbers.
- **Numeric Grounding Scope**: Script 3 ignores trivial small integers (`0..31`) and years (`1900..2100`) to avoid false positives on slide indices or citations; all decimals, percentages, and larger metrics must match `/input/` sources or carry an explicit `[UNVERIFIED]` / `[NOT_REPORTED]` tag.

## Reusing Assets Across Research Workflows

- `resources/pptx_edit_rubric.json` can be reused as a standalone quantitative slide quality & preservation gate for any academic lab or CI pipeline.
- `resources/deck_edit_patch_schema.json` defines a clean declarative contract for reproducible slide-deck version control and automated multi-round revisions.
