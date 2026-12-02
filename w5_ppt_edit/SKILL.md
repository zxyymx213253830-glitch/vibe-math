---
name: academic-ppt-generate-and-edit
description: >-
  Generate and surgically edit evidence-grounded, template-faithful academic PowerPoint
  (.pptx) decks from research papers, datasets, figures, templates, and existing starting
  decks. Produces editable .pptx, slide-by-slide OOXML diff ledgers (in edit mode),
  page-level evidence maps, real rendered PDF/PNG slide previews, and automated OOXML
  layout, preservation, and anti-hallucination verification.
---

# Academic PPT Generation & Surgical Editing Skill

## 1. Mission, Scope & Non-Goals

Transform fixed research materials (PDF/Markdown/TeX papers, CSV/TSV/JSON data tables, figures, templates, and optional starting `.pptx` decks) into **editable, evidence-grounded, visually verified academic presentations** for group meetings, proposals/midterms, thesis defenses, conference talks, or grant reviews.

### Dual Operating Modes
- **Mode A — Generate (from scratch or organizer template)**: Plans an assertion-evidence narrative arc (problem -> method -> results -> ablation/analysis -> limitations -> takeaways), binds native tables, aspect-preserved original figures, and data-grounded charts, inherits organizer slide masters/themes/canvas when a template `.pptx`/`.potx` is supplied, and renders real PDF + per-slide PNG previews.
- **Mode B — Surgical Edit (existing `.pptx` deck)**: When `/input/` supplies an existing `.pptx` deck with revision instructions, new numbers, or audience adaptation requirements, applies declarative OOXML XML patches (`update_title`, `update_text`, `replace_table_cell`, `update_notes`, `fix_font_or_overflow`, `insert_figure`, `add_slide`, `delete_slide`, `reorder_slides`) while preserving **untouched slides, protected slides, slide masters, slide layouts, themes, logos, and footers bit-for-bit**, emitting an exact slide-by-slide `deck_diff.json` & `deck_diff.md` with rollback reference.

### Explicit Non-Goals (Out of Scope)
- Does **not** conduct open-ended literature reviews or paper reading beyond `/input/` materials.
- Does **not** invent new scientific visualization algorithms or redraw raster figures without raw data.
- Does **not** perform generic manuscript prose polishing or build standalone slide-editing desktop software.

---

## 2. Harbor Runtime Contract & Budget Discipline (Mandatory)

1. **Read Actual Inputs**: Always inspect real files in `/input/case.json`, `/input/task.md`, and every material file under `/input/`. Never guess metrics, citations, or slide structure from filenames or domain labels.
2. **Workspace & Output Paths**:
   - Skill installation path: `/skills/weekly-skill/` (scripts in `/skills/weekly-skill/scripts/`, reusable schemas/rubrics in `/skills/weekly-skill/resources/`).
   - Scratch & intermediate work: `/app/work/` (`deck_inventory.json`, `case_brief.json`, `deck_spec.json` or `edit_patch.json`, `charts/`, `verify_report.json`).
   - Final deliverables under `/app/output/`:
     - `/app/output/presentation.pptx` (editable OOXML presentation)
     - `/app/output/presentation.pdf` (rendered PDF export)
     - `/app/output/slide_previews/slide_01.png`, ... (rendered per-slide PNG previews for visual inspection)
     - `/app/output/slide_evidence_map.json` (page-level source & locator provenance)
     - `/app/output/deck_diff.json` and `/app/output/deck_diff.md` (mandatory in Mode B Surgical Edit)
     - `/app/output/result.json` (verbatim `case_id`, **every** `output_contract` field from `/input/case.json`, plus honest `status`, `sources`, `uncertainty`, and `change_records`).
3. **Execution Budget (64 requests / 900 seconds / 16384 tokens per response)**:
   - **Stage 1 (Intake, calls 1–3)**: Run Script 1 to index all `/input/` materials, existing `.pptx` XML shapes/tables/defects, and numeric tokens. Read `case_brief.json`, `case.json`, `task.md`, and required source excerpts.
   - **Stage 2 (Early Checkpoint, calls 4–12)**: Produce your first complete, grounded `deck_spec.json` (Mode A) or `edit_patch.json` (Mode B), compile `.pptx` + previews with `--init-checkpoint /app/output/result.json`, so an honest, valid, contract-compliant deliverable is saved on disk early!
   - **Stage 3 (Verify & Visual Polish, calls 13–28)**: Run Script 3 verifier + visually inspect rendered PNGs (`slide_previews/slide_NN.png`), resolve any layout/font/grounding/diff errors, finalize `/app/output/result.json`, and re-run Script 3 until `PASS` (`error_count == 0`).
4. **Honesty & Uncertainty Tagging** (never fabricate data or software state):
   - `[NOT_REPORTED]`: metric/detail absent from all `/input/` files.
   - `[UNREADABLE]`: corrupted PDF page, scanned image, or unreadable table cell.
   - `[BITMAP_SOURCE_ONLY]`: raster figure lacks raw numeric table; embedded directly without fabricated redraw.
   - `[UNVERIFIED]`: claim not independently cross-checked against `/input/`.
   - `[TEMPLATE_FALLBACK]`: requested template slot or font unavailable; fallback applied and logged.
   - `[RENDER_FALLBACK]`: LibreOffice/pdftoppm unavailable; rendered via OOXML-XML matplotlib or stdlib wireframe fallback and logged honestly.

