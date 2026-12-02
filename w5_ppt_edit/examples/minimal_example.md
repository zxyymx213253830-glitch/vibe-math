# Minimal Illustrative Examples (Mode A & Mode B)

> **ILLUSTRATIVE EXAMPLE ONLY**: All case IDs, papers, numbers, and outputs below are synthetic examples constructed solely to demonstrate the Skill's CLI interface and workflow. They are **not** formal evaluation cases or pre-baked answers.

---

## Example 1 — Mode A: Generate an Academic Deck from Paper + CSV + Figure

### Illustrative Input (`/input/`)
- `/input/case.json`: `{"case_id": "EXAMPLE_GEN_001", "audience": "conference_talk", "slide_count": 5, "output_contract": {"required_fields": ["case_id", "editable_presentation_path", "rendered_pdf_path", "slide_preview_pngs", "slide_evidence_map_path"]}}`
- `/input/task.md`: *"Prepare a 5-slide conference talk summarizing the paper and benchmark table."*
- `/input/paper.md`: Describes **SpectraCompress** achieving `91.4%` Top-1 accuracy with `38.6%` latency reduction on a `4800`-sample evaluation set, noting multi-GPU scaling is `[NOT_REPORTED]`.
- `/input/results.csv`: Columns `Method,Top1_Acc,Latency_ms` with rows `Baseline,91.1%,42.5` and `SpectraCompress,91.4%,26.1`.
- `/input/fig1_arch.png`: Original system architecture diagram (`[BITMAP_SOURCE_ONLY]`).

### Commands
```bash
# Step 1: Intake & source numeric indexing
python3 /skills/weekly-skill/scripts/deck_intake_inspector.py \
  --input-dir /input --work-dir /app/work

# Step 2: Compile grounded /app/work/deck_spec.json -> editable .pptx + PDF/PNG previews + checkpoint
python3 /skills/weekly-skill/scripts/pptx_build_and_edit.py \
  --mode generate \
  --spec /app/work/deck_spec.json \
  --inventory /app/work/deck_inventory.json \
  --output-dir /app/output \
  --work-dir /app/work \
  --init-checkpoint /app/output/result.json

# Step 3: Independent OOXML + visual preview + grounding + contract audit
python3 /skills/weekly-skill/scripts/pptx_edit_grounding_verify.py \
  --pptx /app/output/presentation.pptx \
  --inventory /app/work/deck_inventory.json \
  --result-json /app/output/result.json \
  --case-json /input/case.json \
  --mode generate \
  --report-out /app/work/verify_report.json
```

### Illustrative Output Summary
- `/app/output/presentation.pptx`: 5 editable 16:9 slides (Title, Motivation, Native Table from `results.csv`, Aspect-Preserved `fig1_arch.png` + Bullets, Limitations & Takeaways) with speaker notes.
- `/app/output/presentation.pdf` & `/app/output/slide_previews/slide_01.png`..`slide_05.png`: Verified rendered slide previews.
- `/app/output/slide_evidence_map.json`: Maps every slide to `paper.md`, `results.csv`, or `fig1_arch.png`.
- `/app/work/verify_report.json`: `{"status": "PASS", "error_count": 0, "grounding_summary": {"ungrounded_numbers_count": 0}}`.

---

## Example 2 — Mode B: Surgically Edit an Existing 5-Slide `.pptx` Deck

### Illustrative Input (`/input/`)
- `/input/existing_talk.pptx`: 5-slide existing deck (Slides 1–2 finalized intro/motivation; Slide 3 method title needs assertion-evidence rewrite; Slide 4 Table 1 has stale `88.4%`; Slide 5 conclusion).
- `/input/updated_results.csv`: Revised accuracy `91.7%` and latency reduction `41.2%`.
- `/input/task.md`: *"Preserve Slides 1 and 2 untouched. Update Slide 3 title, update Slide 4 Table 1 cell (2,1) from 88.4% to 91.7%, append speaker notes on Slide 4, and add Slide 6 on Limitations."*

### Illustrative Patch (`/app/work/edit_patch.json`)
```json
{
  "case_id": "EXAMPLE_EDIT_002",
  "edit_summary": "Sync Table 1 metric to 91.7%, refine Slide 3 title, add Limitations slide; preserve Slides 1-2.",
  "protected_slides": [1, 2],
  "operations": [
    {
      "op": "update_title",
      "slide_index": 3,
      "new_title": "Adaptive Pruning Cuts Latency by 41.2% at Iso-Accuracy",
      "reason": "Assertion-evidence headline grounded in updated_results.csv",
      "evidence_ref": "updated_results.csv"
    },
    {
      "op": "replace_table_cell",
      "slide_index": 4,
      "table_index": 0,
      "row": 2,
      "col": 1,
      "expected_old_value": "88.4%",
      "new_value": "91.7%",
      "reason": "Sync revised accuracy metric",
      "evidence_ref": "updated_results.csv:row_2:Accuracy"
    },
    {
      "op": "update_notes",
      "slide_index": 4,
      "append_notes": "Revised accuracy 91.7% verified against updated_results.csv.",
      "reason": "Keep speaker script synchronized with Table 1",
      "evidence_ref": "updated_results.csv"
    },
    {
      "op": "add_slide",
      "insert_after_slide": 5,
      "clone_layout_from_slide": 3,
      "slide_spec": {
        "slide_id": "S06_LIMITATIONS",
        "role": "limitations_risks",
        "layout": "bullets",
        "title": "Limitations: Single-GPU Scope and Open Benchmarks",
        "bullets": [
          "Evaluated on a single workstation GPU; distributed latency is [NOT_REPORTED].",
          "Additional cross-domain robustness datasets remain future work."
        ],
        "speaker_notes": "Highlight hardware scope transparently before Q&A.",
        "evidence_refs": [{"source_file": "task.md", "locator": "revision_notes", "claim_or_value": "limitations"}]
      },
      "reason": "Reviewer-requested limitations slide"
    }
  ]
}
```

### Commands
```bash
python3 /skills/weekly-skill/scripts/deck_intake_inspector.py \
  --input-dir /input --work-dir /app/work

python3 /skills/weekly-skill/scripts/pptx_build_and_edit.py \
  --mode edit \
  --base-pptx /input/existing_talk.pptx \
  --patch /app/work/edit_patch.json \
  --inventory /app/work/deck_inventory.json \
  --output-dir /app/output \
  --work-dir /app/work \
  --init-checkpoint /app/output/result.json

python3 /skills/weekly-skill/scripts/pptx_edit_grounding_verify.py \
  --pptx /app/output/presentation.pptx \
  --inventory /app/work/deck_inventory.json \
  --result-json /app/output/result.json \
  --case-json /input/case.json \
  --mode edit \
  --base-pptx /input/existing_talk.pptx \
  --patch /app/work/edit_patch.json \
  --diff-json /app/output/deck_diff.json \
  --report-out /app/work/verify_report.json
```

### Illustrative Output Summary
- `/app/output/presentation.pptx`: 6 editable slides where Slides 1, 2, and 5 have **bit-exact identical XML SHA-256** to `existing_talk.pptx`, masters/layouts/themes are preserved, Slide 3 title and Slide 4 cell `(2,1) = 91.7%` are updated, and Slide 6 inherits Slide 3's layout.
- `/app/output/deck_diff.json` & `/app/output/deck_diff.md`: Complete slide-by-slide diff, preserved hashes, change records, and rollback reference.
- `/app/work/verify_report.json`: `{"status": "PASS", "error_count": 0, "edit_preservation_summary": {"protected_or_untouched_verified_bit_exact": 3, "patch_ops_verified_in_xml": 4}}`.
