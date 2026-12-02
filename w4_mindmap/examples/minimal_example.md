# Illustrative End-to-End Walkthrough (Synthetic Example)

> **ILLUSTRATIVE EXAMPLE ONLY**: This walkthrough uses a small, self-contained synthetic research excerpt to demonstrate CLI interfaces, file formats, and verification behavior. It is **NOT** a formal evaluation case, whiteboard, or pre-baked answer.

## 1. Illustrative Input

Suppose `/input/` contains:
- `/input/case.json`:
  ```json
  {
    "case_id": "demo-sparse-attn-001",
    "title": "Sparse Routing Transformer Reading Map",
    "language": "en",
    "layout": "radial",
    "max_depth": 4,
    "output_contract": {
      "required_fields": ["mindmap_json", "mindmap_md", "mindmap_mmd", "mindmap_opml", "mindmap_svg", "mindmap_png", "mindmap_pdf", "provenance"]
    }
  }
  ```
- `/input/paper.md` (illustrative excerpt):
  ```markdown
  # Sparse Routing Transformers for Long-Context Retrieval

  ## 1. Introduction
  Dense self-attention scales quadratically with sequence length, causing out-of-memory failures beyond 32k tokens on 24 GB GPUs.

  ## 2. Method
  We introduce Block-Sparse Top-k Routing (BSTR), selecting k=4 key blocks per query block via learned centroid hashing.

  ## 3. Results
  On LongBench-QA (n=480), BSTR achieves 84.6% F1 compared to 83.9% for dense attention while reducing latency by 41.2% at 64k tokens.

  ## 4. Limitations
  Training stability degrades when k < 2, and performance on multi-hop code synthesis is not reported in this study.
  ```

## 2. Step-by-Step CLI Invocation

```bash
# Stage 1: Deterministic Source Intake & Locator Indexing
python3 /skills/weekly-skill/scripts/mindmap_source_intake.py \
  --input-dir /input \
  --case-json /input/case.json \
  --task-md /input/task.md \
  --out-index /app/work/mindmap_source_index.json \
  --out-brief /app/work/case_brief.json

# Stage 2a: Generate Provenance-Anchored Starter Scaffold
python3 /skills/weekly-skill/scripts/mindmap_compile_render.py \
  --scaffold \
  --source-index /app/work/mindmap_source_index.json \
  --case-brief /app/work/case_brief.json \
  --out-spec /app/work/mindmap_spec.json

# Stage 2b: After refining /app/work/mindmap_spec.json, compile multi-format mindmap + previews + early checkpoint
python3 /skills/weekly-skill/scripts/mindmap_compile_render.py \
  --spec /app/work/mindmap_spec.json \
  --source-index /app/work/mindmap_source_index.json \
  --case-brief /app/work/case_brief.json \
  --out-dir /app/output \
  --layout radial \
  --mermaid-style auto \
  --palette okabe_ito \
  --init-checkpoint /app/output/result.json

# Stage 3: Independent Strict Grounding, Visual & Contract Verification
python3 /skills/weekly-skill/scripts/mindmap_grounding_verify.py \
  --mindmap-dir /app/output \
  --source-index /app/work/mindmap_source_index.json \
  --case-json /input/case.json \
  --result-json /app/output/result.json \
  --out-report /app/work/verify_report.json \
  --update-result \
  --strict
```

## 3. Illustrative Refined `mindmap_spec.json` Snippet

