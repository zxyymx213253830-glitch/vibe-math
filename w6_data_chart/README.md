# Scientific Data Chart Studio (`sci-data-chart-studio`)

A deterministic, publication-grade Harbor Agent Skill for **scientific data chart generation, journal styling, annotation & statistical-honesty auditing, bidirectional data-to-primitive provenance, and source-preserving SVG/spec surgical editing**.

## Why This Skill Exists

General-purpose coding agents often generate figures that *look* plausible at first glance yet fail scientific publication review:
- Plotted bar heights, means, or error bars drift from raw CSV/XLSX tables or rely on fabricated/rounded arrays.
- Bar charts silently truncate the y-axis above zero, exaggerating small differences.
- Error bars omit whether they represent `SD`, `SEM`, or `95% CI`, or omit sample sizes `n`.
- Axis titles omit exact physical units, scientific entity names (genes, proteins, species, compounds) are misspelled, or Chinese/CJK labels render as tofu boxes.
- Outputs are delivered as non-editable rasters or SVGs with text converted to outlined `<path>` curves, making journal revision impossible.
- Editing an existing figure redraws everything from scratch instead of preserving untouched vector layers and logging exact changes.

`sci-data-chart-studio` eliminates these failure modes with a **3-script deterministic pipeline** backed by reusable journal presets and a 7-gate independent verifier.

## Package Structure

```text
submission/
├── SKILL.md                               # Harbor Agent Skill manifest & 5-stage SOP
├── README.md                              # Documentation, dependency matrix & reuse guide
├── GITHUB_URL.txt                         # Public repository URL
├── scripts/
│   ├── chart_data_intake.py               # Script 1: Multi-format intake, stats, entity & font profiler
│   ├── sci_chart_compiler.py              # Script 2: Publication chart compiler & surgical editor
│   └── chart_visual_data_verify.py        # Script 3: 7-gate visual, data-grounding & contract verifier
├── resources/
│   ├── journal_chart_presets.json         # Nature/Science/Cell/IEEE widths, DPI, Okabe-Ito/Tol palettes, fonts
│   └── chart_integrity_rubric.json        # Reusable 6-checkpoint scientific visualization rubric
└── examples/
    └── minimal_example.md                 # Clearly labeled illustrative end-to-end walkthrough
```

## Installation & Dependency Matrix

No external package installation is strictly required: all three scripts run on **Python 3.8+ standard library** (`csv`, `json`, `xml.etree.ElementTree`, `zipfile`, `statistics`, `math`, `zlib`, `struct`, `ast`). When scientific libraries or system tools are preinstalled, the skill automatically accelerates output fidelity:

| Component | Status | Used By | Purpose & Graceful Fallback |
|---|---|---|---|
| Python 3.8+ stdlib | **Required** | Scripts 1, 2, 3 | CSV/TSV/JSON/JSONL/XLSX/MD parsing, exact statistics & Student-t 95% CI, pure-Python vector SVG, stdlib PNG/PDF fallback, XML SVG surgical editing, 7-gate verification |
| `matplotlib` + `numpy` | Optional (Recommended) | Script 2 | Headless `Agg` publication typography, `svg.fonttype='none'`, `pdf.fonttype=42`, crisp 300-DPI PNG previews; falls back to `--stdlib-svg` if missing |
| `pymupdf` (`fitz`) or `pypdf` / `pdftotext` | Optional | Scripts 1, 2 | Extracts text/entities from primary biological PDF sources; converts `--stdlib-svg` / `--edit-svg` to 300-DPI PNG & PDF |
| `rsvg-convert` / `inkscape` | Optional | Script 2 | Preferred vector SVG-to-PNG/PDF converter for `--stdlib-svg` and `--edit-svg` |
| `Pillow` (`PIL`) | Optional | Script 3 | Exact RGB pixel-extrema non-blank check on `chart.png` (falls back to pure-stdlib `IHDR`/`pHYs`/size check) |
| `fc-list` | Optional | Script 1 | Discovers installed Latin and CJK sans-serif fonts on Linux (falls back to `matplotlib.font_manager`) |

```bash
# Optional local installation of accelerators
pip install matplotlib numpy pillow pymupdf
```

## Quickstart

### 1. Profile `/input/` Data, PDFs, SVGs & Fonts

```bash
python3 -B scripts/chart_data_intake.py --input-dir /input --out-dir /app/work
```

Outputs `/app/work/chart_data_index.json` (SHA-256 checksums, parsed units, per-group `n`/`mean`/`sd`/`sem`/`ci95_half`/`median`/`iqr` with 1-based row locators, PDF entities, SVG layers, font inventory) and `/app/work/case_brief.json`.

### 2. Scaffold & Compile Publication-Grade Multi-Panel Figures

