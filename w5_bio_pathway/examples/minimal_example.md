# Minimal End-to-End Walkthrough `[ILLUSTRATIVE EXAMPLE — NOT A FORMAL TEST CASE]`

> **Notice**: Everything in this document is a synthetic **illustrative example** demonstrating the Skill's CLI interface, declarative pathway specification, surgical SVG patch format, and expected audit outputs. It does **not** represent or pre-bake any official Harbor evaluation case.

## 1. Illustrative Input Materials (`/input/`)

Suppose `/input/` contains:
1. `/input/case.json`:
   ```json
   {
     "case_id": "illustrative_egfr_pi3k_001",
     "output_contract": {
       "required_fields": ["case_id", "status", "editable_source", "exports", "sources", "uncertainty", "change_records"]
     }
   }
   ```
2. `/input/mechanism_note.md`:
   - `L1`: Extracellular ligand EGF binds the transmembrane receptor tyrosine kinase EGFR at the plasma membrane.
   - `L2`: Activated EGFR recruits and activates PI3K in the cytoplasm, which phosphorylates and activates AKT (+P at Ser473).
   - `L3`: Tumor suppressor PTEN inhibits PI3K/AKT signaling.
   - `L4`: Activated AKT inhibits the TSC1/2 complex, releasing mTORC1 activation and promoting Cell Proliferation.
   - `L5`: Nuclear transcription factor FOXO3a is inhibited by AKT; in the nucleus, FOXO3a activates transcription of target gene *CDKN1A* (p21).
   - `L6`: S6K1 downstream of mTORC1 may putatively exert negative feedback inhibition on EGFR signaling (hypothesized).
3. `/input/expression_table.csv`:
   ```csv
   symbol,log2fc,padj
   EGFR,1.85,0.001
   AKT,1.12,0.008
   PTEN,-1.40,0.003
   CDKN1A,-0.95,0.014
   ```

## 2. Step 1 — Run Source Intake

```bash
python3 /skills/weekly-skill/scripts/pathway_source_intake.py \
  --input-dir /input \
  --out-index /app/work/pathway_source_index.json \
  --out-brief /app/work/case_brief.json
```

Illustrative stdout:
```json
{
  "status": "ok",
  "case_id": "illustrative_egfr_pi3k_001",
  "detected_mode": "generate_pathway_from_sources",
  "source_files": 3,
  "entities_extracted": 11,
  "interaction_cues": 8,
  "existing_svgs": 0,
  "quantitative_tables": 1,
  "recommended_renderer": "matplotlib_svg_dom",
  "warnings": 0
}
```

## 3. Step 2 — Curate `/app/work/pathway_spec.json` & Compile

