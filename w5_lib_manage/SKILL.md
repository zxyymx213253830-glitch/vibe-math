---
name: scientific-library-file-manager
description: >-
  Non-destructive, zero-loss, reversible scientific document library organization,
  SHA-256 content deduplication, version-lineage reconstruction, metadata provenance
  extraction, searchable indexing, conflict quarantine, and bijective rollback
  verification for messy research folders and document repair workorders.
---

# Scientific Research Library & File Management Skill

Organize, repair, catalog, deduplicate, version-link, index, and non-destructively archive messy scientific file libraries while preserving **100% file conservation**, **grounded metadata provenance**, **full version history**, and **executable bijective rollback**.

## 1. Non-Negotiable Principles & Harbor Runtime Contract

1. **Read actual inputs first**: Read `/input/case.json`, `/input/task.md`, and the real files under `/input/`. Never assume file content from filenames, folder labels, or stale domain labels.
2. **Strictly non-destructive (`/input` is read-only)**: NEVER delete, overwrite, rename in place, or mutate anything under `/input/`. Place scratch files in `/app/work/` and final deliverables in `/app/output/`.
3. **100% file conservation**: Every managed input file must map to **exactly one** action in `migration_plan.json` (`keep`, `rename_move`, `archive_duplicate`, `link_version`, or `quarantine`). Zero silent skips, zero silent drops, zero filename-collision overwrites.
4. **Content-hash dedup vs version-lineage preservation**:
   - **Byte-identical copies** (identical non-empty SHA-256) are clustered; secondary copies are preserved in `90_Duplicates_Archive/` (`action=archive_duplicate`), never silently deleted.
   - **Distinct versions of the same work** (different SHA-256 — e.g. `preprint` vs `published`, `v1` vs `v2` vs `revised_final`, aliases noted in administrative version notes) are **NEVER merged or deleted**. Keep the latest canonical version in its primary folder and preserve every earlier/alternate version in `02_Version_History/<lineage_id>/` (`action=link_version`) with explicit `predecessor -> successor` pointers and text diff summaries.
5. **Grounded metadata only**: Extract titles, authors, years, DOIs, arXiv IDs, project IDs, instrument models, retention policies, and access scopes strictly from actual file content, embedded document properties, companion tables, BibTeX/RIS files, administrative version notes, or explicit filename cues — and record `field_sources` per field. Never fabricate missing DOIs, years, authors, or revision histories; mark gaps as `[MISSING_METADATA]`.
6. **Budget discipline & early checkpointing**: Runtime budget is **64 model requests / 900 seconds / 16,384 tokens per response**. Run deterministic scripts immediately in Stages 1–2 and write an honest early checkpoint `/app/output/result.json` at Stage 2 before spending turns on case-specific searches, custom workorder rules, or narrative refinement.
7. **Output contract compliance**: `/app/output/result.json` MUST preserve verbatim `case_id` from `/input/case.json`, include every field required by `output_contract`, and include honest `status`, `sources`, `uncertainty`, and `change_records`. If an editable Office/slide/diagram deliverable is requested by a specific case, render a real PDF/PNG preview for inspection.

---

## 2. Installed Skill Layout

At Harbor execution time this Skill is installed under `/skills/weekly-skill`:

- `/skills/weekly-skill/scripts/library_inventory_scan.py` — Script 1: Recursive inventory, streamed SHA-256, permission/hygiene/magic-byte audit, safe archive manifest inspection, embedded & companion/admin-note metadata extractor, and `case_brief.json` builder.
- `/skills/weekly-skill/scripts/library_organize_engine.py` — Script 2: Provenance-preserving enrichment, SHA-256 exact deduplication, same-work version-lineage DAG & text diff builder, parent-child artifact bundling, collision-free canonical naming, non-destructive materializer, search query engine, executable rollback runner, and Stage-2 checkpoint writer.
- `/skills/weekly-skill/scripts/library_integrity_verify.py` — Script 3: Independent 10-point verification gate (100% conservation, zero non-identical duplicate merges, zero target collisions, bijective rollback invertibility, on-disk SHA-256 verification, lineage acyclicity, quarantine honesty, anti-fabrication metadata audit, `result.json` `output_contract` audit, and source immutability check).
- `/skills/weekly-skill/resources/library_taxonomy_rules.json` — Reusable taxonomy, naming grammar, stage-rank precedence, duplicate priority, and quarantine criteria.
- `/skills/weekly-skill/resources/library_audit_template.md` — Reusable handover and audit report template.

