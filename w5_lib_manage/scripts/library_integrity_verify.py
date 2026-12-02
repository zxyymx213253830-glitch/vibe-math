#!/usr/bin/env python3
"""Script 3: Independent Zero-Loss, Bijective Rollback, Metadata-Grounding &
Output-Contract Verification Gate for Scientific Library Organization.

Independently audits:
  1. 100% input file conservation (zero silent drops, zero duplicate mappings, zero invented sources)
  2. Zero non-identical duplicate merges (archive_duplicate requires identical non-empty SHA-256)
  3. Zero target path collisions & zero unsafe path traversals (case-insensitive check)
  4. Bijective rollback invertibility (rollback_plan.json <-> migration_plan.json)
  5. On-disk SHA-256 verification of materialized organized_library/ (when provided)
  6. Version-lineage DAG acyclicity & referential integrity
  7. Quarantine honesty for corrupted, zero-byte, mismatched, unreadable, and symlink files
  8. Anti-fabrication metadata grounding check (DOI, arXiv ID, year, first_author, project_id)
  9. Harbor result.json verbatim case_id, output_contract fields, and honesty checks
 10. Optional read-only source immutability check on --input-dir

Exits with status 0 on PASS, 1 on FAIL, writing a machine-readable JSON audit report.
"""

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


ALLOWED_ACTIONS = {"keep", "rename_move", "archive_duplicate", "link_version", "quarantine"}
CHUNK_SIZE = 65536


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def is_unsafe_rel_path(rel_path: str) -> bool:
    if not rel_path or rel_path.strip() != rel_path:
        return True
    norm = rel_path.replace("\\", "/")
    if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm):
        return True
    parts = norm.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return True
    return False


def extract_required_contract_fields(case_obj: Dict[str, Any]) -> List[str]:
    oc = case_obj.get("output_contract")
    if isinstance(oc, list):
        return [str(x) for x in oc]
    if isinstance(oc, dict):
        if isinstance(oc.get("required_fields"), list):
            return [str(x) for x in oc["required_fields"]]
        if isinstance(oc.get("required"), list):
            return [str(x) for x in oc["required"]]
        if isinstance(oc.get("fields"), dict):
            return list(oc["fields"].keys())
        if isinstance(oc.get("fields"), list):
            return [str(x) for x in oc["fields"]]
        return [k for k in oc.keys() if k not in ("description", "notes", "format", "version")]
    return []


def build_global_evidence_blob(inventory: Dict[str, Any]) -> str:
    """Build lowercased text of all companion tables, bib records, and admin notes in /input/."""
    parts: List[str] = []
    for comp in inventory.get("companion_records", []):
        for v in comp.get("fields", {}).values():
            parts.append(str(v))
    for bib in inventory.get("bib_records", []):
        for v in bib.values():
            if v is not None:
                parts.append(str(v))
    for note in inventory.get("admin_notes", []):
        parts.append(str(note.get("text", "")))
    return "\n".join(parts).lower()


def build_file_evidence_blob(inv_rec: Dict[str, Any], global_blob: str) -> str:
    parts = [
        inv_rec.get("rel_path", ""),
        inv_rec.get("filename", ""),
        inv_rec.get("searchable_excerpt", ""),
    ]
    for v in inv_rec.get("metadata", {}).values():
        if v is not None:
            parts.append(str(v))
    return ("\n".join(parts).lower() + "\n" + global_blob)