```bash
python3 -B scripts/sci_chart_compiler.py \
  --index /app/work/chart_data_index.json \
  --scaffold /app/work/chart_spec.json

python3 -B scripts/sci_chart_compiler.py \
  --spec /app/work/chart_spec.json \
  --input-dir /input \
  --out-dir /app/output \
  --presets-file resources/journal_chart_presets.json \
  --init-checkpoint /app/output/result.json \
  --case /input/case.json \
  --status completed
```

Produces:
- `/app/output/chart.svg` (editable `<text>` elements + provenance `<metadata>`)
- `/app/output/chart.pdf` (TrueType embedded vector PDF)
- `/app/output/chart.png` (300-DPI preview with explicit `pHYs` DPI metadata)
- `/app/output/plot_spec.json` & `/app/output/reproduce_chart.py`
- `/app/output/chart_provenance.json` (bidirectional `primitives_to_source` + `source_to_primitives`)
- `/app/output/result.json`

### 3. Surgical Source-Preserving Edits

- **Patch a declarative chart spec (`--patch-spec`)**:
  ```bash
  python3 -B scripts/sci_chart_compiler.py \
    --spec /app/work/chart_spec.json \
    --patch-spec /app/work/spec_patch.json \
    --in-place --input-dir /input --out-dir /app/output
  ```
- **Edit an existing SVG without touching other layers (`--edit-svg`)**:
  ```bash
  python3 -B scripts/sci_chart_compiler.py \
    --edit-svg /input/existing_figure.svg \
    --svg-ops /app/work/svg_ops.json \
    --out-dir /app/output
  ```

### 4. Independent 7-Gate Verification

```bash
python3 -B scripts/chart_visual_data_verify.py \
  --out-dir /app/output \
  --index /app/work/chart_data_index.json \
  --case /input/case.json \
  --input-dir /input \
  --report /app/work/verify_report.json \
  --strict
```

## Scientific Chart Selection & Integrity Methodology

| Data Structure | Default Recommended Chart | Built-in Scientific Guardrails |
|---|---|---|
| Categorical groups × numeric measure (`n < 15/group`) | `grouped_bar_with_points` | Zero-baseline enforced (`y_min = 0`), deterministic jittered raw replicates overlaid, explicit `SD`/`SEM`/`95% CI` + `n` annotation, non-overlapping significance brackets |
| Categorical groups × numeric measure (`n >= 15/group`) | `box_strip` | Median + IQR box + `1.5×IQR` whiskers + jittered strip points + explicit `n` |
| Time / dose / numeric progression × response | `line_with_error_band` | Dual encoding (color + marker + linestyle for grayscale/CVD safety), shaded `95% CI`/`SD`/`SEM` ribbon, per-series `n` in legend |
| Two continuous variables | `scatter_regression` | Deterministic OLS fit + 95% confidence band + exact equation, $R^2$, $r$, and `n` |
| Numeric matrix / expression table | `heatmap` | Perceptually uniform `viridis` colormap, auto-contrasting cell text via WCAG luminance, unit-labeled colorbar |
| Existing SVG figure + revision brief | `--edit-svg` | Preserves untouched XML layers/IDs/transforms while logging exact old→new edit diffs |

## Limitations & Scope Boundaries

- **Statistical method validity**: This skill maps source data accurately and visualizes explicit summary/test outputs; it does *not* substitute for experimental design or choosing hypothesis tests beyond what `/input/` specifies.
- **No data fabrication**: Missing, `NaN`, or `Inf` values are never silently interpolated or replaced; excluded rows are transparently reported in `chart_provenance.json` and `result.json["uncertainty"]`.
- **Zero-dependency raster fallback**: When `matplotlib`, `rsvg-convert`, and `pymupdf` are all absent simultaneously, `--stdlib-svg` still generates full-fidelity editable vector `chart.svg` plus valid geometric fallback `chart.png`/`chart.pdf`, though full glyph rasterization inside the pure-stdlib PNG fallback is coarse compared to `matplotlib`/`pymupdf`.
- **Scientific visual judgment**: Automated 7-gate verification catches geometric overlaps, clipping, truncated bar axes, missing units/uncertainty/`n`, CVD/WCAG issues, and data-to-chart numeric drift, and should always be paired with visual inspection of `chart.png`.

## Reusing Ecosystem Assets

- `resources/journal_chart_presets.json` can be imported directly by any plotting workflow to enforce Nature/Science/Cell/IEEE column widths, font hierarchies, Okabe-Ito & Paul Tol colorblind-safe palettes, dual-encoding markers/linestyles, and CJK/Latin font stacks.
- `resources/chart_integrity_rubric.json` provides a machine-readable six-checkpoint rubric and tolerance specification usable as a standalone pre-submission QA checklist for scientific figures.
