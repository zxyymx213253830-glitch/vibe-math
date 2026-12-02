# Scientific Library Audit, Migration & Handover Report Template

> Use this template (or let `library_organize_engine.py` populate it automatically) to produce a verifiable, handover-ready report under `/app/output/library_audit_report.md`. Every factual claim must cite an exact relative path and SHA-256 prefix from `/app/work/library_inventory.json`. Never fabricate missing metadata or mark incomplete/quarantined items as "clean".

---

## 1. Executive Summary & Conservation Proof

- **Case ID**: `{{case_id}}`
- **Generated At (UTC)**: `{{generated_at_utc}}`
- **Overall Run Status**: `{{status}}` (`completed` / `partial` / `degraded`)
- **Total Input Files Scanned**: `{{total_input_files}}` (excluding harness control files: `{{control_files}}`)
- **Conservation Check**: `{{mapped_files}} / {{total_input_files}}` accounted for (0 dropped, 0 overwritten)
- **Action Breakdown**:
  - `keep`: `{{count_keep}}`
  - `rename_move`: `{{count_rename_move}}`
  - `link_version`: `{{count_link_version}}`
  - `archive_duplicate`: `{{count_archive_duplicate}}`
  - `quarantine`: `{{count_quarantine}}`
- **Unreadable / Permission-Denied Entries**: `{{unreadable_count}}`
- **Empty Directories Detected in Source**: `{{empty_dir_count}}`

---

## 2. Source Inventory, Permissions & File-Hygiene Exceptions

| Source RelPath | Size (B) | Mode / Readable | Detected Type | SHA-256 (16-hex) | Hygiene / Uncertainty Flags |
|---|---:|---|---|---|---|
| `{{old_path}}` | `{{byte_size}}` | `{{mode}}` / `{{readable}}` | `{{detected_format}}` | `{{sha256_prefix}}` | `{{uncertainty_tags}}` |

---

## 3. Canonical Directory Tree & Taxonomy Mapping

```text
organized_library/
  00_Governance_And_Indexes/
  01_Papers_Canonical/
  02_Version_History/
  03_Supplements_And_Appendices/
  04_Data_And_Instrument_Raw/
  05_Code_And_Workflows/
  06_Notes_And_Bibliography/
  07_Figures_And_Media/
  08_Archives_Unpacked_Manifest/
  80_Inbox_Needs_Metadata/
  90_Duplicates_Archive/
  99_Conflict_Quarantine/
```

---

## 4. Exact Byte-Identical Duplicate Clusters (SHA-256 Verified)

> Policy: Only files with **identical non-empty SHA-256 hashes** are grouped here. Secondary copies are preserved non-destructively in `90_Duplicates_Archive/` (`action=archive_duplicate`), never silently deleted.

| Cluster ID | SHA-256 | Canonical Kept Path | Archived Duplicate Path(s) | Selection Rationale |
|---|---|---|---|---|
| `{{cluster_id}}` | `{{sha256}}` | `{{canonical_new_path}}` | `{{archived_paths}}` | `{{rationale}}` |

---

## 5. Same-Work Version Lineages & Content Diffs

> Policy: Files with **distinct SHA-256 hashes** belonging to the same work are **never** merged or deleted. All versions are preserved and linked with explicit predecessor -> successor provenance and text diff summaries where extractable.

| Lineage ID | Work Key / Identifier | Ordered Version Chain (`oldest -> latest`) | Latest Canonical File | Ordering Basis | Diff Summary / Ambiguity Notes |
|---|---|---|---|---|---|
| `{{lineage_id}}` | `{{work_key}}` | `{{chain_summary}}` | `{{latest_path}}` | `{{ordering_basis}}` | `{{diff_summary}}` |

---

## 6. Parent-Child Research Artifact Bundles

| Bundle ID | Parent Main Work | Linked Supplements / Data / Code / Notes / Figures | Linkage Provenance |
|---|---|---|---|
| `{{bundle_id}}` | `{{parent_path}}` | `{{child_paths}}` | `{{link_basis}}` |

---

## 7. Metadata Provenance & Missing-Metadata Action List

> Policy: Every populated field records its exact provenance (`admin_note`, `companion_table`, `bib_ris_entry`, `embedded_document_properties`, `document_content_text`, `filename_cue`). Absent fields are explicitly marked `[MISSING_METADATA]`.

| File (`new_path`) | Year (Source) | First Author (Source) | Title / ID (Source) | Project / Instrument / Retention | Missing Fields |
|---|---|---|---|---|---|
| `{{new_path}}` | `{{year}}` | `{{first_author}}` | `{{title_or_id}}` | `{{governance_meta}}` | `{{missing_fields}}` |

---

## 8. Conflict Quarantine, Skipped Items & Recovery Instructions

| Source RelPath | Quarantine Target (`new_path`) | Uncertainty Tag(s) | Root Cause | Recommended Human Recovery Action |
|---|---|---|---|---|
| `{{old_path}}` | `{{new_path}}` | `{{tags}}` | `{{cause}}` | `{{recovery_action}}` |

---

## 9. Reversible Migration & Executable Rollback Procedure

1. Source `/input/` is **never modified** during analysis or organization.
2. Full 1-to-1 forward mapping: `/app/output/migration_plan.json`
3. Bijective inverse rollback manifest: `/app/output/rollback_plan.json`
4. Dry-run rollback verification command:
   ```bash
   python3 /skills/weekly-skill/scripts/library_organize_engine.py \
     --apply-rollback /app/output/rollback_plan.json \
     --organized-dir /app/output/organized_library \
     --restore-dir /app/work/rollback_preview \
     --dry-run
   ```
5. Integrity verification gate command:
   ```bash
   python3 /skills/weekly-skill/scripts/library_integrity_verify.py \
     --inventory /app/work/library_inventory.json \
     --case-json /input/case.json \
     --catalog /app/output/library_catalog.json \
     --migration /app/output/migration_plan.json \
     --rollback /app/output/rollback_plan.json \
     --organized-dir /app/output/organized_library \
     --result-json /app/output/result.json \
     --out-report /app/work/integrity_verification_report.json
   ```