```json
{
  "schema_version": "1.0",
  "title": "Sparse Routing Transformers Reading Map",
  "subtitle": "Single-paper structured map | Source: S1 (paper.md)",
  "archetype": "single_paper",
  "language": "en",
  "layout": "radial",
  "palette": "okabe_ito",
  "root": {
    "node_id": "N0",
    "label": "Block-Sparse Top-k Routing (BSTR)",
    "note": "Long-context attention method replacing dense quadratic attention",
    "category": "root",
    "epistemic_type": "summary",
    "source_refs": [{"source_id": "S1", "section_id": "S1:sec_02", "paragraph_id": "S1:p_001", "page": null, "quote": "Dense self-attention scales quadratically"}],
    "children": [
      {
        "node_id": "N1",
        "label": "Problem: OOM beyond 32k tokens",
        "category": "problem",
        "epistemic_type": "fact",
        "source_refs": [{"source_id": "S1", "section_id": "S1:sec_02", "paragraph_id": "S1:p_001", "page": null, "quote": "out-of-memory failures beyond 32k tokens on 24 GB GPUs"}],
        "children": []
      },
      {
        "node_id": "N2",
        "label": "Method: Top-k=4 Centroid Hashing",
        "category": "method",
        "epistemic_type": "fact",
        "source_refs": [{"source_id": "S1", "section_id": "S1:sec_03", "paragraph_id": "S1:p_002", "page": null, "quote": "selecting k=4 key blocks per query block via learned centroid hashing"}],
        "children": []
      },
      {
        "node_id": "N3",
        "label": "Results: 84.6% F1, -41.2% Latency",
        "note": "LongBench-QA (n=480) at 64k tokens vs 83.9% dense baseline",
        "category": "evidence",
        "epistemic_type": "fact",
        "source_refs": [{"source_id": "S1", "section_id": "S1:sec_04", "paragraph_id": "S1:p_003", "page": null, "quote": "BSTR achieves 84.6% F1 compared to 83.9% for dense attention while reducing latency by 41.2% at 64k tokens"}],
        "children": []
      },
      {
        "node_id": "N4",
        "label": "Limitations & Gaps",
        "category": "limitation",
        "epistemic_type": "summary",
        "source_refs": [{"source_id": "S1", "section_id": "S1:sec_05", "paragraph_id": "S1:p_004", "page": null, "quote": "Training stability degrades when k < 2"}],
        "children": [
          {
            "node_id": "N4_1",
            "label": "Multi-hop code synthesis [NOT_REPORTED]",
            "category": "limitation",
            "epistemic_type": "not_reported",
            "source_refs": [{"source_id": "S1", "section_id": "S1:sec_05", "paragraph_id": "S1:p_004", "page": null, "quote": "performance on multi-hop code synthesis is not reported"}],
            "children": []
          }
        ]
      }
    ]
  },
  "cross_links": [
    {
      "link_id": "CL1",
      "from_id": "N2",
      "to_id": "N3",
      "relation": "causes",
      "label": "cuts latency 41.2% at 64k",
      "epistemic_type": "fact",
      "source_refs": [{"source_id": "S1", "section_id": "S1:sec_04", "paragraph_id": "S1:p_003", "page": null, "quote": "reducing latency by 41.2% at 64k tokens"}]
    }
  ],
  "covered_sections": ["S1:sec_02", "S1:sec_03", "S1:sec_04", "S1:sec_05"],
  "omitted_sections": [],
  "uncertainties": [
    {"item": "Multi-hop code synthesis benchmark [NOT_REPORTED] in S1", "tag": "[NOT_REPORTED]", "source_ref": {"source_id": "S1", "paragraph_id": "S1:p_004"}}
  ]
}
```

## 4. Illustrative Outputs Produced Under `/app/output/`

1. **`mindmap.md`** (Markmap-compatible Markdown):
   ```markdown
   ---
   markmap:
     colorFreezeLevel: 2
     maxWidth: 280
   ---

   # Block-Sparse Top-k Routing (BSTR) `[summary · S1:p_001]`

   ## Problem: OOM beyond 32k tokens `[fact · S1:p_001]`
   ## Method: Top-k=4 Centroid Hashing `[fact · S1:p_002]`
   ## Results: 84.6% F1, -41.2% Latency `[fact · S1:p_003]`
   ## Limitations & Gaps `[summary · S1:p_004]`
   ### Multi-hop code synthesis [NOT_REPORTED] `[[NOT_REPORTED]]`
   ```
2. **`mindmap.mmd`** (Mermaid `flowchart LR` when cross-links are present, or `mindmap` when purely hierarchical):
   ```mermaid
   flowchart LR
     N0(["Block-Sparse Top-k Routing BSTR"])
     N2["Method: Top-k=4 Centroid Hashing"]
     N3["Results: 84.6% F1, -41.2% Latency"]
     N0 --> N2
     N0 --> N3
     N2 -. "causes: cuts latency 41.2% at 64k" .-> N3
   ```
3. **`mindmap.opml`**: Valid OPML 2.0 XML importable directly into XMind, MindNode, FreeMind, and OmniOutliner with `_note`, `epistemic`, and `source_ref` attributes preserved on every `<outline>`.
4. **`mindmap.svg`**: Clean editable layered vector SVG (`layer_edges`, `layer_cross_links`, `layer_nodes`, `branch_0..N`) using colorblind-safe Okabe-Ito colors with guaranteed 0 node-box overlaps and WCAG >= 4.5:1 text contrast.
5. **`mindmap.png` & `mindmap.pdf`**: Real rendered visual previews verified for PNG IHDR dimensions and PDF `%PDF-` / `%%EOF` structure.
6. **`/app/work/verify_report.json` & `/app/output/result.json`**: Verifier confirms `passed: true`, `error_count: 0`, `svg_overlap_count: 0`, `wcag_contrast_fail_count: 0`, `grounded_node_ratio: 1.0`, `quant_fabricated_count: 0`, and verbatim `case_id` + all `output_contract` fields.
