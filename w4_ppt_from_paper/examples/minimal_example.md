# Illustrative Minimal End-to-End Example

> **Disclaimer**: Everything in this document is a **synthetic, illustrative example** created solely to demonstrate the input/output interface, declarative `deck_spec.json` structure, CLI invocation, and verification flow. It is **not** a formal test case or pre-baked evaluation answer.

---

## 1. Illustrative Input Directory (`/input/`)

Suppose `/input/` contains:
- `/input/case.json`:
```json
{
  "case_id": "example_synthetic_paper_001",
  "audience": "ML Systems Workshop (12-minute oral)",
  "duration_minutes": 12,
  "min_slides": 5,
  "max_slides": 8,
  "language": "en",
  "output_contract": {
    "required_fields": [
      "case_id",
      "presentation_pptx",
      "presentation_pdf",
      "slide_previews",
      "slide_evidence_map",
      "speaker_notes_path",
      "render_record"
    ]
  }
}
```
- `/input/paper.md` (illustrative synthetic paper excerpt):
  - Title: *SparseRoute: Adaptive Token Routing for Low-Latency Edge Transformers*
  - Section 1 (Introduction): Dense transformer layers waste 62.4% of compute on redundant background tokens (`p.1`).
  - Section 2 (Method): Two-stage dynamic router + quantized KV-cache compression (`p.2`), schematic in `Figure 1`.
  - Section 3 (Experiments): `Table 1` comparing Dense Baseline (`84.1%` accuracy, `48.2 ms` latency) vs `SparseRoute (Ours)` (`83.9%` accuracy, `19.4 ms` latency — `2.48x` speedup) on EdgeBench (`p.3`).
  - Section 4 (Limitations): Calibration threshold degrades under severe domain shift and sequence lengths above `4096` tokens (`p.4`).

---

## 2. Step-by-Step CLI Execution

### Step 1: Intake & Indexing

```bash
python3 /skills/weekly-skill/scripts/paper_to_deck_intake.py \
  --input-dir /input \
  --case-json /input/case.json \
  --work-dir /app/work \
  --out-index /app/work/paper_deck_index.json \
  --out-brief /app/work/case_brief.json
```

Illustrative stdout:
```text
[INTAKE OK] case_id=example_synthetic_paper_001 | pages=4 sections=5 tables=1 figures=1 (imgs=0) metrics=14 limitations=2 edge_cases=1
```

### Step 2: Author Declarative `/app/work/deck_spec.json` (Excerpt)

```json
{
  "schema_version": "1.0.0",
  "case_id": "example_synthetic_paper_001",
  "deck_title": "SparseRoute: Adaptive Token Routing for Low-Latency Edge Transformers",
  "authors": "A. Researcher, B. Collaborator",
  "language": "en",
  "theme": "academic_navy",
  "talk_duration_min": 12,
  "footer_text": "SparseRoute | Edge ML Workshop",
  "slides": [
    {
      "slide_id": "S01",
      "narrative_stage": "title",
      "layout": "title_slide",
      "kicker": "WORKSHOP ORAL PRESENTATION",
      "title": "SparseRoute: Adaptive Token Routing for Low-Latency Edge Transformers",
      "subtitle": "Audience: ML Systems Workshop | 12-Minute Oral",
      "meta_lines": ["Authors: A. Researcher, B. Collaborator", "Source: paper.md"],
      "takeaway": "Adaptive token routing delivers 2.48x lower latency (19.4 ms vs 48.2 ms) while retaining 83.9% accuracy.",
      "pacing_sec": 45,
      "speaker_notes": {
        "transition": "Good morning; today we tackle why edge transformers burn latency on redundant tokens.",
        "oral_script": "Frame the deployment tension between dense attention accuracy and strict millisecond budgets on edge hardware before reviewing the prior bottleneck.",
        "emphasis": "Preview our core trade-off upfront: more than doubling throughput at negligible accuracy loss.",
        "qa_backup": "Hardware benchmark specifications are documented in Section 3, page 3."
      },
      "source_refs": [
        {
          "section_id": "sec_01_introduction",
          "paragraph_id": "p01_b002",
          "page": 1,
          "figure_id": null,
          "table_id": "Table 1",
          "evidence_type": "empirical_data",
          "verbatim_quote": "Dense transformer layers waste 62.4% of compute on redundant background tokens."
        }
      ]
    },
    {
      "slide_id": "S04",
      "narrative_stage": "results_or_evidence",
      "layout": "results_table",
      "kicker": "03 / QUANTITATIVE RESULTS",
      "title": "Table 1: SparseRoute Cuts Latency 2.48x at Near-Parity Accuracy",
      "table_id": "Table 1",
      "headers": ["Method", "EdgeBench Acc (%)", "Latency (ms)", "Speedup"],
      "rows": [
        ["Dense Baseline (Prior)", "84.1%", "48.2 ms", "1.00x"],
        ["SparseRoute (Ours)", "83.9%", "19.4 ms", "2.48x"]
      ],
      "takeaway": "Source: Table 1 (p.3). Ours reduces latency from 48.2 ms to 19.4 ms while keeping 83.9% vs 84.1% baseline accuracy.",
      "pacing_sec": 85,
      "speaker_notes": {
        "transition": "Let us verify whether the routing overhead actually pays off on real edge benchmarks.",
        "oral_script": "Point first to the baseline latency row, then contrast it with our row at the bottom; highlight that routing cuts runtime more than in half without retraining the backbone.",
        "emphasis": "Keep baseline and proposed rows explicitly distinguished and preserve exact reported units.",
        "qa_backup": "All runs use identical EdgeBench hardware protocols from Section 3."
      },
      "source_refs": [
        {
          "section_id": "sec_03_experiments",
          "paragraph_id": null,
          "page": 3,
          "figure_id": null,
          "table_id": "Table 1",
          "evidence_type": "empirical_data",
          "verbatim_quote": "Table 1: EdgeBench comparison of Dense Baseline and SparseRoute"
        }
      ]
    }
  ]
}
```

### Step 3: Compile Editable `.pptx` + Previews + Evidence Map

```bash
python3 /skills/weekly-skill/scripts/pptx_deck_compiler.py \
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
```

### Step 4: Dual Visual & Grounding Verification

```bash
python3 /skills/weekly-skill/scripts/pptx_visual_grounding_verify.py \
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

Illustrative verified output:
```text
[VERIFY PASS] slides=6 errors=0 warnings=0 -> /app/work/verify_report.json
```
