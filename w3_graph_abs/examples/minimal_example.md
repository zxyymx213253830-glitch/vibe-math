# Minimal End-to-End Example (Illustrative Only)

> **ILLUSTRATIVE EXAMPLE NOTICE**: The synthetic paper excerpt, CSV dataset, visual specification, and sample outputs shown below are purely illustrative to demonstrate the CLI interface, file formats, and verification loop. They are **not** formal benchmark test cases or pre-baked answers.

---

## 1. Illustrative Input Materials (`/input/`)

### `/input/case.json`
```json
{
  "case_id": "demo_ga_photocatalyst_001",
  "title": "Single-Atom Cu-TiO2 Photocatalytic CO2 Reduction",
  "output_contract": {
    "required_fields": [
      "editable_source",
      "exported_artifacts",
      "provenance_file",
      "visual_summary"
    ]
  }
}
```

### `/input/paper_excerpt.md`
```markdown
## Abstract
Conventional TiO2 photocatalysts suffer from rapid electron-hole recombination and poor CO2 adsorption selectivity.
We engineered single-atom Cu sites anchored on oxygen-vacancy-rich TiO2 nanosheets (Cu1/TiO2-Ov) via wet impregnation and 350 °C calcination.
Under simulated solar illumination (AM 1.5G, 100 mW cm-2), Cu1/TiO2-Ov achieved a CH4 evolution rate of 48.6 µmol g-1 h-1 with 92.4% selectivity—a 4.2-fold increase over pristine TiO2 (11.6 µmol g-1 h-1, 41.0% selectivity, n = 3).
Single-atom Cu-Ov synergy suppresses charge recombination and lowers the *COOH formation barrier, offering a scalable route for solar fuel synthesis.
```

### `/input/activity_data.csv`
```csv
Catalyst,CH4_rate,Selectivity_pct,Error
TiO2,11.6,41.0,1.2
TiO2-Ov,24.8,68.5,1.8
Cu1/TiO2-Ov,48.6,92.4,2.1
```

---

## 2. Step-by-Step Invocation

### Step 1: Extract Grounded Source Index & Case Brief
```bash
python3 /skills/weekly-skill/scripts/ga_source_extract.py \
  --input-dir /input \
  --out-dir /app/work
```

Illustrative console output:
```text
[OK] Extracted case_id=demo_ga_photocatalyst_001 mode=data_bound_graphical_abstract | files=2 segments=7 tables=1 svgs=0 unique_numbers=14 warnings=0
     -> /app/work/ga_source_index.json
     -> /app/work/case_brief.json
```

