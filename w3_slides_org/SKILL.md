---
name: academic-presentation-organizer
description: >-
  Organize research papers and scientific materials into audience- and time-budget-calibrated
  academic presentations with Assertion-Evidence slide structure, strict slide-to-source evidence
  mapping, complementary speaker notes, anticipated Q&A backup slides, editable .pptx output
  (preserving master/layout templates or adapting starting decks), real rendered PDF/PNG previews,
  and independent grounding verification. Activate whenever organizing an academic talk, adapting
  a slide deck from a paper, or auditing slide pacing, evidence traceability, and export rendering.
---

# Academic Presentation Organizer (`academic-presentation-organizer`)

## 1. Mission, Scope & Hard Boundaries

This skill transforms existing research materials (papers, notes, tables, figures, templates, or starting decks) into a **deliverable, stage-ready, independently auditable academic presentation package**.

### In Scope
1. **Verifiable Talk Goal & Audience Calibration**: Convert presentation purpose (`group_meeting`, `conference_peers`, `thesis_committee`, `grant_reviewers`, `interdisciplinary_panel`) and time/slide constraints into explicit depth, jargon, pacing, and evidence-strength rules.
2. **Assertion-Evidence Narrative Structuring**: Organize a coherent `Problem -> Method -> Evidence -> Limitations/Takeaway` arc with an auditable **Kept vs Cut / Deferred to Backup** trade-off ledger instead of copying paper sections verbatim.
3. **Editable Deck Compilation (Template & Starting-Deck Preserving)**: Compile editable `.pptx` (preserving organizer-provided `.pptx`/`.potx` slide masters/layouts or surgically adapting a starting deck), editable Markdown storyboard + complementary speaker notes + transition cues, and a 4-category anticipated Q&A bank.
4. **Slide-to-Source Evidence Mapping & Render QA**: Anchor every slide claim, quantitative metric, figure/table/equation reference, and Q&A answer to exact `/input/` locators, render real PDF/PNG visual previews, audit font availability, and pass independent strict verification.

### Out of Scope (Explicit Boundaries)
- Does **not** replace deep literature review / paper reading synthesis, full academic manuscript writing, or raw scientific plotting/asset creation from raw lab measurements. It operates strictly on provided source materials and flags missing data or figures honestly rather than fabricating them.

---

## 2. Harbor Runtime Contract (Mandatory)

When executed inside the Harbor evaluator (installed at `/skills/weekly-skill`):
- **Inputs (Read-Only)**: Read actual files under `/input/` — `/input/case.json`, `/input/task.md`, raw paper PDFs/Markdown/TeX/DOCX/CSV/JSON, standalone figure images, and any provided `.pptx`/`.potx` master template or starting deck. **Never assume paper content, metrics, or domain from filenames or labels.**
- **Scratch Space**: Write all intermediate indices, blueprints, lint reports, extracted figures, and verification reports under `/app/work/`.
- **Final Deliverables**: Write all editable outputs, visual previews, and `/app/output/result.json` under `/app/output/`.
- **Output Contract Fidelity**: `/app/output/result.json` MUST preserve verbatim `case_id` and EVERY required key declared in `/input/case.json`'s `output_contract`, plus honest `status` (`"completed"` or `"partial"`), `sources`, `uncertainty`, and `change_records` / `render_and_version_record`.
- **Budget & Early Checkpointing**: Execution budget is **64 model requests / 900 seconds / 16384 tokens per turn**. Always write an honest early checkpoint to `/app/output/result.json` at the end of Stage 2 (`--init-checkpoint /app/output/result.json`) before polishing, then finalize after Stage 4 verification so a partial result is always safely on disk if time runs low.

---

## 3. Four-Stage Deterministic Workflow

### Stage 1 — Source Intake, OOXML Template/Deck Inspection & Font Audit
Run Script 1 immediately to parse `/input/case.json`, `/input/task.md`, actual paper files, embedded PDF figures, standalone images, `.pptx`/`.potx` slide masters/layouts/starting slides, and installed system fonts (`fc-list`):

```bash
python3 /skills/weekly-skill/scripts/talk_source_intake.py \
  --input-dir /input \
  --work-dir /app/work
```
*(Add `--render-pdf-pages` if the paper contains dense vector charts or complex equations that require visual inspection under `/app/work/pdf_pages/`.)*

