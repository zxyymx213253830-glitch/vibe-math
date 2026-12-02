# Academic Mindmap Spec Blueprint & Review Checklist

Use this template when authoring `/app/work/mindmap_spec.json` between Stage 1 (`mindmap_source_intake.py`) and Stage 2 (`mindmap_compile_render.py`).

## 1. Declarative `mindmap_spec.json` Schema

```json
{
  "schema_version": "1.0",
  "title": "Concise Mindmap Title (<= 80 chars)",
  "subtitle": "Scope, target audience, and source summary",
  "archetype": "single_paper",
  "language": "en",
  "layout": "radial",
  "palette": "okabe_ito",
  "root": {
    "node_id": "N0",
    "label": "Short Core Topic (<= 12 words)",
    "note": "One-sentence scope definition",
    "category": "root",
    "epistemic_type": "summary",
    "source_refs": [
      {
        "source_id": "S1",
        "section_id": "S1:sec_01",
        "paragraph_id": "S1:p_001",
        "page": 1,
        "quote": "exact short verbatim snippet from S1:p_001"
      }
    ],
    "children": [
      {
        "node_id": "N1",
        "label": "Main Branch Label",
        "note": "Optional concise clarification",
        "category": "method",
        "epistemic_type": "summary",
        "source_refs": [
          {
            "source_id": "S1",
            "section_id": "S1:sec_03",
            "paragraph_id": "S1:p_008",
            "page": 3,
            "quote": "exact short verbatim snippet"
          }
        ],
        "children": [
          {
            "node_id": "N1_1",
            "label": "Specific Finding: 94.2% F1 (+3.1%)",
            "note": "Exact benchmark context if needed",
            "category": "evidence",
            "epistemic_type": "fact",
            "source_refs": [
              {
                "source_id": "S1",
                "section_id": "S1:sec_04",
                "paragraph_id": "S1:p_012",
                "page": 5,
                "quote": "achieves 94.2% F1, outperforming the baseline by 3.1%"
              }
            ],
            "children": []
          }
        ]
      }
    ]
  },
  "cross_links": [
    {
      "link_id": "CL1",
      "from_id": "N1_1",
      "to_id": "N2_1",
      "relation": "causes",
      "label": "cuts inference latency 42%",
      "epistemic_type": "fact",
      "source_refs": [
        {
          "source_id": "S1",
          "section_id": "S1:sec_04",
          "paragraph_id": "S1:p_013",
          "page": 5,
          "quote": "pruning reduces inference latency by 42%"
        }
      ]
    }
  ],
  "covered_sections": ["S1:sec_01", "S1:sec_03", "S1:sec_04"],
  "omitted_sections": [
    {"section_id": "S1:sec_09", "reason": "Bibliography / acknowledgements outside map scope"}
  ],
  "uncertainties": [
    {
      "item": "Hyperparameter sensitivity on out-of-domain datasets [NOT_REPORTED] in S1",
      "tag": "[NOT_REPORTED]",
      "source_ref": {"source_id": "S1", "section_id": "S1:sec_05"}
    }
  ]
}
```

## 2. Node Authoring Rules (Anti-Patterns vs Best Practices)

| Dimension | Anti-Pattern (REJECT) | Best Practice (PASS) |
|---|---|---|
| Label length | Pasting a 40-word prose paragraph into a node box | Crisp 4–14 EN words or 6–24 ZH chars; put extra context in `note` |
| Sibling granularity | Mixing a whole section ("Methodology") next to a tiny detail ("lr=1e-4") at Depth 1 | Keep Depth 1 at uniform macro themes, Depth 2 at sub-components, Depth 3 at evidence/metrics |
| Epistemic honesty | Presenting an inferred implication as a proven fact | Tag every node & cross-link as `fact`, `summary`, `inference`, `not_reported`, or `conflict` |
| Missing info | Guessing or filling unstated baselines/hyperparameters | Create an explicit `[NOT_REPORTED]` node or uncertainty entry |
| Cross-links | Creating tree cycles or adding speculative links without source evidence | Keep tree strictly acyclic; put cross-branch relations in `cross_links[]` with exact `source_refs` |
| Numbers & quotes | Rounding/altering metrics or paraphrasing inside `quote` | Copy exact numbers from the cited paragraph; keep `quote` strictly verbatim |

## 3. Pre-Submission Self-Audit Checklist

- [ ] Every substantive section in `case_brief.json` (`methods`, `experiments`, `results`, `limitations`, `conclusion`, `tasks_milestones`, `decisions`) is either cited by >= 1 node or explicitly justified in `omitted_sections`.
- [ ] Every node has a unique `node_id`, concise scannable `label`, valid `epistemic_type`, and verifiable `source_refs` (unless explicitly `not_reported`).
- [ ] Every quantitative number in `label`/`note`/`cross_links` matches the cited source paragraph.
- [ ] Unreadable pages, unsupported input files, and source contradictions flagged in `case_brief.json` are surfaced honestly in `uncertainties` (and `[CONFLICT]` / `[UNREADABLE]` nodes where relevant).
- [ ] `mindmap_compile_render.py` produced all 7 files (`mindmap.json`, `mindmap.md`, `mindmap.mmd`, `mindmap.opml`, `mindmap.svg`, `mindmap.png`, `mindmap.pdf`) with `overlap_count == 0`.
- [ ] `mindmap_grounding_verify.py --strict --update-result` exited with code `0` (`passed: true`, `error_count: 0`).
