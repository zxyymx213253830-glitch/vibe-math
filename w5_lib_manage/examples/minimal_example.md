# Illustrative End-to-End Walkthrough (Minimal Example)

> **NOTICE — ILLUSTRATIVE EXAMPLE ONLY**: This walkthrough uses a small, synthetic, fictional research folder to demonstrate the Skill's CLI interface, output schemas, and verification gate. It is **not** a formal evaluation case and contains **no** formal case answers.

---

## 1. Illustrative Messy Input Folder (`/input/`)

```text
/input/
├── case.json                                   # {"case_id": "demo-lib-001", "output_contract": {"required_fields": ["catalog", "migration_plan", "rollback_plan", "version_lineages", "duplicates", "quarantine"]}}
├── task.md                                     # "Organize the research folder, preserve all versions, archive exact duplicates, quarantine broken files."
├── inbox/
│   ├── chen2024_thermal_v1_preprint.md         # Preprint v1 (arXiv:2401.12345v1, SHA-256 AAAA...)
│   ├── chen2024_thermal_v2_published.md        # Published v2 (DOI 10.1000/demo.2024.01, arXiv:2401.12345v2, SHA-256 BBBB...)
│   ├── chen2024_thermal_v2_published_copy.md   # Byte-exact copy of v2_published (SHA-256 BBBB...)
│   ├── chen2024_thermal_SI.csv                 # Supplement table for Chen 2024
│   ├── chen2024_thermal_analysis.py            # Analysis script for Chen 2024
│   ├── broken_scan.pdf                         # 0-byte corrupted file
│   └── version_notes.md                        # Admin note: "chen2024_thermal_v2_published.md supersedes chen2024_thermal_v1_preprint.md"
└── old_backup/
    └── random_notes.txt                        # Unrelated note with no year/author metadata
```

---

## 2. Exact Commands Run

```bash
# Stage 1: Inventory & metadata provenance scan
python3 /skills/weekly-skill/scripts/library_inventory_scan.py \
  --input-dir /input \
  --case-json /input/case.json \
  --task-md /input/task.md \
  --rules /skills/weekly-skill/resources/library_taxonomy_rules.json \
  --out-inventory /app/work/library_inventory.json \
  --out-brief /app/work/case_brief.json

# Stage 2: Organize, deduplicate, link versions, materialize copy & checkpoint result.json
python3 /skills/weekly-skill/scripts/library_organize_engine.py \
  --inventory /app/work/library_inventory.json \
  --case-brief /app/work/case_brief.json \
  --input-dir /input \
  --rules /skills/weekly-skill/resources/library_taxonomy_rules.json \
  --out-dir /app/output \
  --materialize /app/output/organized_library \
  --init-checkpoint /app/output/result.json

# Stage 2b: Dry-run rollback check
python3 /skills/weekly-skill/scripts/library_organize_engine.py \
  --apply-rollback /app/output/rollback_plan.json \
  --organized-dir /app/output/organized_library \
  --restore-dir /app/work/rollback_preview \
  --dry-run

# Stage 4: Independent 10-point integrity verification gate
python3 /skills/weekly-skill/scripts/library_integrity_verify.py \
  --inventory /app/work/library_inventory.json \
  --case-json /input/case.json \
  --input-dir /input \
  --catalog /app/output/library_catalog.json \
  --migration /app/output/migration_plan.json \
  --rollback /app/output/rollback_plan.json \
  --organized-dir /app/output/organized_library \
  --result-json /app/output/result.json \
  --strict-final \
  --out-report /app/work/integrity_verification_report.json
```

---

## 3. Illustrative Console Output & Excerpted Results

```text
[INVENTORY_OK] files=8 control_excluded=2 unreadable=0 corrupted_or_mismatch=1 dir_errors=0 companion_rows=0 admin_notes=1 -> /app/work/library_inventory.json
[ORGANIZE_OK] mapped=8 dups=1 lineages=1 bundles=1 quarantined=1 materialized=True out_dir=/app/output
[ROLLBACK_OK:DRY_RUN] verified_restorable=8 skipped_unmaterialized=0 restore_dir=/app/work/rollback_preview
[VERIFY_PASS] errors=0 warnings=0 report=/app/work/integrity_verification_report.json
```

### Illustrative Excerpt of `/app/output/migration_plan.json`

```json
{
  "total_input_files": 8,
  "total_mapped_files": 8,
  "entries": [
    {
      "old_path": "inbox/chen2024_thermal_v2_published.md",
      "new_path": "01_Papers_Canonical/2024_Chen_Thermal_Conductivity_Measurements_v2.md",
      "action": "rename_move",
      "collision_resolved": false,
      "materialized": true,
      "materialized_sha256_verified": true
    },
    {
      "old_path": "inbox/chen2024_thermal_v1_preprint.md",
      "new_path": "02_Version_History/LIN-001/2024_Chen_Thermal_Conductivity_Measurements_v1.md",
      "action": "link_version",
      "lineage_id": "LIN-001",
      "materialized": true,
      "materialized_sha256_verified": true
    },
    {
      "old_path": "inbox/chen2024_thermal_v2_published_copy.md",
      "new_path": "90_Duplicates_Archive/DUP-001/inbox__chen2024_thermal_v2_published_copy.md",
      "action": "archive_duplicate",
      "canonical_source_path": "inbox/chen2024_thermal_v2_published.md",
      "duplicate_cluster_id": "DUP-001",
      "materialized": true,
      "materialized_sha256_verified": true
    },
    {
      "old_path": "inbox/broken_scan.pdf",
      "new_path": "99_Conflict_Quarantine/zero_byte_or_corrupted/inbox__broken_scan.pdf",
      "action": "quarantine",
      "rationale": "Zero-byte file quarantined to prevent silent loss or false deduplication",
      "materialized": true,
      "materialized_sha256_verified": true
    }
  ]
}
```

### Key Takeaways Illustrated Above

- **Zero silent loss**: All 8 managed input files appear 1-to-1 in `migration_plan.json`, `rollback_plan.json`, `library_catalog.json`, and `organized_library/`.
- **Exact duplicate vs version separation**: `v2_published_copy.md` (identical SHA-256) goes to `90_Duplicates_Archive/DUP-001/`, while `v1_preprint.md` (distinct SHA-256) is preserved intact in `02_Version_History/LIN-001/` with a recorded text diff against `v2_published.md`.
- **Honest quarantine & metadata provenance**: `broken_scan.pdf` is tagged `[CORRUPTED_FILE]` and quarantined; `random_notes.txt` is honestly tagged `[MISSING_METADATA]` without inventing a fake author or year; `result.json` reports `"status": "completed_with_warnings"` rather than falsely claiming zero issues.
