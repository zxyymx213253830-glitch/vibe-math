# Scientific Research Library & File Management Skill (`scientific-library-file-manager`)

A self-contained, zero-loss, reversible Agent Skill for auditing, deduplicating, version-linking, indexing, and organizing messy scientific research file libraries without ever modifying or deleting original inputs.

## 1. Key Capabilities & Value Over Baseline Agents

Baseline AI agents typically either (a) output prose folder suggestions without actually organizing/indexing files, (b) move files without SHA-256 manifests or rollback logs, (c) silently skip unreadable, zero-byte, deep-path, or CJK/special-character files, (d) overwrite older drafts on filename collisions, or (e) hallucinate authors, years, DOIs, or project IDs from filenames.

This Skill replaces fragile ad-hoc shell commands with a **3-script deterministic, verifiable pipeline**:

1. **`scripts/library_inventory_scan.py`** — Streamed SHA-256 fingerprinting, directory/permission/symlink audit, magic-byte vs extension hygiene checking, safe non-extracting archive manifest inspection (with zip-slip detection), and multi-source metadata extraction (PDF/DOCX/XLSX embedded properties, text headers, BibTeX/RIS, companion CSV/TSV/JSON tables, alias maps, and administrative version notes) with per-field provenance (`field_sources`).
2. **`scripts/library_organize_engine.py`** — Distinguishes **byte-exact duplicates** (identical non-empty SHA-256 → non-destructive `90_Duplicates_Archive/`) from **same-work distinct versions** (different SHA-256 → preserved in `02_Version_History/<lineage_id>/` with ordered `predecessor -> successor` edges and factual text diff summaries), bundles parent papers with supplements/data/code/figures, resolves filename collisions deterministically (`__cN_h<sha8>`), materializes a verified non-destructive copy (`organized_library/`), generates a full-text/metadata `search_index.json`, builds an executable bijective `rollback_plan.json`, and emits an honest Harbor `result.json` checkpoint.
3. **`scripts/library_integrity_verify.py`** — Independent 10-point verification gate checking 100% file conservation, zero non-identical duplicate merges, zero target collisions (case-insensitive), bijective rollback invertibility, on-disk SHA-256 equality, version-lineage acyclicity, quarantine honesty, anti-fabrication metadata grounding, `result.json` `output_contract` compliance, and `/input/` read-only immutability.

## 2. Package Contents

```text
submission/
├── SKILL.md                              # Harbor runtime contract & 5-stage executable workflow
├── README.md                             # This documentation, dependency matrix & reuse guide
├── GITHUB_URL.txt                        # Public GitHub repository URL for this Skill
├── scripts/
│   ├── library_inventory_scan.py         # Script 1: Recursive inventory, hygiene & metadata scanner
│   ├── library_organize_engine.py        # Script 2: Dedup, version-lineage, organizer, query & rollback
│   └── library_integrity_verify.py       # Script 3: Independent 10-point zero-loss verification gate
├── resources/
│   ├── library_taxonomy_rules.json       # Reusable folder taxonomy, naming grammar & quarantine rules
│   └── library_audit_template.md         # Reusable handover & audit report Markdown template
└── examples/
    └── minimal_example.md                # Clearly labeled illustrative end-to-end walkthrough
```

## 3. Dependencies & Optional-Accelerator Matrix

- **Baseline requirement**: Python **3.8+ standard library ONLY** (`hashlib`, `pathlib`, `csv`, `json`, `zipfile`, `tarfile`, `xml.etree.ElementTree`, `zlib`, `difflib`, `unicodedata`). Zero third-party `pip` packages are required for full operation.
- **Optional accelerators** (automatically probed and used with graceful fallback — never crash if absent):

| Capability | Preferred Accelerator(s) | Stdlib Fallback |
|---|---|---|
| PDF text & embedded metadata | `pymupdf` (`fitz`) → `pdfplumber` → `pypdf` / `PyPDF2` → `pdftotext` CLI | Pure-Python PDF `/Title`/`/Author`/`/CreationDate` dictionary + `Tj`/`TJ` & bounded `FlateDecode` stream reader |
| DOCX / XLSX metadata & text | Built-in `zipfile` + `xml.etree.ElementTree` | Built-in (zero extra dependency) |
| BibTeX / RIS / CSV / TSV / JSON / Markdown / LaTeX | Built-in `csv`, `json`, `re` | Built-in (zero extra dependency) |
| Archive manifest inspection (`.zip`, `.tar`, `.tgz`) | Built-in `zipfile`, `tarfile` | Built-in (inspects without extracting; detects zip-slip) |
| Optional Office/PDF visual previews (if required by a case) | `soffice` / `libreoffice`, `pdftoppm` | Detected in `case_brief.json`; omitted honestly if unavailable |