---

## 3. End-to-End Deterministic Workflow

### Stage 1: Intake, OOXML Inspection & Mode Selection
Run Script 1 immediately on `/input`:

```bash
python3 /skills/weekly-skill/scripts/deck_intake_inspector.py \
  --input-dir /input \
  --work-dir /app/work
```

Inspect `/app/work/case_brief.json` (and `/app/work/deck_inventory.json` as needed):
- Check `constraints.case_id`, `constraints.output_contract`, target audience, duration, and slide count limit.
- Check `recommended_mode.mode`:
  - **`edit`** if `/input/` supplies an existing content `.pptx` deck to revise, update, or adapt.
  - **`generate`** if `/input/` supplies papers/tables/figures (with or without a blank `.pptx`/`.potx` template).
- In **Mode B**, note every existing slide's `slide_index`, `title`, `shape_ids`, `tables`, `speaker_notes`, and `top_defects` (`tiny_body_font`, `shape_overlap`, `wall_of_text`, `canvas_clipping`).

---

### Stage 2A: Mode A — Generate Academic Presentation (`--mode generate`)

1. **(Optional Fast Scaffold)** Generate a grounded starter spec from `/app/work/deck_inventory.json`:
   ```bash
   python3 /skills/weekly-skill/scripts/pptx_build_and_edit.py \
     --mode generate \
     --scaffold \
     --inventory /app/work/deck_inventory.json \
     --spec /app/work/deck_spec.json
   ```
2. **Author `/app/work/deck_spec.json`** following `/skills/weekly-skill/resources/deck_edit_patch_schema.json`:
   - Enforce **assertion-evidence titles** (each headline states the quantitative takeaway, e.g., *"Adaptive Pruning Cuts Latency by 41.2% at Iso-Accuracy"* rather than *"Results"*).
   - Keep body density concise (`<= 6` bullets, `<= 120` equivalent words / `<= 200` CJK chars per slide; NEVER paste whole paper abstracts or paragraphs into a slide).
   - For **original raster figures**: use `"layout": "figure_and_bullets"` with `"handling_mode": "original_embed"` pointing to the actual `/input/` image path (never fabricate curves; tag `[BITMAP_SOURCE_ONLY]` when raw CSV is absent).
   - For **raw CSV/JSON numerical series**: use `"layout": "table"` (native editable OOXML table) or `"layout": "chart_and_bullets"` (data-grounded chart with exact source values).
   - Populate `speaker_notes` and `evidence_refs` (`source_file`, `locator`, `claim_or_value`) on **every slide**.
3. **Compile Editable `.pptx`, Render PDF/PNG Previews & Save Early Checkpoint**:
   ```bash
   python3 /skills/weekly-skill/scripts/pptx_build_and_edit.py \
     --mode generate \
     --spec /app/work/deck_spec.json \
     --inventory /app/work/deck_inventory.json \
     --output-dir /app/output \
     --work-dir /app/work \
     --init-checkpoint /app/output/result.json
   ```
   - If `/input/` provides an organizer template, pass `--template /input/<template.pptx>`.
   - To force the zero-dependency pure-Python OOXML backend explicitly, pass `--stdlib-ooxml` (or `--backend stdlib-ooxml`). `--backend auto` uses `python-pptx` when installed and falls back seamlessly to `stdlib-ooxml`.

---

### Stage 2B: Mode B — Surgical Existing-Deck Editing (`--mode edit`)

1. **Author `/app/work/edit_patch.json`** following `/skills/weekly-skill/resources/deck_edit_patch_schema.json`:
   - List all slides that must NOT be altered in `"protected_slides": [1, 2, ...]`. The surgical engine enforces a hard guardrail (`PROTECTED_SLIDE_VIOLATION`) against editing them and preserves ALL untouched slides **byte-for-byte** (`xml_sha256` identical).
   - Express each requested revision as a minimal atomic operation with `"reason"` and `"evidence_ref"`:
     - `update_title`: refine a slide title while preserving font/color/size styling.
     - `update_text`: target by `shape_id`, `shape_name`, or `match_text`; supports `replace_from`/`replace_to`, `bullets`, or `new_text`.
     - `replace_table_cell`: surgically update `(table_index, row, col)` with optional `expected_old_value` guard while keeping cell shading/borders/alignment intact.
     - `update_notes`: replace (`new_notes`) or extend (`append_notes`) speaker notes (creating a valid `notesSlide` part automatically if absent).
     - `fix_font_or_overflow`: raise tiny text runs to `>= 14pt`, optionally normalize font family, and attach `<a:normAutofit/>`.
     - `insert_figure`: embed an `/input/` image aspect-fitted into an open region with caption.
     - `add_slide`: insert a new grounded slide inheriting `clone_layout_from_slide`'s master/layout relationship so theme, logo, and footer stay intact.
     - `delete_slide` / `reorder_slides`: remove or resequence slides without altering remaining slide XML bytes.
