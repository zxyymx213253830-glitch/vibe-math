---
name: bio-mechanism-pathway-studio
description: >-
  Source-grounded biological mechanism and signaling pathway diagramming Skill for Harbor
  scientific drawing workflows. Extracts biological entities, PTMs, compartments, interaction
  polarities, and quantitative source tables from papers/data under /input/, compiles
  editable layered SBGN-aligned SVGs (with strict activation arrowheads vs blunt T-bar
  inhibition, dashed hypothesized edges, transmembrane receptor bilayers, nuclear envelopes,
  and WCAG-safe colorblind palettes) or applies source-preserving surgical SVG edits, renders
  real 300-DPI PNG and vector PDF previews, and independently verifies visual legibility,
  polarity fidelity, biological grounding, and Harbor output_contract compliance.
---

# Biological Mechanism & Pathway Drawing Studio (`bio-mechanism-pathway-studio`)

A biological mechanism or signaling pathway figure is a **verifiable scientific claim**, not decorative clipart. Every molecule, compartment boundary, post-translational modification (PTM), quantitative color/width scale, and regulatory arrow/T-bar must trace directly to actual source files under `/input/` and remain cleanly editable in vector form.

## 1. Harbor Runtime Contract & Budget Discipline

- **Installed skill root**: `/skills/weekly-skill`
  - Scripts: `/skills/weekly-skill/scripts/pathway_source_intake.py`, `/skills/weekly-skill/scripts/bio_pathway_compiler.py`, `/skills/weekly-skill/scripts/pathway_visual_grounding_verify.py`
  - Reusable specs: `/skills/weekly-skill/resources/sbgn_visual_grammar.json`, `/skills/weekly-skill/resources/pathway_quality_rubric.json`
- **Inputs (read actual files — NEVER infer biology from filenames or domain labels)**:
  - `/input/case.json` (`case_id`, `output_contract`, task metadata)
  - `/input/task.md` (workorder, target figure requirements, formatting constraints)
  - Primary biological sources & data tables under `/input/` (`.pdf`, `.md`, `.txt`, `.tex`, `.xml`/JATS, `.docx`, `.csv`, `.tsv`, `.json`, existing `.svg`)
- **Scratch workspace**: `/app/work` (`pathway_source_index.json`, `case_brief.json`, `pathway_spec.json`, `svg_patch.json`)
- **Final deliverables under `/app/output`**:
  - Editable layered vector SVG: `/app/output/bio_pathway.svg` (or exact filename requested by `output_contract` / `task.md`)
  - Real 300-DPI PNG preview: `/app/output/bio_pathway.png`
  - Real vector PDF preview: `/app/output/bio_pathway.pdf`
  - Entity- & edge-to-source provenance ledger: `/app/output/pathway_provenance.json`
  - Structured graph mirror: `/app/output/pathway_graph.json` (plus optional `/app/output/pathway_mermaid.mmd`)
  - Verification audit report: `/app/output/pathway_verify_report.json`
  - Harbor structured result: `/app/output/result.json` (preserving verbatim `case_id`, ALL `output_contract` required fields, honest `status`, `sources`, `uncertainty`, and `change_records`)
- **Execution budget**: 64 model requests / 900 seconds / 16,384 tokens per response.
  - **Mandatory Stage-2 Early Checkpointing**: Immediately after compiling the first grounded SVG + PNG/PDF previews, invoke `--init-checkpoint /app/output/result.json --case-json /input/case.json` so valid deliverables are persisted on disk early. Then run Script 3 verification, inspect rendered previews, refine layout/grounding, and finalize `result.json` with `--finalize-result`.
