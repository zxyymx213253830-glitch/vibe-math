# Bio Mechanism & Pathway Drawing Studio (`bio-mechanism-pathway-studio`)

A self-contained, reproducible Harbor Agent Skill package for **source-grounded biological mechanism and signaling pathway diagramming** — generating editable layered SBGN-aligned vector SVGs, performing source-preserving surgical SVG edits, rendering real 300-DPI PNG and vector PDF previews, and independently auditing visual legibility, polarity fidelity, and source provenance.

## 1. Package Structure

```text
submission/
├── SKILL.md                                     # Harbor Agent Skill specification & 4-stage workflow
├── README.md                                    # Installation, dependency matrix, visual grammar & reuse guide
├── GITHUB_URL.txt                               # Public repository link
├── scripts/
│   ├── pathway_source_intake.py                 # Script 1: Multi-format intake (PDF/OCR/MD/TXT/TeX/XML/DOCX/CSV/TSV/JSON/SVG) + bio extractor + env probe
│   ├── bio_pathway_compiler.py                  # Script 2: Deterministic SBGN SVG compiler + surgical --edit-svg --patch + 300-DPI PNG/PDF renderer + checkpointing
│   └── pathway_visual_grounding_verify.py       # Script 3: Independent pure-stdlib visual geometry, SBGN semantics, biological grounding & Harbor contract verifier
├── resources/
│   ├── sbgn_visual_grammar.json                 # Reusable SBGN-aligned glyphs, compartment themes, T-bar/arrow markers, colorblind-safe ramps & WCAG pairs
│   └── pathway_quality_rubric.json              # Reusable 16-gate biological pathway quality & grounding verification rubric
└── examples/
    └── minimal_example.md                       # Clearly labeled [ILLUSTRATIVE EXAMPLE] walkthrough
```

## 2. Requirements & Dependency Matrix

| Component | Baseline Requirement | Optional Accelerators (Auto-Detected) | Behavior When Optional Tool Missing |
|---|---|---|---|
| **Script 1 (`pathway_source_intake.py`)** | Python 3.8+ stdlib only (handles `.md`, `.txt`, `.tex`, `.xml`/JATS, `.docx`, `.csv`, `.tsv`, `.json`, `.svg`) | `pymupdf`, `pdfplumber`, `pypdf`, `pdftotext`, `pdftoppm`, `tesseract`, `fc-list` | Graceful cascade (`pymupdf -> pdfplumber -> pypdf -> pdftotext -> OCR`); emits `[UNREADABLE_SOURCE]` honestly if all PDF backends fail. |
| **Script 2 (`bio_pathway_compiler.py`)** | Python 3.8+ stdlib for SVG compilation, surgical SVG editing, provenance & checkpoint JSON | `rsvg-convert`, `inkscape`, `cairosvg`, `matplotlib` (built-in SVG-DOM vector renderer) | Automatically selects highest-fidelity available PNG/PDF renderer (`rsvg-convert -> inkscape -> cairosvg -> matplotlib_svg_dom`) so real 300-DPI PNG & vector PDF are produced even in minimal Python environments. |
| **Script 3 (`pathway_visual_grounding_verify.py`)** | **100% pure Python 3.8+ stdlib** (zero external dependencies) | None required | Runs all 16 visual, SBGN semantic, PNG/PDF magic-byte, biological grounding, data-value, and `output_contract` gates anywhere. |

### Installation (Local / Harbor)

No compilation or external package installation is required for the core pipeline. To enable full PDF parsing and built-in vector PNG/PDF rendering in a fresh Python environment:

```bash
pip install matplotlib pymupdf
# Optional native SVG renderers (Linux/macOS):
# sudo apt-get install librsvg2-bin poppler-utils tesseract-ocr fontconfig
```

## 3. SBGN Visual Grammar & Accessibility Standard

All visual tokens are externalized in `resources/sbgn_visual_grammar.json` for direct reuse across projects:

- **Cellular Compartments (Top-to-Bottom Signaling Hierarchy)**:
  - `extracellular` (top ligand zone)
  - `plasma_membrane` (phospholipid bilayer with polar head dots; `receptor` / `ion_channel` entities strictly straddle the bilayer)
  - `cytoplasm` (topologically tiered signaling cascade + nested organelle sub-compartments: `mitochondrion`, `endoplasmic_reticulum`, `golgi`, `lysosome`, `endosome`)
  - `nucleus` (dashed double nuclear envelope containing transcription factors, italic DNA promoter-exon `gene` loci, and `mrna`)
  - `phenotype` (downstream cellular outcomes: proliferation, apoptosis, autophagy, metabolic shift, etc.)
- **Strict Interaction Polarity & Uncertainty Markers**:
  - **Activation / Catalysis / Transcription**: solid stroke + filled pointed arrowhead (`#arrow-activate`, `#arrow-catalysis`, `#arrow-transcribe`)
  - **Inhibition / Repression / Degradation**: solid stroke + crisp **blunt perpendicular T-bar** (`#tbar-inhibit`) — never confused with activation arrows
  - **Hypothesized / Speculative / Indirect**: **dashed stroke** (`stroke-dasharray="6,4"`) + open arrowhead (`#arrow-hypo-activate`) or dashed T-bar (`#tbar-hypo-inhibit`)
  - **Binding / Complex Formation**: solid line with dual circular dots (`#dot-bind`)
  - **Translocation**: long-dashed arrow (`stroke-dasharray="8,4"`, `#arrow-translocate`)
  - **Unspecified Direction**: dotted stroke + open diamond (`#diamond-uncertain`)