def verify_all(args: argparse.Namespace) -> Tuple[bool, Dict[str, Any]]:
    errors: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    checks: Dict[str, str] = {}

    def add_error(code: str, message: str, detail: Optional[Dict[str, Any]] = None) -> None:
        item: Dict[str, Any] = {"code": code, "message": message}
        if detail:
            item["detail"] = detail
        errors.append(item)

    def add_warning(code: str, message: str, detail: Optional[Dict[str, Any]] = None) -> None:
        item: Dict[str, Any] = {"code": code, "message": message}
        if detail:
            item["detail"] = detail
        warnings.append(item)

    inventory = load_json(Path(args.inventory))
    catalog = load_json(Path(args.catalog))
    migration = load_json(Path(args.migration))
    rollback = load_json(Path(args.rollback))

    inv_files: Dict[str, Dict[str, Any]] = {f["rel_path"]: f for f in inventory.get("files", [])}
    mig_entries: List[Dict[str, Any]] = migration.get("entries", [])
    cat_files: List[Dict[str, Any]] = catalog.get("files", [])
    rb_entries: List[Dict[str, Any]] = rollback.get("entries", [])

    # ------------------------------------------------------------------
    # Check 1: 100% File Conservation (inventory <-> migration <-> catalog)
    # ------------------------------------------------------------------
    err_before = len(errors)
    mig_by_old: Dict[str, Dict[str, Any]] = {}
    for entry in mig_entries:
        op = entry.get("old_path")
        if not op:
            add_error("CONSERVATION_MISSING_OLD_PATH", "Migration entry missing old_path")
            continue
        if op in mig_by_old:
            add_error("CONSERVATION_DUPLICATE_MAPPING", f"Source path mapped more than once in migration_plan: {op}")
        elif op not in inv_files:
            add_error("CONSERVATION_UNKNOWN_SOURCE", f"Migration plan references unknown source file not in inventory: {op}")
        else:
            mig_by_old[op] = entry

    for rp in sorted(inv_files.keys()):
        if rp not in mig_by_old:
            add_error("CONSERVATION_MISSING_INPUT", f"Input file silently dropped from migration_plan: {rp}")

    cat_by_old: Dict[str, Dict[str, Any]] = {}
    for entry in cat_files:
        op = entry.get("old_path")
        if not op:
            add_error("CATALOG_MISSING_OLD_PATH", "Catalog entry missing old_path")
            continue
        if op in cat_by_old:
            add_error("CATALOG_DUPLICATE_ENTRY", f"Duplicate catalog entry for old_path: {op}")
        elif op not in inv_files:
            add_error("CATALOG_UNKNOWN_SOURCE", f"Catalog references unknown source file not in inventory: {op}")
        else:
            cat_by_old[op] = entry

    for rp in sorted(inv_files.keys()):
        if rp not in cat_by_old:
            add_error("CATALOG_MISSING_INPUT", f"Input file missing from library_catalog: {rp}")

    checks["1_file_conservation"] = "PASS" if len(errors) == err_before else "FAIL"

    # ------------------------------------------------------------------
    # Check 2: Action Validity & Zero Non-Identical Duplicate Merges
    # ------------------------------------------------------------------
    err_before = len(errors)
    for op, entry in mig_by_old.items():
        inv = inv_files[op]
        act = entry.get("action")
        if act not in ALLOWED_ACTIONS:
            add_error("FORBIDDEN_ACTION", f"Disallowed action '{act}' for {op}; allowed={sorted(ALLOWED_ACTIONS)}")
        if entry.get("sha256") != inv.get("sha256"):
            add_error(
                "MIGRATION_SHA_TAMPERED",
                f"Migration plan sha256 disagrees with raw inventory for {op}",
                {"inventory_sha256": inv.get("sha256"), "migration_sha256": entry.get("sha256")},
            )
        if act == "archive_duplicate":
            canon_src = entry.get("canonical_source_path")
            if not canon_src or canon_src not in inv_files:
                add_error("DUPLICATE_MISSING_CANONICAL", f"archive_duplicate '{op}' missing valid canonical_source_path")
            elif canon_src == op:
                add_error("DUPLICATE_SELF_REFERENCE", f"archive_duplicate '{op}' references itself as canonical")
            else:
                src_sha = inv.get("sha256")
                canon_sha = inv_files[canon_src].get("sha256")
                if not src_sha or not canon_sha or inv.get("byte_size", 0) == 0:
                    add_error("DUPLICATE_EMPTY_OR_NULL_SHA", f"Cannot archive_duplicate empty/unreadable file '{op}'")
                elif src_sha != canon_sha:
                    add_error(
                        "NON_IDENTICAL_DUPLICATE_MERGE",
                        f"Distinct-SHA-256 file '{op}' wrongly marked archive_duplicate of '{canon_src}' (possible version destruction!)",
                        {"file_sha256": src_sha, "canonical_sha256": canon_sha},
                    )
                canon_mig = mig_by_old.get(canon_src)
                if canon_mig and canon_mig.get("action") in ("archive_duplicate", "quarantine"):
                    add_error(
                        "DUPLICATE_INVALID_CANONICAL_ACTION",
                        f"Canonical target '{canon_src}' of duplicate '{op}' has invalid action '{canon_mig.get('action')}'",
                    )

    checks["2_zero_non_identical_merges"] = "PASS" if len(errors) == err_before else "FAIL"

    # ------------------------------------------------------------------
    # Check 3: Zero Target Path Collisions & Safe Relative Target Paths
    # ------------------------------------------------------------------
    err_before = len(errors)
    seen_targets_lower: Dict[str, str] = {}
    for op, entry in mig_by_old.items():
        np = entry.get("new_path", "")
        if is_unsafe_rel_path(np):
            add_error("UNSAFE_TARGET_PATH", f"Unsafe or non-relative target new_path '{np}' for '{op}'")
            continue
        key = np.replace("\\", "/").lower()
        if key in seen_targets_lower:
            add_error(
                "TARGET_PATH_COLLISION",
                f"Target path collision on '{np}' between '{seen_targets_lower[key]}' and '{op}'",
            )
        else:
            seen_targets_lower[key] = op

    checks["3_zero_target_collisions"] = "PASS" if len(errors) == err_before else "FAIL"

    # ------------------------------------------------------------------
    # Check 4: Bijective Rollback Invertibility
    # ------------------------------------------------------------------
    err_before = len(errors)
    rb_by_restore: Dict[str, Dict[str, Any]] = {}
    rb_sources_lower: Set[str] = set()
    for rbe in rb_entries:
        sp = rbe.get("source_path")
        rp = rbe.get("restore_path")
        if not sp or not rp:
            add_error("ROLLBACK_INCOMPLETE_ENTRY", "Rollback entry missing source_path or restore_path")
            continue
        if rp in rb_by_restore:
            add_error("ROLLBACK_RESTORE_COLLISION", f"Duplicate restore_path in rollback_plan: {rp}")
        rb_by_restore[rp] = rbe
        if sp.lower() in rb_sources_lower:
            add_error("ROLLBACK_SOURCE_COLLISION", f"Duplicate source_path in rollback_plan: {sp}")
        rb_sources_lower.add(sp.lower())

    for op, mig_e in mig_by_old.items():
        rbe = rb_by_restore.get(op)
        if not rbe:
            add_error("ROLLBACK_NOT_BIJECTIVE", f"Rollback plan missing inverse mapping for '{op}'")
            continue
        if rbe.get("source_path") != mig_e.get("new_path"):
            add_error(
                "ROLLBACK_PATH_MISMATCH",
                f"Rollback source_path '{rbe.get('source_path')}' != migration new_path '{mig_e.get('new_path')}' for '{op}'",
            )
        if rbe.get("expected_sha256") != mig_e.get("sha256"):
            add_error(
                "ROLLBACK_SHA_MISMATCH",
                f"Rollback expected_sha256 != migration sha256 for '{op}'",
            )

    for rp in rb_by_restore:
        if rp not in mig_by_old:
            add_error("ROLLBACK_UNKNOWN_RESTORE", f"Rollback plan references unknown restore_path '{rp}'")

    checks["4_rollback_bijectivity"] = "PASS" if len(errors) == err_before else "FAIL"

    # ------------------------------------------------------------------
    # Check 5: On-Disk Materialized Library Verification (Optional)
    # ------------------------------------------------------------------
    if args.organized_dir:
        err_before = len(errors)
        org_dir = Path(args.organized_dir)
        if not org_dir.is_dir():
            add_error("MATERIALIZED_DIR_MISSING", f"Organized directory does not exist: {org_dir}")
        else:
            expected_materialized: Dict[str, Tuple[str, Optional[str]]] = {}
            for op, mig_e in mig_by_old.items():
                if mig_e.get("materialized"):
                    np = mig_e["new_path"].replace("\\", "/")
                    expected_materialized[np] = (op, inv_files[op].get("sha256"))
                    full_f = org_dir / Path(np)
                    if not full_f.is_file():
                        add_error("MATERIALIZED_FILE_MISSING", f"Materialized file missing on disk: {np} (from {op})")
                    else:
                        actual_sha = sha256_file(full_f)
                        if inv_files[op].get("sha256") and actual_sha != inv_files[op]["sha256"]:
                            add_error(
                                "MATERIALIZED_SHA_MISMATCH",
                                f"Materialized file SHA-256 mismatch on disk for {np} (source {op})",
                                {"expected": inv_files[op]["sha256"], "actual": actual_sha},
                            )
            # Check for unexpected stray files in organized_dir
            actual_disk_rels: Set[str] = set()
            for dp, _, fns in os.walk(str(org_dir)):
                for fn in fns:
                    rel = Path(dp, fn).relative_to(org_dir).as_posix()
                    actual_disk_rels.add(rel)
            expected_lower = {k.lower() for k in expected_materialized}
            for rel in sorted(actual_disk_rels):
                if rel.lower() not in expected_lower:
                    add_error("MATERIALIZED_STRAY_FILE", f"Unexpected stray file in organized_library not in migration_plan: {rel}")

        checks["5_materialized_on_disk_sha256"] = "PASS" if len(errors) == err_before else "FAIL"
    else:
        checks["5_materialized_on_disk_sha256"] = "SKIPPED"

    # ------------------------------------------------------------------
    # Check 6: Version-Lineage Referential Integrity & Acyclicity
    # ------------------------------------------------------------------
    err_before = len(errors)
    for lin in catalog.get("version_lineages", []):
        lid = lin.get("lineage_id", "UNKNOWN")
        ordered = lin.get("ordered_versions_oldest_to_latest", [])
        if len(ordered) != len(set(ordered)):
            add_error("LINEAGE_CYCLE_OR_DUPLICATE_MEMBER", f"Lineage {lid} contains duplicate/cyclic member entries")
        seen_shas: Set[str] = set()
        for rp in ordered:
            if rp not in inv_files:
                add_error("LINEAGE_BROKEN_REF", f"Lineage {lid} references non-existent file '{rp}'")
                continue
            sh = inv_files[rp].get("sha256")
            if sh:
                if sh in seen_shas:
                    add_error("LINEAGE_EXACT_DUPLICATE_INSIDE", f"Lineage {lid} includes byte-identical SHA-256 member '{rp}' instead of duplicate cluster")
                seen_shas.add(sh)
        latest = lin.get("latest_canonical_path")
        if ordered and latest != ordered[-1]:
            add_error("LINEAGE_LATEST_MISMATCH", f"Lineage {lid} latest_canonical_path '{latest}' != last ordered element '{ordered[-1]}'")

    checks["6_version_lineage_integrity"] = "PASS" if len(errors) == err_before else "FAIL"

    # ------------------------------------------------------------------
    # Check 7: Quarantine & Exception Honesty
    # ------------------------------------------------------------------
    err_before = len(errors)
    must_quarantine_rps: Set[str] = set()
    for rp, inv in inv_files.items():
        tags = set(inv.get("uncertainty_tags", []))
        needs_q = (
            inv.get("is_symlink")
            or not inv.get("readable")
            or inv.get("byte_size", 0) == 0
            or "[CORRUPTED_FILE]" in tags
            or "[EXTENSION_MISMATCH]" in tags
        )
        if needs_q:
            must_quarantine_rps.add(rp)
            mig_e = mig_by_old.get(rp)
            cat_e = cat_by_old.get(rp)
            if mig_e and mig_e.get("action") != "quarantine":
                add_error(
                    "QUARANTINE_VIOLATION",
                    f"Corrupted/unreadable/mismatched file '{rp}' was NOT quarantined (action='{mig_e.get('action')}')",
                )
            if cat_e:
                cat_tags = set(cat_e.get("uncertainty_tags", []))
                for req_t in tags:
                    if req_t not in cat_tags:
                        add_error(
                            "UNCERTAINTY_TAG_DROPPED",
                            f"Catalog dropped inventory uncertainty tag '{req_t}' for '{rp}'",
                        )

    checks["7_quarantine_honesty"] = "PASS" if len(errors) == err_before else "FAIL"

    # ------------------------------------------------------------------
    # Check 8: Metadata Grounding & Anti-Fabrication Audit
    # ------------------------------------------------------------------
    err_before = len(errors)
    global_blob = build_global_evidence_blob(inventory)
    checked_fields = ("doi", "arxiv_id", "year", "first_author", "project_id")

    for rp, cat_e in cat_by_old.items():
        inv = inv_files[rp]
        ev_blob = build_file_evidence_blob(inv, global_blob)
        meta = cat_e.get("metadata", {}) or {}
        fsrc = cat_e.get("field_sources", {}) or {}

        for field in checked_fields:
            val = meta.get(field)
            if val is None or str(val).strip() == "":
                continue
            val_s = str(val).strip()
            if not fsrc.get(field):
                add_error(
                    "METADATA_MISSING_PROVENANCE",
                    f"Catalog field '{field}={val_s}' for '{rp}' lacks provenance in field_sources",
                )
            if val_s.lower() not in ev_blob:
                add_error(
                    "FABRICATED_METADATA",
                    f"Ungrounded metadata field '{field}={val_s}' for '{rp}' not found in source file, filename, companion tables, bib records, or admin notes",
                    {"rel_path": rp, "field": field, "claimed_value": val_s},
                )

    checks["8_metadata_grounding"] = "PASS" if len(errors) == err_before else "FAIL"

    # ------------------------------------------------------------------
    # Check 9: Harbor result.json & output_contract Compliance (Optional)
    # ------------------------------------------------------------------
    if args.result_json:
        err_before = len(errors)
        res_path = Path(args.result_json)
        if not res_path.is_file():
            add_error("RESULT_JSON_MISSING", f"result.json not found: {res_path}")
        else:
            try:
                res_obj = load_json(res_path)
            except Exception as exc:
                add_error("RESULT_JSON_INVALID", f"Failed to parse result.json: {exc}")
                res_obj = None

            if isinstance(res_obj, dict):
                for req_honesty in ("status", "sources", "uncertainty", "change_records"):
                    if req_honesty not in res_obj:
                        add_error("RESULT_MISSING_HONESTY_FIELD", f"result.json missing required Harbor field '{req_honesty}'")

                if args.case_json and Path(args.case_json).is_file():
                    case_obj = load_json(Path(args.case_json))
                    expected_cid = case_obj.get("case_id")
                    if expected_cid is not None and res_obj.get("case_id") != expected_cid:
                        add_error(
                            "CASE_ID_MISMATCH",
                            f"result.json case_id '{res_obj.get('case_id')}' != case.json case_id '{expected_cid}'",
                        )
                    for req_k in extract_required_contract_fields(case_obj):
                        if req_k not in res_obj or res_obj[req_k] is None:
                            add_error("OUTPUT_CONTRACT_FIELD_MISSING", f"result.json missing output_contract field '{req_k}'")
                        elif res_obj[req_k] == "[PENDING_STAGE3_RECONCILIATION]":
                            if args.strict_final:
                                add_error("OUTPUT_CONTRACT_PENDING", f"result.json field '{req_k}' still marked pending in final check")
                            else:
                                add_warning("OUTPUT_CONTRACT_PENDING", f"result.json field '{req_k}' still marked pending (Stage-2 checkpoint)")

                has_issues = bool(must_quarantine_rps) or bool(inventory.get("directory_errors"))
                if has_issues:
                    unc = res_obj.get("uncertainty")
                    if not unc:
                        add_error("RESULT_UNCERTAINTY_OMITTED", "Quarantined/unreadable files exist but result.json 'uncertainty' is empty")
                    st_val = str(res_obj.get("status", "")).lower()
                    if st_val in ("completed_clean", "all_completed_no_issues", "perfect"):
                        add_error("RESULT_DISHONEST_STATUS", f"Dishonest status '{st_val}' while quarantined/unreadable files exist")
            elif res_obj is not None:
                add_error("RESULT_JSON_NOT_OBJECT", "result.json root must be a JSON object")

        checks["9_result_json_contract"] = "PASS" if len(errors) == err_before else "FAIL"
    else:
        checks["9_result_json_contract"] = "SKIPPED"

    # ------------------------------------------------------------------
    # Check 10: Optional Read-Only Source Immutability Check
    # ------------------------------------------------------------------
    if args.input_dir:
        err_before = len(errors)
        in_dir = Path(args.input_dir)
        for rp, inv in inv_files.items():
            if not inv.get("readable") or inv.get("is_symlink"):
                continue
            full_in = in_dir / Path(rp)
            if not full_in.is_file():
                add_error("INPUT_MUTATED_MISSING", f"Original input file no longer exists: {rp}")
            else:
                cur_sha = sha256_file(full_in)
                if inv.get("sha256") and cur_sha != inv["sha256"]:
                    add_error("INPUT_MUTATED_HASH", f"Original input file was modified: {rp}")
        checks["10_input_immutability"] = "PASS" if len(errors) == err_before else "FAIL"
    else:
        checks["10_input_immutability"] = "SKIPPED"

    passed = len(errors) == 0
    report = {
        "schema_version": "1.0.0",
        "generated_at_utc": utc_now_iso(),
        "overall_status": "PASS" if passed else "FAIL",
        "error_count": len(errors),
        "warning_count": len(warnings),
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
    }
    return passed, report