- **Non-fabrication rule**: NEVER fabricate unmentioned genes, proteins, receptors, complexes, PTMs, regulatory polarities, or quantitative values (`log2FC`, `p-value`, `FDR`). Any missing, speculative, or conflicting mechanism MUST carry explicit honesty tags:
  - `[NOT_REPORTED]` — attribute/value/ID absent from `/input/`
  - `[HYPOTHESIZED_DASHED]` — speculative/putative/indirect interaction drawn strictly with dashed stroke (`stroke-dasharray`)
  - `[DIRECTION_UNSPECIFIED]` — interaction direction/polarity absent in source (rendered with dotted uncertain marker)
  - `[POLARITY_CONFLICT_IN_SOURCE]` — conflicting activation vs inhibition statements across source locators
  - `[AMBIGUOUS_GENE_PROTEIN]` — same symbol acts as both DNA gene target (italic) and protein (upright)
  - `[UNREADABLE_SOURCE]` — scanned/garbled PDF or missing backend preventing extraction

## 2. Canonical SBGN Visual Semantics (Non-Negotiable)

| Mechanism / Feature | Mandatory Visual Representation | Forbidden Error |
|---|---|---|
| **Activation / Stimulation / Catalysis** | Solid line + sharp filled arrowhead (`url(#arrow-activate)`) | Never use T-bar for activation |
| **Inhibition / Repression / Degradation** | Solid line + crisp **blunt perpendicular T-bar** (`url(#tbar-inhibit)`) | **NEVER** draw inhibition with a pointed arrowhead |
| **Inhibitory Phosphorylation** (e.g., GSK3beta -> beta-catenin) | Blunt T-bar (`polarity: "negative"`) + `+P` badge/label | Never default phosphorylation to activating arrow when source says inhibits |
| **Hypothesized / Speculative / Indirect** | **Dashed stroke** (`stroke-dasharray="6,4"`) + open arrow (`#arrow-hypo-activate`) or dashed T-bar (`#tbar-hypo-inhibit`) | **NEVER** promote speculative hypotheses ("may", "could", "putative") to solid direct arrows |
| **Binding / Complex Formation** | Solid line + dual dot endpoints (`url(#dot-bind)`) | Avoid misleading directional activation arrow for symmetric binding |
| **Translocation / Transport** | Long-dashed arrow (`stroke-dasharray="8,4"`, `url(#arrow-translocate)`) crossing compartment borders | Never omit compartment boundary crossing |
| **Transmembrane Receptor** | Distinct receptor glyph **straddling** the plasma membrane phospholipid bilayer | Never float transmembrane receptors inside cytoplasm |
| **Gene vs Protein Nomenclature** | Genes in **italic** inside DNA promoter-exon glyph (`kind: "gene"`); proteins **upright** (`kind: "protein"` / `"kinase"`) | Never conflate a transcription target gene with its encoded protein |
| **Quantitative Data Encoding** | Colorblind-safe ramp (RdBu diverging or blue sequential) + automatic WCAG AA text polarity + legend colorbar backed by `/input/` data | Never invent `log2FC`/expression bars or omit legend scale |

## 3. Four-Stage Deterministic Workflow

### Stage 1: Multi-Format Source Intake & Existing-SVG Inspection

Run Script 1 first on `/input` to index every actual PDF, Markdown, text, TeX, JATS XML, DOCX, CSV/TSV table, JSON, and existing SVG, while probing host renderers and fonts:

```bash
python3 /skills/weekly-skill/scripts/pathway_source_intake.py \
  --input-dir /input \
  --out-index /app/work/pathway_source_index.json \
  --out-brief /app/work/case_brief.json
```

Read `/app/work/case_brief.json` and `/input/task.md` completely:
1. Check `detected_mode`: `"generate_pathway_from_sources"` (new mechanism figure from papers/data) OR `"edit_existing_svg"` (source-preserving surgical edit of an existing SVG in `/input/`).
2. Inspect `output_contract` in `/input/case.json` to confirm exact required filenames and JSON keys.
3. Review `top_entities`, `interaction_cues_preview`, `quantitative_table_files`, `polarity_conflicts`, `existing_svgs`, and `warnings` (such as garbled PDF pages).
4. Inspect primary passages in `/app/work/pathway_source_index.json` (or read source files directly) so scientific interpretation is verified against full paper context — never blindly trust regex heuristics alone.

