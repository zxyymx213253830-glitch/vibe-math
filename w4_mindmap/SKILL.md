---
name: academic-mindmap-provenance-builder
description: >-
  Deterministic, provenance-anchored academic mindmap authoring, multi-format compilation,
  zero-overlap visual rendering, and strict grounding verification for scientific papers,
  literature surveys, experimental designs, project roadmaps, meeting decisions, and
  concept taxonomies. Produces editable Markmap Markdown, Mermaid, OPML 2.0, canonical JSON,
  layered vector SVG, plus real rendered PNG/PDF previews and verified Harbor result.json.
---

# Academic Mindmap Provenance Builder (`w4_mindmap`)

## 1. Purpose & Core Scientific Discipline

This skill turns raw scientific source materials (single papers, multi-paper surveys, experimental protocols, project plans, meeting minutes, or domain texts) into **editable, publication-grade, strictly grounded mindmaps** that simultaneously satisfy five core criteria:

1. **Accurate Extraction (抓得准)**: Capture core concepts, research questions, methods, quantitative findings, conclusions, tasks, decisions, and risks — never boilerplate or decorative phrases.
2. **Clear Hierarchy (理得清)**: Maintain a balanced 3–4 level acyclic tree with consistent sibling granularity, concise scannable node labels (`<= 25` EN words / `<= 45` ZH chars — never pasted prose walls), and zero duplicate or buried key concepts.
3. **Accurate Relations (连得对)**: Separate hierarchical parent-child branches from typed cross-branch relations (`supports`, `causes`, `depends_on`, `contrasts_with`, `precedes`, `cites`, `conflicts_with`, `mitigates`, `refines`, `extends`, `part_of`), forbidding unsupported links.
4. **Traceable Provenance & Epistemic Clarity (证据可追溯)**: Anchor every substantive node and cross-link to exact source locators (`source_id`, `section_id`, `paragraph_id`, `page`, verbatim `quote`) and explicitly distinguish `fact`, `summary`, `inference`, `not_reported` (`[NOT_REPORTED]` / `[UNREADABLE]`), and `conflict` (`[CONFLICT]`).
5. **Editable & Inspectable Deliverables (实际有用)**: Deliver true editable sources (`mindmap.json`, `mindmap.md`, `mindmap.mmd`, `mindmap.opml`, layered `mindmap.svg`) **plus real rendered `mindmap.png` and `mindmap.pdf` previews** with guaranteed zero node-box overlaps, zero canvas clipping, and WCAG AA (>= 4.5:1) colorblind-safe contrast.

## 2. Harbor Runtime Contract (Mandatory)

- **Installed skill root**: `/skills/weekly-skill` (scripts live under `/skills/weekly-skill/scripts/`, reusable templates/presets under `/skills/weekly-skill/resources/`).
- **Inputs**: Always read the actual files under `/input/` — `/input/case.json`, `/input/task.md`, and every actual source document (`.pdf`, `.md`, `.txt`, `.tex`, `.xml`/JATS, `.html`, `.docx`, `.json`, `.csv`). **Never assume content from filenames or domain labels; never fabricate missing data or software state.**
- **Scratch workspace**: Place all intermediate artifacts (`mindmap_source_index.json`, `case_brief.json`, `mindmap_spec.json`, `verify_report.json`) under `/app/work/`.
- **Final deliverables under `/app/output/`**:
  - `/app/output/mindmap.json` — canonical provenance-rich tree + cross-links + layout coordinates
  - `/app/output/mindmap.md` — clean Markmap-compatible hierarchical Markdown outline + provenance/uncertainty appendix
  - `/app/output/mindmap.mmd` — valid Mermaid syntax (`mindmap` or `flowchart LR` with dashed cross-links)
  - `/app/output/mindmap.opml` — valid OPML 2.0 XML importable into XMind, MindNode, FreeMind, OmniOutliner
  - `/app/output/mindmap.svg` — clean editable layered vector SVG (`layer_edges`, `layer_cross_links`, `layer_nodes`, `branch_0..N`)
  - `/app/output/mindmap.png` & `/app/output/mindmap.pdf` — real rendered previews for visual inspection
  - `/app/output/result.json` — must preserve verbatim `case_id` and ALL `output_contract` required fields from `/input/case.json`, plus honest `status`, `sources`, `uncertainty`, `change_records`, `artifacts`, and `verification`.