Illustrative `/app/work/pathway_spec.json` excerpt:
```json
{
  "case_id": "illustrative_egfr_pi3k_001",
  "title": "Illustrative EGFR-PI3K-AKT-mTORC1 Signaling Pathway",
  "subtitle": "Illustrative example with log2FC encoding and hypothesized negative feedback",
  "layout": {"direction": "TB", "show_legend": true},
  "data_encoding": {
    "node_color_field": "log2fc",
    "node_color_label": "log2FC",
    "node_color_scale": "diverging_log2fc",
    "node_color_domain": [-2.0, 2.0],
    "node_color_source_ref": "expression_table.csv"
  },
  "entities": [
    {"id": "egf", "label": "EGF", "kind": "ligand", "compartment": "extracellular", "source_refs": ["mechanism_note.md:L1"]},
    {"id": "egfr", "label": "EGFR", "kind": "receptor", "compartment": "plasma_membrane", "ptms": ["P"], "data": {"log2fc": 1.85}, "source_refs": ["mechanism_note.md:L1", "expression_table.csv:row:2"]},
    {"id": "pi3k", "label": "PI3K", "kind": "kinase", "compartment": "cytoplasm", "source_refs": ["mechanism_note.md:L2"]},
    {"id": "pten", "label": "PTEN", "kind": "enzyme", "compartment": "cytoplasm", "data": {"log2fc": -1.4}, "source_refs": ["mechanism_note.md:L3", "expression_table.csv:row:4"]},
    {"id": "akt", "label": "AKT", "kind": "kinase", "compartment": "cytoplasm", "ptms": ["P"], "data": {"log2fc": 1.12}, "source_refs": ["mechanism_note.md:L2", "expression_table.csv:row:3"]},
    {"id": "mtorc1", "label": "mTORC1", "kind": "protein_complex", "compartment": "cytoplasm", "source_refs": ["mechanism_note.md:L4"]},
    {"id": "foxo3a", "label": "FOXO3a", "kind": "transcription_factor", "compartment": "nucleus", "source_refs": ["mechanism_note.md:L5"]},
    {"id": "cdkn1a", "label": "CDKN1A", "kind": "gene", "compartment": "nucleus", "data": {"log2fc": -0.95}, "source_refs": ["mechanism_note.md:L5", "expression_table.csv:row:5"]},
    {"id": "prolif", "label": "Cell Proliferation", "kind": "phenotype", "compartment": "phenotype", "source_refs": ["mechanism_note.md:L4"]}
  ],
  "interactions": [
    {"id": "e1", "source": "egf", "target": "egfr", "type": "binding", "polarity": "neutral", "evidence": "direct", "label": "binds", "source_refs": ["mechanism_note.md:L1"]},
    {"id": "e2", "source": "egfr", "target": "pi3k", "type": "activation", "polarity": "positive", "evidence": "direct", "source_refs": ["mechanism_note.md:L2"]},
    {"id": "e3", "source": "pten", "target": "pi3k", "type": "inhibition", "polarity": "negative", "evidence": "direct", "source_refs": ["mechanism_note.md:L3"]},
    {"id": "e4", "source": "pi3k", "target": "akt", "type": "phosphorylation", "polarity": "positive", "evidence": "direct", "label": "+P Ser473", "source_refs": ["mechanism_note.md:L2"]},
    {"id": "e5", "source": "akt", "target": "mtorc1", "type": "activation", "polarity": "positive", "evidence": "direct", "source_refs": ["mechanism_note.md:L4"]},
    {"id": "e6", "source": "akt", "target": "foxo3a", "type": "inhibition", "polarity": "negative", "evidence": "direct", "source_refs": ["mechanism_note.md:L5"]},
    {"id": "e7", "source": "foxo3a", "target": "cdkn1a", "type": "transcription", "polarity": "positive", "evidence": "direct", "source_refs": ["mechanism_note.md:L5"]},
    {"id": "e8", "source": "mtorc1", "target": "prolif", "type": "activation", "polarity": "positive", "evidence": "direct", "source_refs": ["mechanism_note.md:L4"]},
    {"id": "e9", "source": "mtorc1", "target": "egfr", "type": "hypothesized_inhibition", "polarity": "negative", "evidence": "hypothesized", "label": "feedback?", "feedback": true, "source_refs": ["mechanism_note.md:L6"]}
  ],
  "uncertainty": ["[HYPOTHESIZED_DASHED] mTORC1/S6K1 negative feedback onto EGFR is putative in mechanism_note.md:L6."]
}
```

Compile SVG + 300-DPI PNG + vector PDF + provenance + early checkpoint:
```bash
python3 /skills/weekly-skill/scripts/bio_pathway_compiler.py \
  --spec /app/work/pathway_spec.json \
  --out-svg /app/output/bio_pathway.svg \
  --out-png /app/output/bio_pathway.png \
  --out-pdf /app/output/bio_pathway.pdf \
  --out-provenance /app/output/pathway_provenance.json \
  --case-json /input/case.json \
  --init-checkpoint /app/output/result.json
```

## 4. Step 3 — Independent Verification & Finalization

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

Illustrative verification output:
```json
{
  "passed": true,
  "error_count": 0,
  "warning_count": 0,
  "error_codes": []
}
```

## 5. Illustrative Surgical SVG Patch (`--edit-svg --patch`)

If an existing SVG drew PTEN -> PI3K with a pointed arrow instead of a blunt T-bar and misspelled `CDKN1A` as `CDKN1`:

```json
{
  "operations": [
    {"op": "ensure_sbgn_markers", "reason": "Inject standard T-bar marker into <defs>", "source_ref": "mechanism_note.md:L3"},
    {"op": "set_attr", "target_id": "path_e3", "attrs": {"marker-end": "url(#tbar-inhibit)", "stroke": "#B42329"}, "reason": "PTEN inhibits PI3K (T-bar required)", "source_ref": "mechanism_note.md:L3"},
    {"op": "rename_text", "target_id": "label_cdkn1a", "new_text": "CDKN1A", "font_style": "italic", "reason": "Correct human gene symbol and italic convention", "source_ref": "mechanism_note.md:L5"}
  ]
}
```

Run:
```bash
python3 /skills/weekly-skill/scripts/bio_pathway_compiler.py \
  --edit-svg /input/draft_pathway.svg \
  --patch /app/work/svg_patch.json \
  --out-svg /app/output/bio_pathway.svg \
  --out-png /app/output/bio_pathway.png \
  --out-pdf /app/output/bio_pathway.pdf \
  --out-provenance /app/output/pathway_provenance.json
```