## 4. Quickstart (Standalone or Harbor Runtime)

```bash
# 1. Scan input library (read-only)
python3 scripts/library_inventory_scan.py \
  --input-dir /input \
  --case-json /input/case.json \
  --task-md /input/task.md \
  --out-inventory /app/work/library_inventory.json \
  --out-brief /app/work/case_brief.json

# 2. Deduplicate, link versions, bundle artifacts, materialize clean copy & save checkpoint
python3 scripts/library_organize_engine.py \
  --inventory /app/work/library_inventory.json \
  --case-brief /app/work/case_brief.json \
  --input-dir /input \
  --out-dir /app/output \
  --materialize /app/output/organized_library \
  --init-checkpoint /app/output/result.json

# 3. Query the repaired library (grounded paths + SHA-256)
python3 scripts/library_organize_engine.py \
  --query "thermal conductivity" \
  --catalog /app/output/library_catalog.json \
  --search-index /app/output/search_index.json

# 4. Dry-run rollback invertibility check
python3 scripts/library_organize_engine.py \
  --apply-rollback /app/output/rollback_plan.json \
  --organized-dir /app/output/organized_library \
  --restore-dir /app/work/rollback_preview \
  --dry-run

# 5. Run independent 10-point zero-loss & anti-fabrication verification gate
python3 scripts/library_integrity_verify.py \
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

## 5. Methodology Summary

- **Folder Taxonomy (`resources/library_taxonomy_rules.json`)**: Structured 12-bucket research layout (`00_Governance_And_Indexes` through `08_Archives_Unpacked_Manifest`, `80_Inbox_Needs_Metadata`, `90_Duplicates_Archive`, and `99_Conflict_Quarantine`). Completely customizable by supplying a modified JSON file via `--rules`.
- **Canonical Naming Grammar**: `YYYY_FirstAuthor_ShortTitle[_Role][_vN].ext` populated strictly from grounded sources (`UNDATED` / `UnknownAuthor` or clean stem fallback when absent). Collisions are disambiguated deterministically with `__c{index}_h{sha8}` under case-insensitive uniqueness checking (safe across Linux, macOS, and Windows).
- **Duplicate vs Version-Lineage Precedence**:
  - Identical non-empty SHA-256 → exact duplicate cluster (`DUP-###`), primary chosen deterministically (admin canonical > non-backup directory > non-copy filename > companion link > shallowest clean path), secondaries moved to `90_Duplicates_Archive/DUP-###/` (`action=archive_duplicate`).
  - Distinct SHA-256 linked by explicit admin notes, aliases, shared DOI, shared base arXiv ID, normalized work stem, or `(first_author, title)` → version lineage (`LIN-###`) ordered topologically by explicit `supersedes` edges then `(not_deprecated, admin_canonical, stage_rank, semver, date_cue, mtime)`. Equal-precedence pairs without explicit admin ordering are tagged `[AMBIGUOUS_VERSION]`.
- **Reversible Migration & Rollback**: Every entry in `migration_plan.json` has a bijective inverse in `rollback_plan.json` with expected SHA-256 verification before and after restoration.

## 6. Applicability, Limitations & Reuse Guide

- **Best fit**: Research project handovers, multi-author paper folders, lab instrument & supplement archives, messy literature/note dumps with aliases and administrative version notes.
- **Known limitations**:
  - Scanned image-only PDFs without an embedded text layer yield limited content metadata unless an external OCR tool is run first; fields remain honestly marked `[MISSING_METADATA]`.
  - Encrypted/password-protected PDFs or ZIP archives cannot be decrypted automatically; their manifest/presence is preserved and flagged honestly.
  - Files in `/input` with OS-level permission denials (`chmod 000`) cannot be copied during `--materialize`; they are explicitly logged in `quarantine` with `materialized=false` and recovery instructions.
  - Semantic prose diffs between binary `.pdf` versions depend on extractable text; when text cannot be extracted, lineages still link cleanly via hashes/metadata/notes while honestly noting non-extractable text diff.
- **Reusing in your own lab**: Copy `resources/library_taxonomy_rules.json`, edit `folder_taxonomy`, `naming_convention`, or `stage_rank` to match your lab's convention, and pass `--rules your_lab_rules.json` to Scripts 1 and 2.
