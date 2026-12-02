# Minimal End-to-End Example `[ILLUSTRATIVE EXAMPLE — NOT A FORMAL CASE]`

> **Notice**: All inputs, metrics, and outputs below are synthetic illustrative examples demonstrating the exact CLI interface and artifact structure. They are **not** formal evaluation cases or pre-baked answers.

## Scenario

Migrate a legacy **4:3** 5-slide academic draft (`legacy_4x3_talk.pptx`, containing mixed fonts, a 4x4 quantitative results table, an embedded figure, scientific metrics, and speaker notes) into a **16:9** institutional template (`university_16x9_template.pptx`) featuring:
- Theme colors: `accent1 = #1B365D` (Navy), `accent2 = #C8102E` (Crimson), `dk1 = #1B2A4A`, `lt1 = #FFFFFF`
- Top-right university crest logo (`p:pic`) and dark navy bottom footer bar (`#1B365D`)
- Proprietary template font (`InstitutionalSansPro`) not installed in the Linux runtime environment

---

## Step 1 — Extract Template, Fonts & Source Deck

```bash
python3 /skills/weekly-skill/scripts/template_style_extract.py \
  --input-dir /input \
  --extract-media-dir /app/work/source_media \
  --out-index /app/work/template_source_index.json \
  --out-brief /app/work/case_brief.json
```

**Illustrative stdout:**
```text
[EXTRACT OK] case_id=example-4x3-to-16x9 mode=aspect_ratio_migration:4:3->16:9 template=university_16x9_template.pptx (16:9) font_subs=2 src_slides=5 docs=0
```

**Illustrative `/app/work/case_brief.json` excerpt:**
```json
{
  "case_id": "example-4x3-to-16x9",
  "migration_mode": "aspect_ratio_migration:4:3->16:9",
  "target_template_summary": {
    "filename": "university_16x9_template.pptx",
    "dimensions_in": [13.3333, 7.5],
    "aspect_ratio_label": "16:9",
    "protected_zone_count": 3,
    "font_substitutions": [
      {
        "slot": "major_latin",
        "requested_font": "InstitutionalSansPro",
        "substitute_font": "DejaVu Sans",
        "tag": "[FONT_SUBSTITUTED]"
      }
    ]
  },
  "source_deck_summary": {
    "filename": "legacy_4x3_talk.pptx",
    "slide_count": 5,
    "aspect_ratio_label": "4:3",
    "total_numbers": 19,
    "total_table_cells": 16,
    "total_images": 1,
    "slides_with_notes": 5
  }
}
```

---

## Step 2 — Adapt Deck, Reflow Geometry, Render Previews & Write Checkpoint

```bash
python3 /skills/weekly-skill/scripts/deck_template_adapter.py \
  --index /app/work/template_source_index.json \
  --emit-draft-plan /app/work/slide_plan.json \
  --engine auto \
  --out-pptx /app/output/adapted_presentation.pptx \
  --out-pdf /app/output/adapted_presentation.pdf \
  --preview-dir /app/output/slide_previews \
  --out-diff /app/output/adaptation_diff.json \
  --out-report /app/output/adaptation_report.md \
  --init-checkpoint /app/output/result.json
```

**Illustrative stdout:**
```text
[DRAFT PLAN WRITTEN] /app/work/slide_plan.json (5 slides)
[ADAPT OK] engine=stdlib-ooxml slides=5 render=libreoffice_soffice pngs=5 font_subs=2 pptx=/app/output/adapted_presentation.pptx
```

Key deterministic adaptations automatically performed:
- Converted canvas from `10.0 x 7.5 in` (4:3) to `13.3333 x 7.5 in` (16:9) while inheriting `slideMaster1.xml`, `slideLayout1..3.xml`, `theme1.xml`, and master logo/footer bar.
- Clipped the uniform slide title band horizontally to clear the top-right logo (`width_in` reduced automatically).
- Selected white (`#FFFFFF`, WCAG > 10:1) footer text over the dark navy `#1B365D` master footer bar.
- Placed the embedded figure with exact natural aspect ratio (`0.0%` distortion) beside reflowed bullets.
- Styled the 4x4 results table with `#1B365D` headers while preserving all 16 cells and 19 scientific numbers verbatim.

---

## Step 3 — Independently Verify Template Fidelity, Layout, Previews & Content

```bash
python3 /skills/weekly-skill/scripts/template_adaptation_verify.py \
  --pptx /app/output/adapted_presentation.pptx \
  --index /app/work/template_source_index.json \
  --diff /app/output/adaptation_diff.json \
  --result /app/output/result.json \
  --case-json /input/case.json \
  --pdf /app/output/adapted_presentation.pdf \
  --preview-dir /app/output/slide_previews \
  --out-audit /app/work/verify_audit.json
```

**Illustrative stdout:**
```text
[VERIFY PASS] errors=0 warnings=0 slides=5 pngs=5 pdf_pages=5
```

**Illustrative `/app/output/result.json` excerpt:**
```json
{
  "case_id": "example-4x3-to-16x9",
  "status": "completed",
  "deliverable_pptx": "/app/output/adapted_presentation.pptx",
  "rendered_pdf": "/app/output/adapted_presentation.pdf",
  "slide_count": 5,
  "template_fidelity": {
    "target_template": "university_16x9_template.pptx",
    "aspect_ratio": "16:9",
    "font_substitutions": [
      {
        "slot": "major_latin",
        "requested_font": "InstitutionalSansPro",
        "substitute_font": "DejaVu Sans",
        "tag": "[FONT_SUBSTITUTED]"
      }
    ]
  },
  "slide_evidence_map": [
    {
      "slide_number": 1,
      "title": "Adaptive Sparse Attention for Long-Context Scientific QA",
      "source_locator": "legacy_4x3_talk.pptx:slide_1",
      "template_layout": "Title Slide",
      "has_speaker_notes": true
    }
  ],
  "uncertainty": [
    {
      "tag": "[FONT_SUBSTITUTED]",
      "requested_font": "InstitutionalSansPro",
      "substitute_font": "DejaVu Sans"
    }
  ]
}
```