2. **Apply Surgical Patch, Emit Diff Ledger, Render Previews & Save Early Checkpoint**:
   ```bash
   python3 /skills/weekly-skill/scripts/pptx_build_and_edit.py \
     --mode edit \
     --base-pptx /input/<existing.pptx> \
     --patch /app/work/edit_patch.json \
     --inventory /app/work/deck_inventory.json \
     --output-dir /app/output \
     --work-dir /app/work \
     --init-checkpoint /app/output/result.json
   ```
   - Produces `/app/output/presentation.pptx`, `/app/output/deck_diff.json`, `/app/output/deck_diff.md`, `/app/output/slide_evidence_map.json`, `/app/output/presentation.pdf`, `/app/output/slide_previews/slide_NN.png`, and `/app/output/result.json`.

---

### Stage 3: Independent Verification & Visual Inspection

Run Script 3 to audit OOXML validity, geometry/typography, rendered PNG/PDF previews, surgical preservation + patch effects (in Mode B), source numeric grounding, and `result.json` contract compliance:

```bash
# Mode A verification
python3 /skills/weekly-skill/scripts/pptx_edit_grounding_verify.py \
  --pptx /app/output/presentation.pptx \
  --inventory /app/work/deck_inventory.json \
  --result-json /app/output/result.json \
  --case-json /input/case.json \
  --mode generate \
  --report-out /app/work/verify_report.json

# Mode B verification (includes bit-exact untouched-slide & patch-effect audit)
python3 /skills/weekly-skill/scripts/pptx_edit_grounding_verify.py \
  --pptx /app/output/presentation.pptx \
  --inventory /app/work/deck_inventory.json \
  --result-json /app/output/result.json \
  --case-json /input/case.json \
  --mode edit \
  --base-pptx /input/<existing.pptx> \
  --patch /app/work/edit_patch.json \
  --diff-json /app/output/deck_diff.json \
  --report-out /app/work/verify_report.json
```

**Mandatory Visual Check**:
- Inspect rendered PNG previews in `/app/output/slide_previews/slide_NN.png` to confirm titles do not clip, tables are readable, figures are undistorted, and margins look balanced.
- If Script 3 returns exit code `1` (`status: FAIL`), fix every reported error (`SHAPE_OVERLAP`, `CANVAS_CLIPPING`, `TINY_BODY_FONT`, `WALL_OF_TEXT`, `UNGROUNDED_NUMERIC_CLAIM`, `COLLATERAL_SLIDE_CORRUPTION`, `PATCH_OP_NOT_REFLECTED`, `MISSING_SLIDE_PNG`, `MISSING_OUTPUT_CONTRACT_KEY`), regenerate/re-patch, and re-verify until exit code `0` (`status: PASS`).
- Before finishing, verify `/app/output/result.json` contains **all** keys demanded by `/input/case.json`'s `output_contract` with truthful values (zero unresolved placeholders).

---

## 4. Exception & Boundary Handling Matrix

| Condition / Failure Mode | Detection | Deterministic Handling | Honesty Tag |
|---|---|---|---|
| Paper lacks a referenced figure file | Missing in `deck_inventory.json["figures"]` | Never draw fake curves; show structured evidence text or honest missing-figure box | `[NOT_REPORTED]` |
| Figure is a raster bitmap without raw CSV | PNG/JPG present with no companion CSV | Embed original image aspect-fitted (`original_embed`); do not guess data values | `[BITMAP_SOURCE_ONLY]` |
| PDF text is scanned or CID-garbled | `unreadable_hint: true` or `backend: UNAVAILABLE` | Flag affected page/metrics; never interpolate unseen numbers | `[UNREADABLE]` |
| Template lacks requested layout slot or font | Missing layout/font in `deck_inventory.json` | Inherit closest template layout & fallback font (`DejaVu Sans` / CJK font), log in `uncertainty` | `[TEMPLATE_FALLBACK]` |
| Requested slide count limit exceeded | `slide_count > target_slide_count` | Condense secondary details into speaker notes or move overflow to appendix; keep core arc intact | Logged in `change_records` |
| `python-pptx` not installed | Import probe in Script 1 & Script 2 | Seamlessly run pure-Python stdlib OOXML generator & surgical editor (`stdlib-ooxml`) | Logged in `build_report` |
| `soffice` / `pdftoppm` missing in container | Tool probe in Script 1 & Script 2 | Render real PDF + PNG previews directly from output `.pptx` OOXML XML via `matplotlib` (or stdlib PNG wireframe) | `[RENDER_FALLBACK]` |
| Patch op targets a `protected_slides` entry | Guardrail in `surgical_edit_pptx` | Abort with `PROTECTED_SLIDE_VIOLATION` before modifying output deck | Hard error |
| Unverified or fabricated metric injected | Script 3 `check_numeric_grounding` | Flag `UNGROUNDED_NUMERIC_CLAIM` with slide index and offending token; remove or cite/tag | `[UNVERIFIED]` |