### Stage 2: Declarative Pathway Authoring OR Surgical SVG Patch + Early Checkpoint

#### Path A — Generating a New Editable Mechanism/Pathway Figure

Optionally scaffold a starter spec from Script 1's index, then review and curate `/app/work/pathway_spec.json` to ensure every entity, species nomenclature (human ALL-CAPS vs mouse Title-case, italic genes vs upright proteins), compartment, PTM, interaction polarity, evidence strength (`direct` vs `hypothesized` vs `indirect`), feedback flag, quantitative data value, and `source_refs` locator is 100% faithful to `/input/`:

```bash
python3 /skills/weekly-skill/scripts/bio_pathway_compiler.py \
  --scaffold /app/work/pathway_source_index.json \
  --out-spec /app/work/pathway_spec.json
```

After curating `/app/work/pathway_spec.json`, compile the editable layered SVG, provenance ledger, structured graph, real 300-DPI PNG & vector PDF previews, and write the early Harbor checkpoint:

```bash
python3 /skills/weekly-skill/scripts/bio_pathway_compiler.py \
  --spec /app/work/pathway_spec.json \
  --out-svg /app/output/bio_pathway.svg \
  --out-png /app/output/bio_pathway.png \
  --out-pdf /app/output/bio_pathway.pdf \
  --out-provenance /app/output/pathway_provenance.json \
  --out-graph /app/output/pathway_graph.json \
  --out-mermaid /app/output/pathway_mermaid.mmd \
  --case-json /input/case.json \
  --init-checkpoint /app/output/result.json \
  --status in_progress_checkpoint
```

#### Path B — Source-Preserving Surgical Editing of an Existing SVG

When `/input/` supplies an existing `.svg` that must be edited without destroying its layers, coordinates, or styling, write a targeted `/app/work/svg_patch.json` (supported ops: `ensure_sbgn_markers`, `rename_text`, `set_attr`, `translate_element`, `add_ptm_badge`, `remove_element`, each with `reason` and `source_ref`) and run:

```bash
python3 /skills/weekly-skill/scripts/bio_pathway_compiler.py \
  --edit-svg /input/<existing_figure>.svg \
  --patch /app/work/svg_patch.json \
  --out-svg /app/output/bio_pathway.svg \
  --out-png /app/output/bio_pathway.png \
  --out-pdf /app/output/bio_pathway.pdf \
  --out-provenance /app/output/pathway_provenance.json \
  --case-json /input/case.json \
  --init-checkpoint /app/output/result.json \
  --status in_progress_checkpoint
```

### Stage 3: Independent Visual Geometry, SBGN Semantics & Biological Grounding Audit

Run Script 3 to independently verify zero text overlap, zero canvas clipping, readable font size (>= 11px), WCAG 2.1 AA text contrast (>= 4.5:1), T-bar markers on every inhibition edge, dashed strokes on every hypothesized edge, transmembrane receptor placement, legend self-consistency, real PNG/PDF previews, zero fabricated entities, zero flipped polarities, exact quantitative data matching, and full Harbor `output_contract` compliance:

```bash
python3 /skills/weekly-skill/scripts/pathway_visual_grounding_verify.py \
  --svg /app/output/bio_pathway.svg \
  --png /app/output/bio_pathway.png \
  --pdf /app/output/bio_pathway.pdf \
  --provenance /app/output/pathway_provenance.json \
  --source-index /app/work/pathway_source_index.json \
  --case-json /input/case.json \
  --result-json /app/output/result.json \
  --out-report /app/output/pathway_verify_report.json
```

### Stage 4: Visual Inspection, Iterative Repair & Finalization