---

## 3. End-to-End Execution Workflow

### Stage 0 — Inspect Case Contract & Custom Workorder Rules (1–2 calls)

Inspect `/input/case.json` and `/input/task.md` first to capture verbatim `case_id`, `output_contract` fields, any case-specific directory/naming rules, alias/version-note files, and any library search/question prompts.

### Stage 1 — Deterministic Full-Library Inventory & Hygiene Scan

Run Script 1 to hash every file, audit permissions/symlinks/corruption/mismatches, inspect archive manifests safely without zip-slip extraction, and parse embedded metadata, BibTeX/RIS entries, companion metadata tables, alias maps, and administrative version notes:

```bash
python3 /skills/weekly-skill/scripts/library_inventory_scan.py \
  --input-dir /input \
  --case-json /input/case.json \
  --task-md /input/task.md \
  --rules /skills/weekly-skill/resources/library_taxonomy_rules.json \
  --out-inventory /app/work/library_inventory.json \
  --out-brief /app/work/case_brief.json
```

Inspect `/app/work/case_brief.json` and `/app/work/library_inventory.json`:
- Check `summary` (`total_managed_files`, `unreadable_file_count`, `corrupted_or_mismatched_count`, `directory_error_count`, `empty_directory_count`, `companion_record_count`, `admin_note_directive_count`).
- If `/input/task.md` or `/input/case.json` specifies a **custom folder taxonomy or naming rule**, copy `/skills/weekly-skill/resources/library_taxonomy_rules.json` to `/app/work/custom_rules.json`, adapt ONLY the task-mandated folder/naming keys, and pass `--rules /app/work/custom_rules.json` in Stage 2.

### Stage 2 — Organize, Link Versions, Materialize Copy, Build Rollback & Save Early Checkpoint

Run Script 2 to generate the structured catalog, flat CSV, 1-to-1 migration plan, bijective rollback plan, searchable index, Markdown audit report, non-destructive materialized library copy, and Stage-2 early checkpoint `/app/output/result.json`:

```bash
python3 /skills/weekly-skill/scripts/library_organize_engine.py \
  --inventory /app/work/library_inventory.json \
  --case-brief /app/work/case_brief.json \
  --input-dir /input \
  --rules /skills/weekly-skill/resources/library_taxonomy_rules.json \
  --out-dir /app/output \
  --materialize /app/output/organized_library \
  --init-checkpoint /app/output/result.json
```

> Add `--ascii-only` only if the case explicitly requires strict ASCII filenames; by default UTF-8/CJK readable names are preserved safely without illegal characters.

Verify rollback invertibility with a dry-run check (never writes to `/input/`):

```bash
python3 /skills/weekly-skill/scripts/library_organize_engine.py \
  --apply-rollback /app/output/rollback_plan.json \
  --organized-dir /app/output/organized_library \
  --restore-dir /app/work/rollback_preview \
  --dry-run
```

### Stage 3 — Case-Specific Reconciliation, Grounded Searches & Final Deliverable Assembly

1. **Answer any search / lookup / workorder questions** defined in `/input/task.md` or `/input/case.json` using the grounded index (never from memory):
   ```bash
   python3 /skills/weekly-skill/scripts/library_organize_engine.py \
     --query "<keyword_or_doi_or_alias>" \
     --catalog /app/output/library_catalog.json \
     --search-index /app/output/search_index.json
   ```
2. **Audit administrative version notes & alias nuances**: Review `admin_notes` and `companion_records` in `/app/work/library_inventory.json` for subtle natural-language instructions (e.g. non-standard prose aliases, explicit retention deadlines, or access restrictions not caught by regex). If you refine `library_catalog.json` or `migration_plan.json`, update `rollback_plan.json` and `library_audit_report.md` consistently so bijection holds 100%, and preserve exact `field_sources` for every edited field.
3. **Finalize `/app/output/result.json`**:
   - Ensure verbatim `case_id` from `/input/case.json`.
   - Populate EVERY field listed in `case.json`'s `output_contract` (replacing any `[PENDING_STAGE3_RECONCILIATION]` placeholders with verified answers or explicit uncertainty notes).
   - Keep `status`, `sources`, `uncertainty`, and `change_records` completely truthful (use `"completed_with_warnings"` or `"partial"` whenever unreadable, corrupted, quarantined, or ambiguous items exist).
   - Reference `/skills/weekly-skill/resources/library_audit_template.md` if the case asks for an expanded Markdown handover document.

