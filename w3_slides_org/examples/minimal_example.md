# Minimal End-to-End Usage Example

> **[ILLUSTRATIVE EXAMPLE — NOT A FORMAL BENCHMARK CASE]**
> All paper titles, metrics, file paths, and outputs below are synthetic illustrative data created solely to demonstrate the interface, CLI invocations, and artifact structure of `academic-presentation-organizer`.

---

## 1. Synthetic Input Directory (`/input/`)

Suppose `/input/` contains:
- `/input/case.json`:
```json
{
  "case_id": "demo_conf_12min_001",
  "audience": "conference_peers",
  "duration_min": 12,
  "qa_budget_sec": 180,
  "min_slides": 8,
  "max_slides": 12,
  "language": "en",
  "talk_goal": "Demonstrate that SparseGate reduces inference latency by 38.4% at <= 0.3% accuracy drop while bounding out-of-distribution failure modes.",
  "output_contract": {
    "required_fields": [
      "case_id",
      "status",
      "presentation_deck",
      "slide_outline",
      "slide_evidence_map",
      "rendered_previews",
      "qa_preparation",
      "sources",
      "uncertainty",
      "change_records"
    ]
  }
}
```
- `/input/task.md`: 12-minute conference oral presentation instructions targeting domain peers, requiring an editable `.pptx`, slide-level evidence map, speaker notes, and backup Q&A slides.
- `/input/paper.md` (or `paper.pdf`): A synthetic paper describing **SparseGate** (`94.2%` accuracy vs `94.5%` dense baseline, `38.4%` latency reduction from `41.2 ms` to `25.4 ms`, `Table 1`, `Fig. 1`, `Eq. (1)`, plus explicit limitation that accuracy drops `-4.8%` under severe sensor noise).
- `/input/fig1_architecture.png`: Diagram image (`960x540 px`).
- `/input/conf_template.pptx`: Optional 16:9 conference master template.

---

## 2. Step-by-Step CLI Execution

### Step 1: Source Intake & Template/Font Inspection
```bash
python3 /skills/weekly-skill/scripts/talk_source_intake.py \
  --input-dir /input \
  --work-dir /app/work
```

**Illustrative Console Output**:
```text
[OK] talk_source_intake completed | case_id=demo_conf_12min_001 | docs=2 figs=1 tables=1 nums=18 limits=2 decks=1 warnings=0
     -> /app/work/case_brief.json
     -> /app/work/talk_index.json
```

### Step 2: Scaffold Calibrated Blueprint & Refine
```bash
python3 /skills/weekly-skill/scripts/slide_plan_builder.py \
  --talk-index /app/work/talk_index.json \
  --case-brief /app/work/case_brief.json \
  --scaffold /app/work/deck_plan.json
```

The agent refines `/app/work/deck_plan.json` so every content slide has an Assertion-Evidence title, `<= 65` words, verified `evidence_refs`, complementary oral `speaker_notes`, a Kept-vs-Cut `content_tradeoffs` table, and a 4-category `qa_bank`.