- **Budget Discipline (64 requests / 900s / 16384 tokens per response)**:
  - Use `case_brief.json` first instead of dumping entire raw PDFs into context.
  - Write an honest early checkpoint (`/app/output/result.json`) immediately during Stage 3 (`--init-checkpoint`) so valid deliverables exist on disk even if time runs short, then refine and upgrade via Stage 4 strict verification.
  - Never invent benchmark scores or alter ground-truth source facts.

## 3. Executable 4-Stage Workflow

### Stage 1 — Deterministic Source Intake & Locator Indexing

Run Script 1 to inspect `/input/case.json`, `/input/task.md`, and all actual source files with multi-backend PDF/DOCX/LaTeX/XML/CSV/JSON fallbacks and readability/conflict detection:

```bash
python3 /skills/weekly-skill/scripts/mindmap_source_intake.py \
  --input-dir /input \
  --case-json /input/case.json \
  --task-md /input/task.md \
  --out-index /app/work/mindmap_source_index.json \
  --out-brief /app/work/case_brief.json
```

Read `/app/work/case_brief.json` first (compact outline, `required_contract_fields`, `constraints`, `detected_language`, `recommended_archetype`, `recommended_layout`, `key_metrics_preview`, `relation_cues_preview`, `potential_conflicts`, `readability_warnings`). Consult `/app/work/mindmap_source_index.json` paragraphs by `section_id` / `paragraph_id` when extracting exact quotes and metrics.

### Stage 2 — Provenance-Anchored Scaffolding & Semantic Authoring

Generate a starter scaffold pre-populated with exact locators from the source index:

```bash
python3 /skills/weekly-skill/scripts/mindmap_compile_render.py \
  --scaffold \
  --source-index /app/work/mindmap_source_index.json \
  --case-brief /app/work/case_brief.json \
  --out-spec /app/work/mindmap_spec.json
```

Consult `/skills/weekly-skill/resources/mindmap_presets_rubric.json` and `/skills/weekly-skill/resources/mindmap_spec_template.md`, then refine `/app/work/mindmap_spec.json`:
- Match the task's language (`en`, `zh`, or `bilingual`), audience, archetype, and `case.json` constraints (`max_depth`, `max_nodes`, `required_branches`, `focus_topics`).
- Ensure every major substantive section (`methods`, `experiments`, `results`, `limitations`, `conclusion`, `tasks_milestones`, `decisions`) is represented by >= 1 citing node OR explicitly justified in `omitted_sections`.
- Keep node `label` crisp and scannable (`<= 16` EN words / `<= 28` ZH chars target; hard limit `<= 25` EN words / `<= 45` ZH chars). Put secondary detail in `note` and exact source text in `source_refs[].quote`.
- Tag every node and cross-link with an honest `epistemic_type` (`fact`, `summary`, `inference`, `not_reported`, `conflict`).
- Add grounded `cross_links` (`supports`, `causes`, `depends_on`, `contrasts_with`, `precedes`, `cites`, `conflicts_with`, `mitigates`) ONLY where directly justified by cited passages.
- Surface all missing expected details, unreadable/scanned pages, unsupported inputs, and cross-source divergences explicitly in `uncertainties` and `[NOT_REPORTED]` / `[UNREADABLE]` / `[CONFLICT]` nodes.

### Stage 3 — Deterministic Compile, Multi-Format Export, Preview Render & Early Checkpoint

Compile `/app/work/mindmap_spec.json` into all 5 editable formats + real PNG/PDF previews AND write the Stage-2/3 early checkpoint to `/app/output/result.json`:

```bash
python3 /skills/weekly-skill/scripts/mindmap_compile_render.py \
  --spec /app/work/mindmap_spec.json \
  --source-index /app/work/mindmap_source_index.json \
  --case-brief /app/work/case_brief.json \
  --out-dir /app/output \
  --layout auto \
  --mermaid-style auto \
  --palette okabe_ito \
  --init-checkpoint /app/output/result.json
```