### Stage 4 — Independent Zero-Loss & Anti-Fabrication Verification Gate (MANDATORY)

Before finishing, ALWAYS run Script 3 against all final deliverables:

```bash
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

Exit code **must be `0` (`[VERIFY_PASS]`)**. If any check fails (dropped file, non-identical SHA-256 merge, target collision, non-invertible rollback, on-disk hash mismatch, ungrounded metadata, or missing `output_contract` field), fix the root cause and re-run Script 3 until `0` errors remain.

---

## 4. Exception, Boundary & Honest Uncertainty Matrix

| Condition / Edge Case | Detection Mechanism | Mandatory Action | Uncertainty Tag |
|---|---|---|---|
| Zero-byte file | `byte_size == 0` | Route to `99_Conflict_Quarantine/zero_byte_or_corrupted/`; NEVER treat as duplicate | `[CORRUPTED_FILE]` |
| Malformed PDF / broken ZIP / DOCX / XLSX | Header/container parse check | Quarantine intact; record exact `parse_warnings` | `[CORRUPTED_FILE]` |
| Extension disagrees with magic bytes | Magic signature vs suffix | Quarantine to `99_Conflict_Quarantine/extension_mismatch/`; do not blindly rename extension | `[EXTENSION_MISMATCH]` |
| Permission-denied file or directory | `PermissionError` in `os.walk` / `open` | Log in `directory_errors` or `quarantine` with `materialized=false`; never report clean completion | `[PERMISSION_DENIED]` |
| Symbolic link (valid or broken) | `os.path.islink` (`followlinks=False`) | Do NOT traverse or copy target; record `symlink_target` in quarantine | `[SYMLINK_NOT_FOLLOWED]` |
| `.zip` / `.tar` / `.tgz` archive | Safe read-only manifest listing | Preserve intact in `08_Archives_Unpacked_Manifest/`; quarantine if zip-slip `..` or absolute paths exist | `[ARCHIVE_NOT_EXTRACTED]` (+ `[CORRUPTED_FILE]` if unsafe) |
| Same filename, different content (different SHA-256) | SHA-256 + collision allocator | NEVER overwrite! Link in version lineage if same work, else disambiguate with `__cN_h<sha8>` | `[AMBIGUOUS_VERSION]` if precedence unclear |
| Missing title / author / year / DOI / project ID | Grounded multi-source extraction | Use `UNDATED` / `UnknownAuthor` / clean stem; list gaps in `missing_metadata_fields`; NEVER invent | `[MISSING_METADATA]` |
| Conflicting or equal-rank versions without admin note | Lineage rank comparison | Keep ALL versions intact; record both pairs in `ambiguous_pairs` | `[AMBIGUOUS_VERSION]` |
| External publisher/Zotero/web revision not in `/input` | Grounding verifier | Do NOT invent external metadata or hidden revisions | `[UNVERIFIED_EXTERNAL]` |
| Large files / deep nesting / CJK & special chars | Streamed 64 KiB SHA-256, `os.walk`, Unicode NFKC sanitization | Process without loading full file into RAM; sanitize only OS-forbidden chars; bound filename length | Recorded in inventory (`max_directory_depth`, `byte_size`) |
| Insufficient disk space for materialization | `disk_free_bytes` in `case_brief.json` | Omit `--materialize` if free space < 1.2× `total_bytes`, emit full plans/catalog, and mark `status="partial"` | Explicit `uncertainty` entry |

## 5. Self-Check Checklist Before Finalizing

- [ ] `/app/work/integrity_verification_report.json` shows `"overall_status": "PASS"` with `error_count == 0`.
- [ ] Every input file in `/app/work/library_inventory.json` is conserved 1-to-1 in `migration_plan.json`, `rollback_plan.json`, and `library_catalog.json`.
- [ ] Zero distinct-SHA-256 files were merged or marked `archive_duplicate`.
- [ ] `--apply-rollback ... --dry-run` exits `0` (`[ROLLBACK_OK:DRY_RUN]`).
- [ ] `/app/output/result.json` matches `/input/case.json`'s `case_id` verbatim and satisfies every `output_contract` field with honest `status` and `uncertainty`.