- **Colorblind Safety & Legibility**:
  - Okabe-Ito & ColorBrewer RdBu/Blue colorblind-safe fills and quantitative data ramps.
  - All text labels `>= 11px`, WCAG 2.1 AA contrast `>= 4.5:1` (automatically adapting text color `#14202B` vs `#FFFFFF` on continuous data-colored nodes), and collision-checked non-overlapping edge labels.
- **Layered Editable SVG Structure**:
  - Semantic `<g>` layers (`layer_background`, `layer_title`, `layer_compartments`, `layer_interactions`, `layer_entities`, `layer_legend`, `layer_annotations`) with explicit `id` and `data-*` provenance attributes (`data-entity-id`, `data-kind`, `data-compartment`, `data-symbol`, `data-edge-id`, `data-type`, `data-polarity`, `data-evidence`, `data-refs`) so human editors can open `/app/output/bio_pathway.svg` in Inkscape, Adobe Illustrator, or any text editor, modify a label or color, and re-export cleanly.

## 4. Quickstart (3-Command End-to-End Pipeline)

```bash
# 1. Intake actual /input/ papers, tables, or existing SVGs
python3 scripts/pathway_source_intake.py \
  --input-dir /input \
  --out-index /app/work/pathway_source_index.json \
  --out-brief /app/work/case_brief.json

# 2. Scaffold starter spec (or author /app/work/pathway_spec.json) & compile SVG + 300-DPI PNG + vector PDF
python3 scripts/bio_pathway_compiler.py \
  --scaffold /app/work/pathway_source_index.json \
  --out-spec /app/work/pathway_spec.json

python3 scripts/bio_pathway_compiler.py \
  --spec /app/work/pathway_spec.json \
  --out-svg /app/output/bio_pathway.svg \
  --out-png /app/output/bio_pathway.png \
  --out-pdf /app/output/bio_pathway.pdf \
  --out-provenance /app/output/pathway_provenance.json \
  --case-json /input/case.json \
  --init-checkpoint /app/output/result.json

# 3. Independently verify visual geometry, SBGN polarity, biological grounding & Harbor contract
python3 scripts/pathway_visual_grounding_verify.py \
  --svg /app/output/bio_pathway.svg \
  --png /app/output/bio_pathway.png \
  --pdf /app/output/bio_pathway.pdf \
  --provenance /app/output/pathway_provenance.json \
  --source-index /app/work/pathway_source_index.json \
  --case-json /input/case.json \
  --result-json /app/output/result.json \
  --out-report /app/output/pathway_verify_report.json \
  --finalize-result
```

### Source-Preserving Surgical SVG Editing

To surgically repair or update an existing SVG while preserving all untouched layers, styles, and coordinates:

```bash
python3 scripts/bio_pathway_compiler.py \
  --edit-svg /input/draft_pathway.svg \
  --patch /app/work/svg_patch.json \
  --out-svg /app/output/bio_pathway.svg \
  --out-png /app/output/bio_pathway.png \
  --out-pdf /app/output/bio_pathway.pdf \
  --out-provenance /app/output/pathway_provenance.json
```

## 5. Scope, Limitations & Maintenance

- **In Scope**: Biological entity representation and nomenclature disambiguation (gene vs protein, complexes, PTMs), compartment-constrained signaling topology, strict activation vs T-bar inhibition vs dashed hypothesized interaction semantics, quantitative data encoding with self-consistent legends, editable layered SVG creation & surgical editing, and 300-DPI PNG/vector PDF export verification.
- **Out of Scope**: De novo statistical hypothesis testing, raw differential expression computation, experimental protocol design, and manuscript layout typesetting.
- **Known Limitations**:
  - Script 1's regex-based interaction extractor is an indexing aid, not an infallible NLP oracle; the Agent MUST inspect full sentences in `pathway_source_index.json` or raw source files before finalizing `pathway_spec.json`.
  - Complex freehand biological artwork (e.g., 3D protein ribbon structures or photographic microscopy insets) is outside schematic SBGN pathway compilation; if an existing SVG contains custom vector paths, use `--edit-svg --patch` to preserve them verbatim.
  - Built-in `matplotlib_svg_dom` supports standard SVG primitives (`rect`, `circle`, `ellipse`, `line`, `polygon`, `path` with `M/L/H/V/C/Q/Z`, `text`, `translate`, dashes, and SBGN markers); for external SVGs using advanced CSS filters or gradients, native `rsvg-convert` / `inkscape` / `cairosvg` is preferred automatically when present.
- **Reusing Ecosystem Assets**:
  - `resources/sbgn_visual_grammar.json` can be imported directly by any custom plotting script or modified to add new organelle compartments, species conventions, or journal-specific colorblind-safe themes.
  - `resources/pathway_quality_rubric.json` and `scripts/pathway_visual_grounding_verify.py` can be run standalone as a CI quality gate on any SBGN pathway SVG produced by humans or other agents.