**Inspect both generated files before designing slides**:
1. `/app/work/case_brief.json` — verify `case_id`, `required_output_keys`, `expected_output_files`, duration/slide constraints, `primary_template_path`, `primary_starting_deck_path`, and `environment` (`python_modules`, `cli_tools`, `recommended_cjk_font`, `recommended_latin_font`).
2. `/app/work/talk_index.json` — review `narrative_skeleton`, `figures` (check `image_status`: `verified_asset` vs `low_res_warning` vs `missing_image_asset`), `tables`, `equations`, `numbers_metrics`, `limitations_caveats`, `templates_and_decks` (exact layout names & `missing_fonts_in_env`), and `warnings_and_uncertainties`.

### Stage 2 — Calibrated Blueprint Design, Early Build & Checkpoint
Generate a time- and audience-calibrated starter blueprint, then **author/refine** `/app/work/deck_plan.json` directly from the verified source facts in `talk_index.json` and the actual source documents:

```bash
python3 /skills/weekly-skill/scripts/slide_plan_builder.py \
  --talk-index /app/work/talk_index.json \
  --case-brief /app/work/case_brief.json \
  --scaffold /app/work/deck_plan.json
```
*(Optional overrides if `/input/task.md` specifies explicit values not parsed automatically: `--preset 12min_conference --audience conference_peers --duration-sec 720 --min-slides 8 --max-slides 12`.)*

**Mandatory Agent Refinement of `/app/work/deck_plan.json`** (NEVER leave scaffold text unrefined!):
1. **Talk Goal & Audience**: Fill `meta.talk_goal` with a verifiable outcome and confirm `meta.audience_profile` matches the target listeners.
2. **Narrative Trade-off Ledger (`content_tradeoffs`)**: Document every major kept (`kept_main`), deferred (`deferred_backup`), and cut (`omitted`) item with audience/time rationale and exact `source_locator`.
3. **Assertion-Evidence Slide Design**: For every non-title main slide:
   - Write a single, concrete **assertion sentence** as `assertion_title` (never generic labels like `"Results"`, `"Method"`, `"实验结果"`).
   - Limit on-slide content to `<= 5` bullets and `<= 65` EN words / `<= 120` ZH chars (hard error above `95` EN / `170` ZH).
   - Attach a verified `visual_element` (`figure`, `table`, `equation`, or `metric_callout`) anchored to an exact `source_locator`. If a cited figure has no extractable image file, set `status: "placeholder_missing"` and disclose `[FIGURE_UNAVAILABLE_PLACEHOLDER]`.
   - Assign calibrated `evidence_strength` (`STRONG_DIRECT`, `MODERATE_CONDITIONAL`, `PRELIMINARY_EXPLORATORY`, `QUALITATIVE_OBSERVATION`, `EXTERNAL_CITED`, `CONTEXT_FRAMING`, or `NOT_REPORTED`).
   - Populate `evidence_refs` linking every quantitative claim and takeaway to exact `file:pX:LY` or `file:LY` locators.
   - Write **complementary oral `speaker_notes`** (explaining intuition, nuance, and transitions — NOT copy-pasting on-slide bullets!) paced to `allocated_seconds` (`~135 wpm` EN / `~220 chars/min` ZH).
4. **Limitations & 4-Category Q&A Bank**: Include explicit paper limitations/boundaries on main slides (if reported in source) AND populate `qa_bank` across `mechanism`, `data_statistics`, `baselines_controls`, and `limitations_scope` with linked slide IDs (`Sxx`, `Bxx`) and grounded `source_locators`.
5. **Exact Time-Budget Sum**: Ensure `sum(allocated_seconds for main slides) <= time_budget_sec` (backup slides carry `allocated_seconds: 0`).

Compile editable deliverables, render visual previews, and persist the **Stage-2 early checkpoint**:

```bash
python3 /skills/weekly-skill/scripts/slide_plan_builder.py \
  --talk-index /app/work/talk_index.json \
  --case-brief /app/work/case_brief.json \
  --plan /app/work/deck_plan.json \
  --output-dir /app/output \
  --render-previews \
  --init-checkpoint /app/output/result.json
```
*(Pass `--template /input/<tpl>.pptx`, `--starting-deck /input/<draft>.pptx`, or `--pptx-out /app/output/<required_name>.pptx` whenever `case.json`/`task.md` specifies an explicit template, starting deck, or custom output filename.)*

### Stage 3 — Visual Preview, Lint & Template/Font QA
Inspect `/app/work/plan_lint_report.json`, `/app/work/render_audit.json`, and the rendered previews (`/app/output/slide_previews.pdf`, `/app/output/slide_previews.png`, `/app/output/previews/slide_preview-*.png`):
- Resolve every lint error (`TIME_BUDGET_OVERRUN`, `WALL_OF_TEXT`, `TOO_MANY_BULLETS`, `GENERIC_TOPIC_TITLE`, `MISSING_SPEAKER_NOTES`, `SLIDE_COUNT_VIOLATION`, `MISSING_ARC_STAGE`).
- Check `render_audit.json` for `blank_pages`, `missing_template_fonts_in_env`, or LibreOffice fallback notices.
- If `case.json` requires additional custom filenames under `/app/output/`, verify they are written and referenced in `result.json`.
- Re-run Script 2 after any fix to `deck_plan.json`.