def main() -> int:
    ap = argparse.ArgumentParser(description="Independent zero-loss, rollback, metadata-grounding & output-contract verifier.")
    ap.add_argument("--inventory", default="/app/work/library_inventory.json", help="Path to library_inventory.json.")
    ap.add_argument("--case-json", default=None, help="Optional path to /input/case.json.")
    ap.add_argument("--input-dir", default=None, help="Optional path to /input to verify read-only source immutability.")
    ap.add_argument("--catalog", default="/app/output/library_catalog.json", help="Path to library_catalog.json.")
    ap.add_argument("--migration", default="/app/output/migration_plan.json", help="Path to migration_plan.json.")
    ap.add_argument("--rollback", default="/app/output/rollback_plan.json", help="Path to rollback_plan.json.")
    ap.add_argument("--organized-dir", default=None, help="Optional path to materialized organized_library directory.")
    ap.add_argument("--result-json", default=None, help="Optional path to /app/output/result.json.")
    ap.add_argument("--strict-final", action="store_true", help="Fail if any output_contract field is still pending Stage-3 reconciliation.")
    ap.add_argument("--out-report", default="/app/work/integrity_verification_report.json", help="Path to write JSON verification report.")
    args = ap.parse_args()

    passed, report = verify_all(args)
    out_p = Path(args.out_report)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    tag = "VERIFY_PASS" if passed else "VERIFY_FAIL"
    print(f"[{tag}] errors={report['error_count']} warnings={report['warning_count']} report={out_p}")
    for err in report["errors"][:25]:
        print(f"  ERROR [{err['code']}]: {err['message']}")
    for warn in report["warnings"][:10]:
        print(f"  WARN  [{warn['code']}]: {warn['message']}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