Layout & Mermaid options:
- `--layout radial` (balanced left/right mindmap — ideal for single papers & concept maps) or `--layout lr` (left-to-right orthogonal tree — ideal for multi-document surveys, experimental protocols, project plans, dense CJK hierarchies).
- `--mermaid-style mindmap` (classic Mermaid `mindmap` hierarchy) or `--mermaid-style flowchart` (`flowchart LR` natively rendering dashed labeled cross-links) or `auto` (`flowchart` when `cross_links` are present, `mindmap` otherwise).
- `--palette okabe_ito` (default) or `--palette tol_muted` (both colorblind-safe and WCAG >= 4.5:1 compliant).

If `/input/case.json` defines domain-specific custom `output_contract` fields beyond the file paths/provenance map (for example, an executive summary or custom rubric field), update those fields in `/app/output/result.json` using strictly grounded facts from `mindmap_source_index.json` before Stage 4.

### Stage 4 — Independent Strict Grounding, Visual & Contract Verification

Run Script 3 in strict mode and update `/app/output/result.json` with verified status and audit metrics:

```bash
python3 /skills/weekly-skill/scripts/mindmap_grounding_verify.py \
  --mindmap-dir /app/output \
  --source-index /app/work/mindmap_source_index.json \
  --case-json /input/case.json \
  --result-json /app/output/result.json \
  --out-report /app/work/verify_report.json \
  --update-result \
  --strict
```

Inspect `/app/work/verify_report.json`:
- If `passed: false` (exit code `1`), fix EVERY reported `ERROR` in `/app/work/mindmap_spec.json` or `/app/output/result.json` (e.g., `quote_mismatch`, `fabricated_or_ungrounded_metric`, `bloated_node_label`, `dropped_major_section`, `orphan_cross_link`, `svg_box_overlap`, `missing_output_contract_field`), then re-run Stage 3 and Stage 4 until `passed: true` and `error_count == 0`.
- Visually inspect `/app/output/mindmap.png` if vision tools are available, or confirm `svg_overlap_count == 0`, `svg_clipping_count == 0`, `wcag_contrast_fail_count == 0`, `png_preview_valid == true`, and `pdf_preview_valid == true` in `verify_report.json`.

## 4. Exception, Boundary & Uncertainty Protocol

| Condition | Detection Signal | Mandatory Action |
|---|---|---|
| Scanned / encrypted / garbled PDF or unsupported binary file | `readability_warnings` or `unreadable_or_unsupported` in `case_brief.json` | Never guess hidden text; tag affected parts `[UNREADABLE]`, record exact file/page in `uncertainties`, and build the mindmap strictly from readable passages. |
| Missing source material or expected rubric aspect absent in text | Task requests a branch (e.g. Limitations/Budget) absent from sources | Include an explicit node with `epistemic_type: "not_reported"` and `[NOT_REPORTED]` label/note, plus an `uncertainties` entry. |
| Self-contradictory or cross-source conflicting values/claims | `potential_conflicts` in `case_brief.json` or manual reading | Preserve BOTH values/claims with their respective `source_refs`, tag `epistemic_type: "conflict"` (`[CONFLICT]`), and link them via a `conflicts_with` cross-link. |
| Node explosion / overly long prose sources | Source > 20 sections or draft > `max_nodes` (default 65–80) | Group low-level details into balanced 3–4 level summary branches (`epistemic_type: "summary"`), retain key metrics on leaves, and document excluded minor sections in `omitted_sections`. |
| Missing optional SVG/PDF renderers (`cairosvg`, `rsvg-convert`, `inkscape`) | Handled automatically by Script 2 | Script 2 cascades to built-in `matplotlib` renderer (with auto CJK font discovery) and finally pure-Python PNG/PDF fallback, logging the actual backend honestly in `preview_render_backend`. |
| Tight request/time budget approaching limit | After Stage 3 checkpoint exists | Do not abandon outputs; ensure `/app/output/result.json` holds honest `"status": "partial"` (or `"complete"` once verified), explicit limits in `uncertainty`, and all generated editable/preview artifacts. |
