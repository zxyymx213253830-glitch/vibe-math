# Minimal Illustrative Examples (`w5-exp-diagram`)

> **ILLUSTRATIVE EXAMPLES ONLY** — The cases below are synthetic walkthroughs demonstrating exact inputs, CLI invocations, declarative specs, surgical SVG patches, and verification reports. They are **not** formal benchmark cases or pre-baked answers.

---

## Example 1: Experimental Apparatus Schematic (Laser-Induced Fluorescence Catalytic Microreactor)

### 1.1 Illustrative Input (`/input/case.json` + `/input/methods.md`)

`/input/case.json`:
```json
{
  "case_id": "demo-apparatus-lif-01",
  "title": "LIF Catalytic Microreactor Apparatus",
  "output_contract": {
    "required_fields": [
      "case_id",
      "status",
      "editable_source",
      "rendered_png",
      "rendered_pdf",
      "provenance_report",
      "sources",
      "uncertainty",
      "change_records"
    ]
  }
}
```

`/input/methods.md` (excerpt):
```markdown
1. Feed Delivery: Ar carrier gas (50 sccm) from the Gas Cylinder passes through a Mass Flow Controller (MFC) and mixes with liquid substrate pumped at 0.5 mL/min by a Syringe Pump into the Quartz Microreactor.
2. Thermal Control: The Quartz Microreactor is heated to 320 °C at 1.5 bar inside a Tube Furnace monitored by a K-type Thermocouple connected to a PID Controller (closed-loop feedback to furnace).
3. Optical Diagnostics: A 532 nm Diode Laser (40 mW) passes through a Focusing Lens onto the Quartz Microreactor optical window; fluorescence emission is collected into a CCD Spectrometer (600-750 nm) wired to the DAQ Workstation.
4. Exhaust: Reactor effluent flows through a Cold Trap condenser to the Exhaust Vent. Catalyst loading mass is omitted from this draft.
```

### 1.2 Exact CLI Commands

```bash
# Step 1: Source intake
python3 /skills/weekly-skill/scripts/diagram_source_intake.py \
  --input-dir /input \
  --out /app/work/diagram_source_index.json \
  --brief-out /app/work/case_brief.json

# Step 2: Scaffold & refine /app/work/diagram_spec.json
python3 /skills/weekly-skill/scripts/schematic_roadmap_compiler.py \
  --scaffold --source-index /app/work/diagram_source_index.json \
  --mode apparatus_schematic --out /app/work/diagram_spec.json

# Step 3: Compile layered SVG + Mermaid + 300-DPI PNG + Vector PDF + checkpoint
python3 /skills/weekly-skill/scripts/schematic_roadmap_compiler.py \
  --spec /app/work/diagram_spec.json \
  --source-index /app/work/diagram_source_index.json \
  --out-dir /app/output --dpi 300 \
  --case-json /input/case.json \
  --init-checkpoint /app/output/result.json \
  --checkpoint-status completed

# Step 4: Strict visual + scientific grounding verification
python3 /skills/weekly-skill/scripts/diagram_visual_grounding_verify.py \
  --svg /app/output/diagram.svg \
  --png /app/output/diagram.png \
  --pdf /app/output/diagram.pdf \
  --provenance /app/output/diagram_provenance.json \
  --source-index /app/work/diagram_source_index.json \
  --case-json /input/case.json \
  --result-json /app/output/result.json \
  --report /app/work/verify_report.json --strict
```

### 1.3 Refined `/app/work/diagram_spec.json` (Excerpt)