1. If Script 3 reports ANY error (`TEXT_OVERLAP`, `CANVAS_CLIPPING`, `TINY_FONT_SIZE`, `LOW_WCAG_CONTRAST`, `INHIBITION_WRONG_MARKER`, `HYPOTHESIZED_NOT_DASHED`, `RECEPTOR_COMPARTMENT_MISMATCH`, `LEGEND_INCOMPLETE`, `FABRICATED_ENTITY`, `POLARITY_FLIPPED_VS_SOURCE`, `SPECULATIVE_PROMOTED_TO_DIRECT`, `DATA_VALUE_MISMATCH`, `MISSING_CONTRACT_FIELD`), fix the root cause in `pathway_spec.json` or `svg_patch.json`, re-compile via Script 2, and re-run Script 3 until `error_count == 0`.
2. Inspect the rendered `/app/output/bio_pathway.png` preview (if multimodal inspection is available) or verify `svg_metrics` and `preview_checks` in `/app/output/pathway_verify_report.json`.
3. Re-run Script 3 with `--finalize-result` to lock `verification_summary` and set honest final `status` (`"completed"` if 0 errors, or `"partial_needs_revision"` with explicit limits if blocked by unreadable sources):

```bash
python3 /skills/weekly-skill/scripts/pathway_visual_grounding_verify.py \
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

## 4. Exception & Boundary Handling Matrix

| Condition / Edge Case | Detection Signal | Required Handling |
|---|---|---|
| **Missing direction or polarity in source text** | Sentence mentions association without activation/inhibition verb | Render with `type: "binding"` (if physical interaction) or `type: "uncertain"` (dotted diamond marker) and record `[DIRECTION_UNSPECIFIED]` in `uncertainty`. |
| **Gene vs protein homonym ambiguity** (e.g. *MYC* gene & MYC protein) | `ambiguous_gene_protein: true` in `case_brief.json` | Create two distinct entity IDs: upright protein/TF node (`myc_protein`, `kind: "transcription_factor"`) and italic DNA locus (`myc_gene`, `kind: "gene"`) in `nucleus`; note `[AMBIGUOUS_GENE_PROTEIN]` disambiguation in `change_records`. |
| **Conflicting polarity across source passages** | `polarity_conflicts` non-empty in `case_brief.json` | Inspect both locators; if context-dependent (e.g. cell-type specific), annotate label clearly or render `uncertain` edge and log `[POLARITY_CONFLICT_IN_SOURCE]` with both locators in `uncertainty`. |
| **Source data contradicts figure caption/text** | `DATA_VALUE_MISMATCH` from Script 3 or numeric discrepancy | Trust actual primary source table/paper values; never silently overwrite mismatched numbers — report exact discrepancy in `uncertainty`. |
| **Missing SVG renderer (`cairosvg`/`rsvg-convert`/`inkscape`)** | `recommended_renderer: "matplotlib_svg_dom"` | Script 2 automatically engages its built-in high-fidelity `matplotlib` SVG-DOM vector renderer to produce real 300-DPI PNG + vector PDF. |
| **CJK labels with missing Latin-only font** | `has_cjk_content: true` in `case_brief.json` | Script 2 automatically switches SVG `font-family` to CJK fallback stack and selects an installed CJK font in `matplotlib` so glyphs never render as tofu boxes. |
| **Scanned / CID-garbled PDF** | `is_garbled: true` or `backend: "unavailable"` in intake warnings | Script 1 attempts `pdftoppm + tesseract` OCR fallback; if still unreadable, emit `[UNREADABLE_SOURCE]` in `uncertainty`, produce honest partial deliverable for readable inputs, and never hallucinate missing pages. |
| **Overcrowded pathway (> 25 entities)** | Dense tiers or wide canvas | Group non-essential isoforms into a single `protein_complex` or split into clearly separated signaling branches/tiers; let Script 2 auto-expand canvas width and verify zero overlaps via Script 3. |
| **Case asks for quantitative chart alongside mechanism figure** | Primary `.csv`/`.tsv` data in `/input/` | Encode actual CSV values into pathway nodes/edges via `data_encoding` with colorbar legend (and/or generate separate vector chart if `task.md` requests multi-panel output), verifying every number against `/input/` tables. |