**Illustrative Slide Entry (`deck_plan.json` excerpt)**:
```json
{
  "slide_id": "S05",
  "slide_number": 5,
  "role": "main",
  "arc_stage": "evidence_results",
  "layout_index": 1,
  "layout_name": "Title and Content",
  "assertion_title": "SparseGate cuts median latency by 38.4% while keeping accuracy within 0.3% of dense baseline",
  "key_points": [
    "Latency drops from 41.2 ms to 25.4 ms on edge GPU (Table 1).",
    "Top-1 accuracy holds at 94.2% vs 94.5% dense reference across 5 seeds.",
    "Pareto-dominant against pruning and quantization baselines at matched FLOPs."
  ],
  "visual_element": {
    "type": "table",
    "ref_id": "Table 1",
    "caption": "Main latency-accuracy benchmark (paper.md:L42)",
    "headers": ["Method", "Top-1 (%)", "Latency (ms)"],
    "rows": [
      ["Dense Baseline", "94.5", "41.2"],
      ["SparseGate (Ours)", "94.2", "25.4"]
    ],
    "source_locator": "paper.md:L42",
    "status": "verified_table"
  },
  "evidence_strength": "STRONG_DIRECT",
  "evidence_refs": [
    {
      "claim_fragment": "38.4% latency reduction (41.2 ms -> 25.4 ms)",
      "source_locator": "paper.md:L42",
      "source_quote_or_value": "25.4 ms (-38.4% vs 41.2 ms)",
      "ref_type": "table"
    },
    {
      "claim_fragment": "94.2% vs 94.5% accuracy",
      "source_locator": "paper.md:L44",
      "source_quote_or_value": "94.2% vs 94.5%",
      "ref_type": "number"
    }
  ],
  "allocated_seconds": 95,
  "speaker_notes": "Now let us examine whether dynamic sparsity actually translates into wall-clock speedups on commodity hardware. Comparing rows one and two in Table 1, our block-aligned routing cuts real execution latency from forty-one point two to twenty-five point four milliseconds, sacrificing only zero point three percentage points of accuracy. Unlike unstructured pruning, which suffers sparse-kernel overhead, our gains hold consistently across five random seeds.",
  "transition_cue": "Next, let us verify where this advantage breaks down under out-of-distribution sensor noise.",
  "qa_links": ["Q02", "Q03"]
}
```

### Step 3: Build Editable Deliverables, Render Visual Previews & Write Checkpoint
```bash
python3 /skills/weekly-skill/scripts/slide_plan_builder.py \
  --talk-index /app/work/talk_index.json \
  --case-brief /app/work/case_brief.json \
  --plan /app/work/deck_plan.json \
  --output-dir /app/output \
  --render-previews \
  --init-checkpoint /app/output/result.json
```

**Illustrative Console Output**:
```text
[OK] Wrote checkpoint result.json -> /app/output/result.json
[OK] slide_plan_builder completed | lint=PASS (err=0, warn=0) | main=8 backup=2 | time=720s/720s | pptx=python-pptx preview=libreoffice_headless
     -> /app/output/slide_outline.md
     -> /app/output/slide_evidence_map.json
     -> /app/output/presentation.pptx
     -> /app/work/render_audit.json
```

### Step 4: Independent Strict Verification & Finalization
```bash
python3 /skills/weekly-skill/scripts/slides_grounding_verify.py \
  --talk-index /app/work/talk_index.json \
  --case-brief /app/work/case_brief.json \
  --plan /app/work/deck_plan.json \
  --outline /app/output/slide_outline.md \
  --evidence-map /app/output/slide_evidence_map.json \
  --result-json /app/output/result.json \
  --pptx /app/output/presentation.pptx \
  --render-audit /app/work/render_audit.json \
  --report-out /app/work/verify_report.json \
  --strict \
  --finalize-result
```

**Illustrative Console Output**:
```text
[PASS] slides_grounding_verify | case_id=demo_conf_12min_001 | errors=0 warnings=0 | nums_checked=14 ungrounded=0 | time=720s/720s
     -> /app/work/verify_report.json
```

---

## 3. Illustrative Final `/app/output/result.json` Excerpt

```json
{
  "case_id": "demo_conf_12min_001",
  "status": "completed",
  "talk_brief": {
    "preset": "12min_conference",
    "time_budget_sec": 720,
    "allocated_main_sec": 720,
    "main_slide_count": 8,
    "backup_slide_count": 2
  },
  "presentation_deck": "/app/output/presentation.pptx",
  "slide_outline": "/app/output/slide_outline.md",
  "slide_evidence_map": "/app/output/slide_evidence_map.json",
  "rendered_previews": {
    "pdf": "/app/output/slide_previews.pdf",
    "contact_sheet": "/app/output/slide_previews.png",
    "html": "/app/output/slide_preview.html"
  },
  "verification": {
    "status": "PASS",
    "error_count": 0,
    "warning_count": 0,
    "checked_quantitative_claims": 14
  },
  "sources": ["conf_template.pptx", "fig1_architecture.png", "paper.md"],
  "uncertainty": [],
  "change_records": [
    {"action": "load_template", "source": "/input/conf_template.pptx", "layouts_preserved": 6}
  ]
}
```