### Step 2: Author Declarative `/app/work/ga_spec.json`
```json
{
  "schema_version": "1.0.0",
  "canvas_preset": "elsevier_wide",
  "palette": "okabe_ito_clean",
  "layout_archetype": "left_to_right_pipeline",
  "title": "Single-Atom Cu1/TiO2-Ov Boosts Solar CO2-to-CH4 Conversion",
  "subtitle": "Oxygen-vacancy anchoring suppresses charge recombination and enhances CH4 selectivity",
  "title_source_refs": ["paper_excerpt.md:L2-L5"],
  "conditions_note": "AM 1.5G | 100 mW cm-2 | n = 3",
  "conditions_source_refs": ["paper_excerpt.md:L2-L5"],
  "takeaway": "Cu1-Ov synergy achieves 48.6 umol g-1 h-1 CH4 (92.4% selectivity; 4.2-fold over TiO2).",
  "takeaway_source_refs": ["paper_excerpt.md:L2-L5"],
  "panels": [
    {
      "id": "panel_problem",
      "stage_badge": "1",
      "role": "problem",
      "title": "Bottleneck in Pristine TiO2",
      "bullets": [
        "Fast electron-hole recombination limits yield",
        "Pristine TiO2: 11.6 umol g-1 h-1 (41.0% CH4)"
      ],
      "visual": {
        "type": "crystal_lattice",
        "labels": ["Pristine TiO2 Surface"],
        "source_refs": ["paper_excerpt.md:L2-L5"]
      },
      "source_refs": ["paper_excerpt.md:L2-L5"]
    },
    {
      "id": "panel_method",
      "stage_badge": "2",
      "role": "mechanism",
      "title": "Cu1/TiO2-Ov Anchoring",
      "bullets": [
        "Wet impregnation + 350 C calcination",
        "Lowers *COOH barrier & suppresses recombination"
      ],
      "visual": {
        "type": "pathway_chain",
        "labels": ["CO2 + hv", "Cu1-Ov Site", "CH4 (92.4%)"],
        "relation": "activating",
        "source_refs": ["paper_excerpt.md:L2-L5"]
      },
      "source_refs": ["paper_excerpt.md:L2-L5"]
    },
    {
      "id": "panel_results",
      "stage_badge": "3",
      "role": "results",
      "title": "Photocatalytic Performance",
      "bullets": [
        "4.2-fold higher CH4 rate vs pristine TiO2"
      ],
      "chart": {
        "type": "bar",
        "source_csv": "activity_data.csv",
        "x_column": "Catalyst",
        "y_columns": ["CH4_rate"],
        "err_column": "Error",
        "y_label": "CH4 Evolution Rate",
        "unit": "umol g-1 h-1",
        "source_refs": ["activity_data.csv:row2", "activity_data.csv:row3", "activity_data.csv:row4"]
      },
      "source_refs": ["activity_data.csv:row4", "paper_excerpt.md:L2-L5"]
    }
  ],
  "connectors": [
    {"id": "conn_1_2", "from": "panel_problem", "to": "panel_method", "label": "350 C", "relation": "activating", "source_refs": ["paper_excerpt.md:L2-L5"]},
    {"id": "conn_2_3", "from": "panel_method", "to": "panel_results", "label": "4.2-fold", "relation": "activating", "source_refs": ["paper_excerpt.md:L2-L5"]}
  ]
}
```

### Step 3: Compile Editable SVG, Export PNG/PDF Previews & Write Checkpoint
```bash
python3 /skills/weekly-skill/scripts/ga_svg_render_engine.py \
  --spec /app/work/ga_spec.json \
  --data-dir /input \
  --svg-out /app/output/graphical_abstract.svg \
  --png-out /app/output/graphical_abstract.png \
  --pdf-out /app/output/graphical_abstract.pdf \
  --provenance-out /app/output/element_provenance.json \
  --case-brief /app/work/case_brief.json \
  --init-checkpoint /app/output/result.json \
  --dpi 300
```

### Step 4: Dual Visual-Geometry & Scientific-Grounding Verification
```bash
python3 /skills/weekly-skill/scripts/ga_visual_grounding_verify.py \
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

Illustrative passing audit output:
```text
[PASS] errors=0 warnings=0 | words=82 min_font=11.0px min_contrast=5.23:1 overlaps=0 clip=0 grounded_nums=13/13
  Report -> /app/work/verification_report.json
```

---

## 3. Illustrative Source-Preserving SVG Edit Patch (`/app/work/svg_patch.json`)

When editing an existing vector diagram (`/input/figure03_source.svg`) instead of redrawing from scratch:

```json
{
  "replace_text": [
    {
      "id": "label_yield",
      "new_text": "CH4: 48.6 umol g-1 h-1",
      "source_refs": ["activity_data.csv:row4"]
    }
  ],
  "recolor": [
    {
      "from": "#ff0000",
      "to": "#B84A00",
      "source_refs": ["resources/journal_ga_presets.json"]
    }
  ],
  "add_legend": {
    "expand_canvas": true,
    "items": [
      {"label": "TiO2 Control", "color": "#006BA6"},
      {"label": "Cu1/TiO2-Ov", "color": "#B84A00"}
    ],
    "source_refs": ["activity_data.csv:row2", "activity_data.csv:row4"]
  }
}
```
