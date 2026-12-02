# Minimal End-to-End Illustrative Example

> **Illustrative Example Only — Not a Formal Test Case or Pre-baked Output.**
> All numbers below are synthetic demo data solely to illustrate the exact CLI interface, file contracts, surgical patching workflow, and verification output.

## 1. Illustrative Input Files (`/input/`)

`/input/case.json`:
```json
{
  "case_id": "demo-chart-001",
  "output_contract": {
    "required_fields": [
      "case_id",
      "status",
      "editable_sources",
      "exports",
      "sources",
      "uncertainty",
      "change_records",
      "summary"
    ]
  }
}
```

`/input/assay_example.csv`:
```csv
Condition,Genotype,Fluorescence (a.u.)
Control,WT,10.2
Control,WT,11.0
Control,WT,9.8
Control,WT,10.6
Control,WT,10.4
Treated,WT,18.4
Treated,WT,19.1
Treated,WT,17.8
Treated,WT,18.9
Treated,WT,18.3
```

## 2. Stage 1 — Intake & Profiling

```bash
python3 -B /skills/weekly-skill/scripts/chart_data_intake.py \
  --input-dir /input \
  --out-dir /app/work
```

Illustrative stdout:
```json
{"status": "OK", "case_id": "demo-chart-001", "tables": 1, "svgs": 0, "pdfs": 0, "recommendations": 1, "warnings": 0}
```

`/app/work/chart_data_index.json` records `Fluorescence (a.u.)` (`base_name="Fluorescence"`, `unit="a.u."`), per-group stats (`Control/WT`: `mean=10.4, sd=0.447214, n=5, source_rows=[2,3,4,5,6]`; `Treated/WT`: `mean=18.5, sd=0.514782, n=5, source_rows=[7,8,9,10,11]`), SHA-256 hash, and available Latin/CJK fonts.

## 3. Stage 2 — Scaffold, Compile & Early Checkpoint

```bash
python3 -B /skills/weekly-skill/scripts/sci_chart_compiler.py \
  --index /app/work/chart_data_index.json \
  --scaffold /app/work/chart_spec.json

python3 -B /skills/weekly-skill/scripts/sci_chart_compiler.py \
  --spec /app/work/chart_spec.json \
  --input-dir /input \
  --out-dir /app/output \
  --presets-file /skills/weekly-skill/resources/journal_chart_presets.json \
  --init-checkpoint /app/output/result.json \
  --case /input/case.json \
  --status partial
```

## 4. Stage 3 — Surgical Spec Revision (`--patch-spec`)

`/app/work/spec_patch.json`:
```json
{
  "reason": "Switch to Paul Tol Bright palette and add reported significance bracket",
  "operations": [
    {"op": "update_palette", "palette": "tol_bright"},
    {
      "op": "add_significance_bracket",
      "panel_id": "panel_a",
      "bracket": {
        "group_a": ["Control", "WT"],
        "group_b": ["Treated", "WT"],
        "label": "p = 0.0002 (***)",
        "test": "reported two-sided Welch t-test"
      }
    }
  ]
}
```

```bash
python3 -B /skills/weekly-skill/scripts/sci_chart_compiler.py \
  --spec /app/work/chart_spec.json \
  --patch-spec /app/work/spec_patch.json \
  --in-place \
  --input-dir /input \
  --out-dir /app/output \
  --presets-file /skills/weekly-skill/resources/journal_chart_presets.json \
  --init-checkpoint /app/output/result.json \
  --case /input/case.json \
  --status completed
```

## 5. Stage 4 — Strict Verification

```bash
python3 -B /skills/weekly-skill/scripts/chart_visual_data_verify.py \
  --out-dir /app/output \
  --index /app/work/chart_data_index.json \
  --case /input/case.json \
  --input-dir /input \
  --report /app/work/verify_report.json \
  --strict
```

Illustrative verification output:
```json
{
  "status": "PASS",
  "error_count": 0,
  "warning_count": 0,
  "metrics": {
    "checked_primitives": 2,
    "mismatched_primitives": 0,
    "svg_text_nodes": 16,
    "png_info": {"valid": true, "dpi": 300.0, "non_blank": true}
  },
  "findings": []
}
```

## 6. Illustrative `/app/output/result.json`

```json
{
  "case_id": "demo-chart-001",
  "status": "completed",
  "editable_sources": [
    "/app/output/chart.svg",
    "/app/output/plot_spec.json",
    "/app/output/reproduce_chart.py"
  ],
  "exports": {
    "svg": "/app/output/chart.svg",
    "pdf": "/app/output/chart.pdf",
    "png": "/app/output/chart.png",
    "provenance": "/app/output/chart_provenance.json",
    "dpi": 300.0
  },
  "sources": [
    {"source_file": "assay_example.csv", "sha256": "<verified-sha256>"}
  ],
  "uncertainty": [],
  "change_records": [
    {"op": "update_palette", "target": "palette", "before": "okabe_ito", "after": "tol_bright"},
    {"op": "add_significance_bracket", "target": "panel_a.significance_brackets"}
  ],
  "summary": "Compiled 1 panel(s) with 2 source-bound primitive(s) and editable SVG/PDF/300-DPI PNG exports."
}
```