```json
{
  "mode": "apparatus_schematic",
  "case_id": "demo-apparatus-lif-01",
  "title": "LIF Catalytic Microreactor Experimental Apparatus",
  "subtitle": "Source-grounded fluidic, thermal, optical, and DAQ schematic",
  "zones": [
    {"id": "z_feed", "label": "Feed Delivery", "node_ids": ["gas_cyl", "mfc", "syringe_pump"], "source_locator": "methods.md:L1"},
    {"id": "z_rxn", "label": "Reaction & Thermal Control", "node_ids": ["reactor", "pid_ctrl"], "source_locator": "methods.md:L2"},
    {"id": "z_opt", "label": "Optical LIF & DAQ", "node_ids": ["laser", "lens", "spectrometer", "daq"], "source_locator": "methods.md:L3"}
  ],
  "nodes": [
    {"id": "gas_cyl", "label": "Ar Gas Cylinder", "glyph": "tank", "col": 0, "row": 0, "params": ["50 sccm"], "source_locator": "methods.md:L1"},
    {"id": "reactor", "label": "Quartz Microreactor", "glyph": "reactor", "col": 2, "row": 0, "params": ["320 °C", "1.5 bar", "Catalyst mass: [NOT_REPORTED]"], "source_locator": "methods.md:L2"},
    {"id": "laser", "label": "Diode Laser", "glyph": "laser", "col": 0, "row": 1, "params": ["532 nm", "40 mW"], "source_locator": "methods.md:L3"}
  ],
  "edges": [
    {"id": "e1", "from": "gas_cyl", "to": "reactor", "flow_type": "gas", "label": "Ar 50 sccm", "source_locator": "methods.md:L1"},
    {"id": "e2", "from": "laser", "to": "reactor", "flow_type": "optical", "label": "532 nm excitation", "source_locator": "methods.md:L3"},
    {"id": "e3", "from": "pid_ctrl", "to": "reactor", "flow_type": "feedback", "label": "PID thermal loop", "source_locator": "methods.md:L2"}
  ]
}
```

### 1.4 Illustrative Verification Output (`verify_report.json` summary)

```json
{
  "status": "PASS",
  "error_count": 0,
  "warning_count": 0,
  "error_codes": [],
  "report": "/app/work/verify_report.json"
}
```

---

## Example 2: 4-Phase Technical Roadmap with Parallel Tracks & Feedback Loop

Set `"mode": "technical_roadmap"` in `/app/work/diagram_spec.json` and define `phases`, optional `tracks`, `decision` diamond nodes, and `flow_type: "feedback"` return loops:

```json
{
  "mode": "technical_roadmap",
  "case_id": "demo-roadmap-02",
  "title": "4-Phase Assay & Catalyst Optimization Roadmap",
  "phases": [
    {"id": "p1", "title": "Phase 1: Design", "subtitle": "Month 1-3", "milestone": "M1: Candidate Library", "source_locator": "plan.md:L2"},
    {"id": "p2", "title": "Phase 2: Synthesis", "subtitle": "Month 4-6", "milestone": "M2: Verified Batches", "source_locator": "plan.md:L5"},
    {"id": "p3", "title": "Phase 3: Screening & QC", "subtitle": "Month 7-9", "milestone": "M3: QC Gate >= 95%", "source_locator": "plan.md:L8"},
    {"id": "p4", "title": "Phase 4: Scale-Up", "subtitle": "Month 10-12", "milestone": "M4: Pilot Validation", "source_locator": "plan.md:L11"}
  ],
  "nodes": [
    {"id": "qc_gate", "label": "QC Yield >= 95%?", "glyph": "decision", "phase": "p3", "row": 0, "step_num": "S4", "source_locator": "plan.md:L9"}
  ],
  "edges": [
    {"id": "e_fb", "from": "qc_gate", "to": "synth", "flow_type": "feedback", "label": "Fail: re-tune synthesis", "source_locator": "plan.md:L10"}
  ]
}
```

The compiler automatically routes `e_fb` through a dedicated bottom gutter lane below the milestone pills so it never crosses Phase 2 or Phase 3 cards.

---

## Example 3: Source-Preserving Surgical SVG Edit

When `/input/figure_v1.svg` already exists and only a parameter label and reversed flow arrow need correction:

```bash
python3 /skills/weekly-skill/scripts/schematic_roadmap_compiler.py \
  --edit-svg /input/figure_v1.svg \
  --patch /app/work/svg_patch.json \
  --out-dir /app/output \
  --dpi 300 \
  --case-json /input/case.json \
  --init-checkpoint /app/output/result.json \
  --checkpoint-status completed
```

Untouched `<g>` layers, coordinates, fonts, and styles remain verbatim; `diagram_provenance.json` records `before` and `after` states for every applied patch operation.