### Stage 4 — Independent Strict Grounding & Contract Verification
Run Script 3 with `--strict --finalize-result` to independently verify EVERY number, visual reference, source locator, pacing sum, cognitive-load bound, limitation disclosure, `.pptx` structure, preview file, `case_id`, and `output_contract` key:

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

If Script 3 exits non-zero, fix the exact reported defects in `/app/work/deck_plan.json`, re-run Script 2, and re-run Script 3 until `[PASS]` with `errors=0`.

---

## 4. Honesty Markers & Exception Handling Matrix

Never fabricate metrics, figures, statistical tests, or software capabilities. Use canonical tokens from `/skills/weekly-skill/resources/talk_presets_rubric.json`:

| Failure / Boundary Condition | Detection Signal | Required Handling |
|---|---|---|
| **Missing source figure asset** (`论文缺图`) | `talk_index.figures[].image_status == "missing_image_asset"` | Keep figure reference only if text describes it; insert framed box marked `[FIGURE_UNAVAILABLE_PLACEHOLDER]` with source locator; log in `uncertainty`. |
| **Low-resolution figure** (`图表分辨率不足`) | `width < 300px` or `height < 200px` (`[LOW_RES_FIGURE]`) | Flag `[LOW_RES_FIGURE]` in slide visual metadata & `uncertainty`; do not upscale blindly without disclosure; prefer native editable table if tabular. |
| **Garbled formula / CID / PUA glyphs** (`公式或符号丢失`) | `talk_index.documents[].garble_locators` non-empty | Mark `[FORMULA_CHECK_REQUIRED]`; render PDF page (`--render-pdf-pages`) to visually verify symbols or state equation qualitatively rather than copying broken glyphs. |
| **Template / content conflict or `.potx`** (`模板与内容冲突`) | Small placeholder box or `.potx` archive | Script 2 patches `.potx` XML automatically, preserves master/layouts, respects placeholder geometry, and logs any layout adjustment in `change_records`. |
| **Missing fonts in runtime container** (`字体缺失`) | `templates_and_decks[].missing_fonts_in_env` non-empty | Select verified system font from `fc-list` (`recommended_cjk_font` / `recommended_latin_font`), tag `[FONT_SUBSTITUTED]`, and log exact substitution in `render_audit.json`. |
| **LibreOffice / `python-pptx` unavailable or export fails** (`导出失败`) | Missing binary/library or non-zero exit | Script 2 degrades cleanly (`python-pptx` -> pure-Python OOXML `.pptx`; `soffice+pdftoppm` -> `matplotlib` PDF/PNG -> HTML preview) and records exact fallback backend in `render_audit.json` & `uncertainty`. |
| **Source omits requested metric / statistical test** | Value absent from `talk_index.json` | Explicitly write `[NOT_REPORTED]` in slide, Q&A boundary note, and `uncertainty`. Never extrapolate or invent baselines/p-values. |
| **Approaching 64-req / 900s budget** (`超时`) | High step count or elapsed runtime | Ensure Stage-2 checkpoint `/app/output/result.json` + editable artifacts are written, run Script 3 without `--strict` to record verified state, set `status: "partial"`, and disclose incomplete items honestly. |

---

## 5. Verification Checklist Before Finishing
- [ ] `talk_source_intake.py` parsed all actual `/input/` files (including `.pdf` and any `.pptx`/`.potx` template or starting deck).
- [ ] Every main content slide uses an Assertion-Evidence title, stays within cognitive-load bounds, and has complementary speaker notes.
- [ ] `sum(allocated_seconds for main slides) <= time_budget_sec * 1.05` and slide count satisfies case constraints.
- [ ] `content_tradeoffs` (Kept vs Cut) and 4-category `qa_bank` are grounded and linked to valid slide IDs.
- [ ] Editable deliverables (`/app/output/presentation.pptx`, `/app/output/slide_outline.md`, `/app/output/slide_evidence_map.json`) and real rendered visual previews (`/app/output/slide_previews.pdf` and/or `.png`) exist and are non-empty.
- [ ] `slides_grounding_verify.py --strict --finalize-result` exited `0` (`[PASS]`), confirming verbatim `case_id`, all `output_contract` keys, zero fabricated numbers, zero broken locators, and honest `uncertainty` / `change_records`.
