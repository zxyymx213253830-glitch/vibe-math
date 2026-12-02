#!/usr/bin/env python3
"""Script 2: Deterministic Research Library Organization, Deduplication,
Version-Lineage Linking, Search Index, Non-Destructive Materializer & Rollback Engine.

Consumes Script 1 outputs (/app/work/library_inventory.json and /app/work/case_brief.json)
plus reusable taxonomy rules (resources/library_taxonomy_rules.json) and produces:
  - /app/output/library_catalog.json
  - /app/output/library_catalog.csv
  - /app/output/migration_plan.json
  - /app/output/rollback_plan.json
  - /app/output/search_index.json
  - /app/output/library_audit_report.md
  - Optional non-destructive organized copy under --materialize <dir>
  - Optional early Harbor checkpoint --init-checkpoint /app/output/result.json

Also supports:
  - Executable bijective rollback verification/execution (--apply-rollback ... [--dry-run])
  - Grounded full-text / metadata query over the organized library (--query "...")

NEVER modifies, overwrites, or deletes files under --input-dir.
"""

import argparse
import csv
import datetime as dt
import difflib
import hashlib
import json
import os
import re
import shutil
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


DEFAULT_RULES_PATH = Path(__file__).resolve().parent.parent / "resources" / "library_taxonomy_rules.json"
CHUNK_SIZE = 65536

GENERIC_STEMS = {
    "readme", "notes", "note", "data", "dataset", "index", "report", "draft",
    "final", "paper", "file", "doc", "document", "table", "figure", "fig",
    "script", "code", "analysis", "summary", "changelog", "manifest", "metadata",
    "catalog", "archive", "backup", "copy", "untitled", "new", "test", "main",
}

MANUSCRIPT_ROLES = {"main_paper", "notes"}
BACKUP_DIR_TOKENS = {"backup", "backups", "bak", "old", "tmp", "temp", "copy", "copies", "dup", "duplicates", "trash", "副本", "备份", "旧版"}


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def load_json(path: Path) -> Dict[str, Any]:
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


def tokenize_text(text: str) -> Set[str]:
    if not text:
        return set()
    norm = unicodedata.normalize("NFKC", text).lower()
    raw_tokens = re.findall(r"[a-z0-9]{2,}|[\u4e00-\u9fff]{2,}", norm)
    stop = {"the", "and", "for", "with", "from", "that", "this", "are", "was", "were", "have", "has", "not", "into", "using", "study", "paper"}
    return {t for t in raw_tokens if t not in stop}


def jaccard(a: Set[str], b: Set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def sanitize_segment(text: str, rules: Dict[str, Any], ascii_only: bool = False, max_len: int = 80) -> str:
    nc = rules.get("naming_convention", {})
    forb = nc.get("forbidden_filename_chars_regex", r'[<>:"/\\|?*\x00-\x1f]')
    s = unicodedata.normalize("NFKC", text or "").strip()
    s = re.sub(forb, "_", s)
    s = re.sub(r"\s+", "_", s)
    if ascii_only or nc.get("ascii_only", False):
        s = s.encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"_+", "_", s).strip("._-")
    if not s:
        s = "unnamed"
    if len(s) > max_len:
        s = s[:max_len].rstrip("._-")
    return s or "unnamed"


def make_short_title(title: Optional[str], fallback_stem: str, rules: Dict[str, Any], ascii_only: bool) -> str:
    max_chars = int(rules.get("naming_convention", {}).get("max_short_title_chars", 48))
    src = title if title else fallback_stem
    # Remove leading/trailing punctuation and keep readable Camel/Underscore words
    words = re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff]+", unicodedata.normalize("NFKC", src))
    if not words:
        return sanitize_segment(fallback_stem, rules, ascii_only=ascii_only, max_len=max_chars)
    # Drop filler words only when title is long
    stop = {"a", "an", "the", "of", "in", "on", "for", "to", "and", "with", "by", "at", "from"}
    if len(words) > 5:
        kept = [w for i, w in enumerate(words) if i == 0 or w.lower() not in stop]
        if kept:
            words = kept
    joined = "_".join(words[:8])
    return sanitize_segment(joined, rules, ascii_only=ascii_only, max_len=max_chars)


def match_file_reference(ref: str, files_by_rel: Dict[str, Dict[str, Any]], files_by_name: Dict[str, List[str]]) -> Optional[str]:
    if not ref:
        return None
    norm = ref.replace("\\", "/").strip().lstrip("./")
    if norm in files_by_rel:
        return norm
    # Case-insensitive exact rel_path
    norm_l = norm.lower()
    for rp in files_by_rel:
        if rp.lower() == norm_l:
            return rp
    base = Path(norm).name
    cands = files_by_name.get(base.lower(), [])
    if len(cands) == 1:
        return cands[0]
    # Suffix match on path segments
    suffix_matches = [rp for rp in files_by_rel if rp.lower().endswith("/" + norm_l)]
    if len(suffix_matches) == 1:
        return suffix_matches[0]
    return None


def enrich_metadata_and_relations(
    inventory: Dict[str, Any],
) -> Tuple[
    Dict[str, Dict[str, Any]],
    List[Dict[str, str]],
    List[Dict[str, str]],
    List[Dict[str, str]],
    Set[str],
    Set[str],
]:
    """Enrich file metadata from companion tables, BibTeX/RIS records, and admin notes.

    Returns:
      records_by_rel: enriched mutable per-file dicts
      supersedes_edges: [{"newer": rpA, "older": rpB, "source": locator}]
      alias_edges: [{"file_a": rpA, "file_b": rpB, "source": locator}]
      parent_edges: [{"child": rpC, "parent": rpP, "source": locator}]
      admin_canonical_set: set of rel_paths explicitly declared canonical
      admin_deprecated_set: set of rel_paths explicitly declared deprecated
    """
    records_by_rel: Dict[str, Dict[str, Any]] = {}
    files_by_name: Dict[str, List[str]] = defaultdict(list)
    files_by_sha: Dict[str, List[str]] = defaultdict(list)

    for raw in inventory.get("files", []):
        rec = json.loads(json.dumps(raw))  # deep copy
        rec.setdefault("metadata", {})
        rec.setdefault("field_sources", {})
        rec.setdefault("uncertainty_tags", [])
        rec["aliases"] = []
        rec["companion_links"] = []
        rec["admin_note_refs"] = []
        rp = rec["rel_path"]
        records_by_rel[rp] = rec
        files_by_name[rec["filename"].lower()].append(rp)
        if rec.get("sha256"):
            files_by_sha[rec["sha256"]].append(rp)

    supersedes_edges: List[Dict[str, str]] = []
    alias_edges: List[Dict[str, str]] = []
    parent_edges: List[Dict[str, str]] = []
    admin_canonical_set: Set[str] = set()
    admin_deprecated_set: Set[str] = set()

    def apply_meta(rec: Dict[str, Any], key: str, val: Optional[str], source: str, overwrite_filename_cue: bool = True) -> None:
        if not val:
            return
        cleaned = re.sub(r"\s+", " ", str(val)).strip()
        if not cleaned:
            return
        existing = rec["metadata"].get(key)
        existing_src = rec["field_sources"].get(key, "")
        if not existing or (overwrite_filename_cue and existing_src.startswith("filename_cue")):
            rec["metadata"][key] = cleaned
            rec["field_sources"][key] = source

    # 1. Companion tables & alias maps
    for comp in inventory.get("companion_records", []):
        locator = comp.get("locator", comp.get("source_file", "companion"))
        fields = comp.get("fields", {})
        source_tag = f"companion_table:{locator}"

        # Resolve primary target file for this row
        target_rp: Optional[str] = None
        for k in ("rel_path", "path", "source_path", "old_path", "file", "filename", "file_name", "canonical_file", "canonical_name"):
            if fields.get(k):
                target_rp = match_file_reference(fields[k], records_by_rel, files_by_name)
                if target_rp:
                    break
        if not target_rp and fields.get("sha256"):
            cands = files_by_sha.get(fields["sha256"].lower(), [])
            if len(cands) == 1:
                target_rp = cands[0]

        alias_val = fields.get("alias") or fields.get("aliases") or fields.get("original_name") or fields.get("alias_file")
        alias_rp = match_file_reference(alias_val, records_by_rel, files_by_name) if alias_val else None

        if target_rp and alias_rp and target_rp != alias_rp:
            alias_edges.append({"file_a": target_rp, "file_b": alias_rp, "source": source_tag})
            records_by_rel[target_rp]["aliases"].append(alias_rp)
            records_by_rel[alias_rp]["aliases"].append(target_rp)
        elif target_rp and alias_val:
            records_by_rel[target_rp]["aliases"].append(alias_val)

        active_rp = target_rp or alias_rp
        if not active_rp:
            continue
        rec = records_by_rel[active_rp]
        rec["companion_links"].append(locator)

        field_map = {
            "title": ("title", "paper_title", "doc_title"),
            "authors": ("authors", "author"),
            "first_author": ("first_author",),
            "year": ("year", "pub_year", "publication_year"),
            "doi": ("doi",),
            "arxiv_id": ("arxiv_id", "arxiv"),
            "project_id": ("project_id", "project", "grant_id", "project_code"),
            "instrument_model": ("instrument_model", "instrument", "device"),
            "sample_id": ("sample_id", "sample"),
            "retention_policy": ("retention_policy", "retention", "retention_period"),
            "access_scope": ("access_scope", "permissions", "permission", "confidentiality"),
            "origin": ("origin", "source_lab", "provenance", "source"),
        }
        for target_field, cand_keys in field_map.items():
            for ck in cand_keys:
                if fields.get(ck):
                    apply_meta(rec, target_field, fields[ck], source_tag)
                    break

        if rec["metadata"].get("authors") and not rec["metadata"].get("first_author"):
            first = re.split(r"\s+and\s+|[;；、,]", rec["metadata"]["authors"], maxsplit=1)[0].strip()
            toks = first.split()
            if toks:
                apply_meta(rec, "first_author", toks[-1], source_tag)

        # Explicit supersedes / parent / status fields in companion table
        if fields.get("supersedes"):
            older_rp = match_file_reference(fields["supersedes"], records_by_rel, files_by_name)
            if older_rp and older_rp != active_rp:
                supersedes_edges.append({"newer": active_rp, "older": older_rp, "source": source_tag})
        if fields.get("parent_file") or fields.get("parent"):
            p_rp = match_file_reference(fields.get("parent_file") or fields.get("parent", ""), records_by_rel, files_by_name)
            if p_rp and p_rp != active_rp:
                parent_edges.append({"child": active_rp, "parent": p_rp, "source": source_tag})
        status_val = (fields.get("status") or fields.get("version_status") or "").lower()
        if status_val in ("canonical", "official", "published_canonical", "active_canonical"):
            admin_canonical_set.add(active_rp)
        elif status_val in ("deprecated", "obsolete", "superseded", "archived"):
            admin_deprecated_set.add(active_rp)

    # 2. BibTeX / RIS enrichment
    for bib in inventory.get("bib_records", []):
        source_tag = f"bib_ris_entry:{bib.get('source_file')}:{bib.get('entry_key', 'entry')}"
        b_doi = (bib.get("doi") or "").lower()
        b_arxiv = (bib.get("arxiv_id") or "").lower()
        b_author = (bib.get("first_author") or "").lower()
        b_year = str(bib.get("year") or "")
        b_title_toks = tokenize_text(bib.get("title") or "")
        for rp, rec in records_by_rel.items():
            if rec.get("artifact_role") not in ("main_paper", "supplement", "notes"):
                continue
            m = rec["metadata"]
            matched = False
            if b_doi and (m.get("doi") or "").lower() == b_doi:
                matched = True
            elif b_arxiv and (m.get("arxiv_id") or "").lower() == b_arxiv:
                matched = True
            elif bib.get("file_ref") and match_file_reference(bib["file_ref"], records_by_rel, files_by_name) == rp:
                matched = True
            elif b_author and b_year and (m.get("first_author") or "").lower() == b_author and str(m.get("year") or "") == b_year:
                stem_toks = tokenize_text(rec["normalized_work_stem"] + " " + (m.get("title") or ""))
                if not b_title_toks or jaccard(b_title_toks, stem_toks) >= 0.25:
                    matched = True
            if matched:
                for k in ("title", "authors", "first_author", "year", "doi", "arxiv_id"):
                    apply_meta(rec, k, bib.get(k), source_tag)

    # 3. Administrative version notes
    for note in inventory.get("admin_notes", []):
        locator = note.get("locator", note.get("source_file", "admin_note"))
        source_tag = f"admin_note:{locator}"
        rels = set(note.get("relations", []))
        resolved_refs: List[str] = []
        for fref in note.get("file_refs", []):
            rp = match_file_reference(fref, records_by_rel, files_by_name)
            if rp and rp not in resolved_refs:
                resolved_refs.append(rp)
                records_by_rel[rp]["admin_note_refs"].append(locator)

        if "supersedes" in rels and len(resolved_refs) >= 2:
            supersedes_edges.append({"newer": resolved_refs[0], "older": resolved_refs[1], "source": source_tag})
        if "superseded_by" in rels and len(resolved_refs) >= 2:
            supersedes_edges.append({"newer": resolved_refs[1], "older": resolved_refs[0], "source": source_tag})
        if "alias_of" in rels and len(resolved_refs) >= 2:
            alias_edges.append({"file_a": resolved_refs[0], "file_b": resolved_refs[1], "source": source_tag})
            records_by_rel[resolved_refs[0]]["aliases"].append(resolved_refs[1])
            records_by_rel[resolved_refs[1]]["aliases"].append(resolved_refs[0])
        if "supplement_of" in rels and len(resolved_refs) >= 2:
            parent_edges.append({"child": resolved_refs[0], "parent": resolved_refs[1], "source": source_tag})
        if "canonical" in rels and len(resolved_refs) == 1:
            admin_canonical_set.add(resolved_refs[0])
        if "deprecated" in rels and len(resolved_refs) == 1:
            admin_deprecated_set.add(resolved_refs[0])

    # Deduplicate alias lists
    for rec in records_by_rel.values():
        rec["aliases"] = list(dict.fromkeys(rec["aliases"]))
        rec["companion_links"] = list(dict.fromkeys(rec["companion_links"]))
        rec["admin_note_refs"] = list(dict.fromkeys(rec["admin_note_refs"]))

    return records_by_rel, supersedes_edges, alias_edges, parent_edges, admin_canonical_set, admin_deprecated_set


def identify_quarantine_reason(rec: Dict[str, Any], rules: Dict[str, Any]) -> Optional[Tuple[str, str]]:
    """Return (subfolder, rationale) if file MUST be quarantined, else None."""
    qc = rules.get("quarantine_criteria", {})
    tags = set(rec.get("uncertainty_tags", []))
    if rec.get("is_symlink") or "[SYMLINK_NOT_FOLLOWED]" in tags:
        sub = qc.get("broken_or_unfollowed_symlink", {}).get("subfolder", "symlinks")
        return sub, f"Symbolic link not followed ({rec.get('symlink_target', 'unknown')})"
    if not rec.get("readable") or "[PERMISSION_DENIED]" in tags:
        sub = qc.get("permission_denied", {}).get("subfolder", "permission_denied_unreadable")
        return sub, f"Unreadable / permission denied ({rec.get('read_error', 'permission error')})"
    if rec.get("byte_size", 0) == 0:
        sub = qc.get("zero_byte_file", {}).get("subfolder", "zero_byte_or_corrupted")
        return sub, "Zero-byte file quarantined to prevent silent loss or false deduplication"
    if rec.get("hygiene_status") == "unsafe_archive_path_traversal":
        sub = qc.get("unsafe_archive_path_traversal", {}).get("subfolder", "unsafe_archives")
        return sub, "Archive contains unsafe path traversal entries; preserved intact without extraction"
    if "[EXTENSION_MISMATCH]" in tags:
        sub = qc.get("extension_magic_mismatch", {}).get("subfolder", "extension_mismatch")
        return sub, f"Extension '{rec.get('extension')}' disagrees with detected magic '{rec.get('detected_magic')}'"
    if "[CORRUPTED_FILE]" in tags:
        sub = qc.get("corrupted_binary_or_unparseable_header", {}).get("subfolder", "zero_byte_or_corrupted")
        return sub, f"Corrupted or malformed file ({rec.get('hygiene_status')})"
    return None


def duplicate_primary_sort_key(
    rec: Dict[str, Any],
    admin_canonical_set: Set[str],
) -> Tuple[Any, ...]:
    parts = [p.lower() for p in Path(rec["rel_path"]).parts[:-1]]
    in_backup_dir = any(tok in p for p in parts for tok in BACKUP_DIR_TOKENS)
    is_copy_name = bool(rec.get("version_cues", {}).get("is_copy_name", False))
    is_admin_canon = rec["rel_path"] in admin_canonical_set
    has_companion = bool(rec.get("companion_links"))
    return (
        0 if is_admin_canon else 1,
        1 if in_backup_dir else 0,
        1 if is_copy_name else 0,
        0 if has_companion else 1,
        rec.get("depth", 0),
        len(rec["rel_path"]),
        rec["rel_path"],
    )


def compute_stage_rank(rec: Dict[str, Any], rules: Dict[str, Any]) -> Tuple[int, str]:
    rank_map = rules.get("version_lineage_rules", {}).get("stage_rank", {})
    vc = rec.get("version_cues", {})
    stages = list(vc.get("stages_filename", [])) + list(vc.get("stages_content", []))
    if not stages:
        return 0, "none"
    best_stage = max(stages, key=lambda s: rank_map.get(s, 0))
    return int(rank_map.get(best_stage, 0)), best_stage


def compute_text_diff_summary(older_rec: Dict[str, Any], newer_rec: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    old_txt = (older_rec.get("searchable_excerpt") or "").strip()
    new_txt = (newer_rec.get("searchable_excerpt") or "").strip()
    if not old_txt or not new_txt:
        return None
    old_lines = old_txt.splitlines()
    new_lines = new_txt.splitlines()
    diff_lines = list(difflib.unified_diff(old_lines, new_lines, lineterm="", n=0))
    added = [l[1:].strip() for l in diff_lines if l.startswith("+") and not l.startswith("+++") and l[1:].strip()]
    removed = [l[1:].strip() for l in diff_lines if l.startswith("-") and not l.startswith("---") and l[1:].strip()]
    ratio = round(difflib.SequenceMatcher(None, old_txt[:2000], new_txt[:2000]).ratio(), 4)
    return {
        "from_path": older_rec["rel_path"],
        "to_path": newer_rec["rel_path"],
        "text_similarity_ratio": ratio,
        "lines_added_in_excerpt": len(added),
        "lines_removed_in_excerpt": len(removed),
        "sample_added_lines": added[:3],
        "sample_removed_lines": removed[:3],
    }


def role_family(role: str) -> str:
    if role in ("main_paper", "notes"):
        return "document"
    if role in ("dataset", "instrument_raw"):
        return "data"
    return role


def reconstruct_version_lineages(
    eligible_rps: List[str],
    records_by_rel: Dict[str, Dict[str, Any]],
    supersedes_edges: List[Dict[str, str]],
    alias_edges: List[Dict[str, str]],
    admin_canonical_set: Set[str],
    admin_deprecated_set: Set[str],
    rules: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """Group distinct-SHA-256 files representing versions of the same work and order them."""
    eligible_set = set(eligible_rps)
    parent_uf = {rp: rp for rp in eligible_rps}
    pair_reasons: Dict[Tuple[str, str], List[str]] = defaultdict(list)

    def find(x: str) -> str:
        while parent_uf[x] != x:
            parent_uf[x] = parent_uf[parent_uf[x]]
            x = parent_uf[x]
        return x

    def union(a: str, b: str, reason: str) -> None:
        if a not in eligible_set or b not in eligible_set or a == b:
            return
        key = (min(a, b), max(a, b))
        if reason not in pair_reasons[key]:
            pair_reasons[key].append(reason)
        ra, rb = find(a), find(b)
        if ra != rb:
            if ra < rb:
                parent_uf[rb] = ra
            else:
                parent_uf[ra] = rb

    # 1. Explicit supersedes and alias edges
    for edge in supersedes_edges:
        if edge["newer"] in eligible_set and edge["older"] in eligible_set:
            union(edge["newer"], edge["older"], f"explicit_supersedes:{edge['source']}")
    for edge in alias_edges:
        if edge["file_a"] in eligible_set and edge["file_b"] in eligible_set:
            union(edge["file_a"], edge["file_b"], f"explicit_alias:{edge['source']}")

    # 2. Shared DOI, arXiv base ID, normalized_work_stem, or (first_author, normalized_title)
    by_doi: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    by_arxiv: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    by_stem: Dict[Tuple[str, str], List[str]] = defaultdict(list)
    by_author_title: Dict[Tuple[str, str, str], List[str]] = defaultdict(list)

    for rp in sorted(eligible_rps):
        rec = records_by_rel[rp]
        rf = role_family(rec.get("artifact_role", "other"))
        m = rec.get("metadata", {})
        if m.get("doi"):
            by_doi[(rf, m["doi"].lower())].append(rp)
        if m.get("arxiv_id"):
            by_arxiv[(rf, m["arxiv_id"].lower())].append(rp)
        stem = rec.get("normalized_work_stem", "")
        if stem and len(stem) >= 3:
            by_stem[(rf, stem)].append(rp)
        fa = (m.get("first_author") or "").lower().strip()
        ti = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", (m.get("title") or "").lower())
        if fa and len(ti) >= 10:
            by_author_title[(rf, fa, ti)].append(rp)

    for (_, doi_val), group in by_doi.items():
        for other in group[1:]:
            union(group[0], other, f"shared_doi:{doi_val}")

    for (_, ax_val), group in by_arxiv.items():
        for other in group[1:]:
            union(group[0], other, f"shared_arxiv:{ax_val}")

    for (_, _, _), group in by_author_title.items():
        for other in group[1:]:
            union(group[0], other, "shared_author_and_title")

    for (rf, stem), group in by_stem.items():
        if len(group) < 2:
            continue
        is_generic = stem in GENERIC_STEMS
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                a, b = group[i], group[j]
                ra, rb = records_by_rel[a], records_by_rel[b]
                if is_generic:
                    # Require non-trivial content overlap before linking generic stems like notes.md
                    ta = tokenize_text(ra.get("searchable_excerpt", ""))
                    tb = tokenize_text(rb.get("searchable_excerpt", ""))
                    if jaccard(ta, tb) < 0.25:
                        continue
                union(a, b, f"normalized_work_stem:{stem}")

    # Collect multi-file components (distinct SHA-256 versions of same work)
    comps: Dict[str, List[str]] = defaultdict(list)
    for rp in eligible_rps:
        comps[find(rp)].append(rp)

    multi_comps = [sorted(v) for v in comps.values() if len(v) >= 2]
    multi_comps.sort(key=lambda grp: grp[0])

    lineages_out: List[Dict[str, Any]] = []
    lineage_info_by_rp: Dict[str, Dict[str, Any]] = {}

    for idx, members in enumerate(multi_comps, start=1):
        lineage_id = f"LIN-{idx:03d}"
        member_set = set(members)

        # Build explicit directed edges within this lineage: older -> newer
        adj: Dict[str, Set[str]] = defaultdict(set)
        edge_sources: List[str] = []
        for edge in supersedes_edges:
            if edge["newer"] in member_set and edge["older"] in member_set:
                adj[edge["older"]].add(edge["newer"])
                edge_sources.append(edge["source"])

        def rank_tuple(rp: str) -> Tuple[Any, ...]:
            rec = records_by_rel[rp]
            vc = rec.get("version_cues", {})
            stage_rank, _ = compute_stage_rank(rec, rules)
            is_dep = rp in admin_deprecated_set or "deprecated" in vc.get("stages_filename", []) or "backup" in vc.get("stages_filename", [])
            is_canon = rp in admin_canonical_set
            semver_t = tuple(vc.get("semver_tuple", []))
            date_c = vc.get("date_cue") or ""
            mtime = rec.get("mtime_utc") or ""
            return (
                0 if is_dep else 1,
                1 if is_canon else 0,
                stage_rank,
                semver_t,
                date_c,
                mtime,
                rp,
            )

        # Topological sort respecting explicit supersedes edges, breaking ties with rank_tuple
        indeg = {m: 0 for m in members}
        for u, vs in adj.items():
            for v in vs:
                indeg[v] += 1

        ordered: List[str] = []
        remaining = set(members)
        cycle_detected = False
        while remaining:
            ready = [m for m in remaining if indeg[m] == 0]
            if not ready:
                cycle_detected = True
                ready = list(remaining)
            ready.sort(key=rank_tuple)
            pick = ready[0]
            ordered.append(pick)
            remaining.remove(pick)
            for nxt in adj.get(pick, set()):
                if nxt in indeg:
                    indeg[nxt] = max(0, indeg[nxt] - 1)

        # Assess ordering ambiguity
        ambiguous_pairs: List[Tuple[str, str]] = []
        if cycle_detected:
            ambiguous_pairs.append((ordered[0], ordered[-1]))
        else:
            for a, b in zip(ordered, ordered[1:]):
                if b in adj.get(a, set()):
                    continue
                ra_sig = rank_tuple(a)[:5]  # exclude mtime & rel_path
                rb_sig = rank_tuple(b)[:5]
                if ra_sig == rb_sig:
                    ambiguous_pairs.append((a, b))

        is_ambiguous = bool(ambiguous_pairs)
        if is_ambiguous:
            for rp in ordered:
                if "[AMBIGUOUS_VERSION]" not in records_by_rel[rp]["uncertainty_tags"]:
                    records_by_rel[rp]["uncertainty_tags"].append("[AMBIGUOUS_VERSION]")

        # Compute pairwise text diffs along ordered chain
        diffs: List[Dict[str, Any]] = []
        for a, b in zip(ordered, ordered[1:]):
            dsum = compute_text_diff_summary(records_by_rel[a], records_by_rel[b])
            if dsum:
                diffs.append(dsum)

        latest_rp = ordered[-1]
        reasons_collected: List[str] = []
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                key = (min(members[i], members[j]), max(members[i], members[j]))
                for r in pair_reasons.get(key, []):
                    if r not in reasons_collected:
                        reasons_collected.append(r)

        work_key = (
            records_by_rel[latest_rp]["metadata"].get("doi")
            or records_by_rel[latest_rp]["metadata"].get("arxiv_id")
            or records_by_rel[latest_rp]["normalized_work_stem"]
        )
        ordering_basis = (
            "explicit_admin_supersedes_and_stage_rank"
            if edge_sources
            else ("ambiguous_mtime_or_path_tiebreak" if is_ambiguous else "stage_rank_and_semver_and_date")
        )

        lineage_entry = {
            "lineage_id": lineage_id,
            "work_key": work_key,
            "member_count": len(ordered),
            "ordered_versions_oldest_to_latest": ordered,
            "latest_canonical_path": latest_rp,
            "linkage_reasons": reasons_collected,
            "ordering_basis": ordering_basis,
            "ordering_confidence": "ambiguous" if is_ambiguous else ("high" if edge_sources else "medium"),
            "ambiguous_pairs": [[a, b] for a, b in ambiguous_pairs],
            "diff_summaries": diffs,
        }
        lineages_out.append(lineage_entry)

        for pos, rp in enumerate(ordered):
            lineage_info_by_rp[rp] = {
                "lineage_id": lineage_id,
                "version_rank_in_lineage": pos + 1,
                "lineage_size": len(ordered),
                "is_latest_canonical": (rp == latest_rp),
                "predecessor_path": ordered[pos - 1] if pos > 0 else None,
                "successor_path": ordered[pos + 1] if pos + 1 < len(ordered) else None,
                "supersedes_paths": ordered[:pos],
                "ordering_basis": ordering_basis,
            }

    return lineages_out, lineage_info_by_rp


def build_parent_child_bundles(
    records_by_rel: Dict[str, Dict[str, Any]],
    duplicate_secondaries: Set[str],
    quarantined_set: Set[str],
    lineage_info_by_rp: Dict[str, Dict[str, Any]],
    explicit_parent_edges: List[Dict[str, str]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, str]]]:
    """Link supplements, datasets, code, figures, and notes to parent canonical main papers."""
    # Candidate parents: canonical main papers (not quarantined, not duplicate secondary, not superseded older version)
    parents: List[str] = []
    for rp, rec in sorted(records_by_rel.items()):
        if rp in duplicate_secondaries or rp in quarantined_set:
            continue
        linfo = lineage_info_by_rp.get(rp)
        if linfo and not linfo["is_latest_canonical"]:
            continue
        if rec.get("artifact_role") == "main_paper":
            parents.append(rp)

    parent_set = set(parents)
    bundle_children: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
    child_link_map: Dict[str, Dict[str, str]] = {}

    # 1. Explicit parent edges from companion tables or admin notes
    for edge in explicit_parent_edges:
        ch, pa = edge["child"], edge["parent"]
        if ch in quarantined_set or ch in duplicate_secondaries:
            continue
        # If parent was an older version or duplicate, redirect to its canonical latest if known
        if pa in lineage_info_by_rp and not lineage_info_by_rp[pa]["is_latest_canonical"]:
            lid = lineage_info_by_rp[pa]["lineage_id"]
            for cand_p in parents:
                if lineage_info_by_rp.get(cand_p, {}).get("lineage_id") == lid:
                    pa = cand_p
                    break
        if pa in parent_set and ch != pa and ch not in child_link_map:
            bundle_children[pa].append((ch, f"explicit:{edge['source']}"))
            child_link_map[ch] = {"parent_rel_path": pa, "link_basis": f"explicit:{edge['source']}"}

    # Index parents by DOI, arXiv ID, parent_match_stem, and unique (first_author, year)
    parent_by_doi: Dict[str, str] = {}
    parent_by_arxiv: Dict[str, str] = {}
    parent_by_stem: Dict[str, str] = {}
    parent_by_ay: Dict[Tuple[str, str], List[str]] = defaultdict(list)

    for pa in parents:
        rec = records_by_rel[pa]
        m = rec.get("metadata", {})
        if m.get("doi"):
            parent_by_doi[m["doi"].lower()] = pa
        if m.get("arxiv_id"):
            parent_by_arxiv[m["arxiv_id"].lower()] = pa
        pstem = rec.get("parent_match_stem", "")
        if pstem and len(pstem) >= 4 and pstem not in GENERIC_STEMS:
            parent_by_stem[pstem] = pa
        if m.get("first_author") and m.get("year"):
            parent_by_ay[(m["first_author"].lower(), str(m["year"]))].append(pa)

    # 2. Automatic matching for remaining child roles
    child_roles = {"supplement", "dataset", "instrument_raw", "code", "figure", "notes", "bibliography"}
    for rp, rec in sorted(records_by_rel.items()):
        if rp in parent_set or rp in quarantined_set or rp in duplicate_secondaries or rp in child_link_map:
            continue
        if rec.get("artifact_role") not in child_roles:
            continue
        m = rec.get("metadata", {})
        matched_pa: Optional[str] = None
        basis = ""

        if m.get("doi") and m["doi"].lower() in parent_by_doi:
            matched_pa = parent_by_doi[m["doi"].lower()]
            basis = f"shared_doi:{m['doi']}"
        elif m.get("arxiv_id") and m["arxiv_id"].lower() in parent_by_arxiv:
            matched_pa = parent_by_arxiv[m["arxiv_id"].lower()]
            basis = f"shared_arxiv:{m['arxiv_id']}"
        else:
            cstem = rec.get("parent_match_stem", "")
            if cstem and cstem in parent_by_stem:
                matched_pa = parent_by_stem[cstem]
                basis = f"shared_parent_stem:{cstem}"
            elif cstem and len(cstem) >= 4:
                # Prefix match e.g. chen2024_thermal_data -> chen2024_thermal
                for pstem, pa in sorted(parent_by_stem.items(), key=lambda kv: -len(kv[0])):
                    if len(pstem) >= 5 and (cstem.startswith(pstem + "_") or pstem.startswith(cstem + "_")):
                        matched_pa = pa
                        basis = f"prefix_stem_match:{pstem}"
                        break
            if not matched_pa and m.get("first_author") and m.get("year"):
                cands = parent_by_ay.get((m["first_author"].lower(), str(m["year"])), [])
                if len(cands) == 1:
                    matched_pa = cands[0]
                    basis = f"unique_author_year:{m['first_author']}_{m['year']}"

        if matched_pa:
            bundle_children[matched_pa].append((rp, basis))
            child_link_map[rp] = {"parent_rel_path": matched_pa, "link_basis": basis}

    bundles_out: List[Dict[str, Any]] = []
    for idx, pa in enumerate(sorted(bundle_children.keys()), start=1):
        bid = f"BND-{idx:03d}"
        children_entries = bundle_children[pa]
        bundles_out.append({
            "bundle_id": bid,
            "parent_rel_path": pa,
            "children": [{"rel_path": ch, "artifact_role": records_by_rel[ch]["artifact_role"], "link_basis": b} for ch, b in children_entries],
        })
        for ch, _ in children_entries:
            child_link_map[ch]["bundle_id"] = bid
        child_link_map[pa] = {"bundle_id": bid, "parent_rel_path": pa, "link_basis": "bundle_parent"}

    return bundles_out, child_link_map


def build_canonical_filename(
    rec: Dict[str, Any],
    rules: Dict[str, Any],
    lineage_info: Optional[Dict[str, Any]],
    ascii_only: bool,
) -> str:
    nc = rules.get("naming_convention", {})
    ext = rec.get("extension", "")
    role = rec.get("artifact_role", "other")
    role_suffix = nc.get("role_suffix_map", {}).get(role, "")
    m = rec.get("metadata", {})
    vc = rec.get("version_cues", {})

    # Determine honest version suffix from real cues or lineage position
    version_suffix = ""
    if vc.get("semver"):
        version_suffix = f"_v{vc['semver']}"
    elif vc.get("stages_filename"):
        version_suffix = f"_{vc['stages_filename'][0]}"
    elif lineage_info:
        version_suffix = f"_v{lineage_info['version_rank_in_lineage']}"

    has_bib_anchor = bool(m.get("year") or m.get("first_author") or m.get("title"))
    preserve_stem_roles = {"admin_note", "alias_map", "companion_metadata", "archive"}

    if role in preserve_stem_roles or not has_bib_anchor:
        base_stem = sanitize_segment(Path(rec["filename"]).stem, rules, ascii_only=ascii_only, max_len=80)
        cand = f"{base_stem}{ext}"
    else:
        yr = sanitize_segment(m["year"], rules, ascii_only=True, max_len=10) if m.get("year") else nc.get("fallback_year_token", "UNDATED")
        author = sanitize_segment(m["first_author"], rules, ascii_only=ascii_only, max_len=24) if m.get("first_author") else nc.get("fallback_author_token", "UnknownAuthor")
        fb_stem = rec.get("normalized_work_stem") or Path(rec["filename"]).stem
        if not m.get("title"):
            if m.get("year"):
                fb_stem = re.sub(r"^" + re.escape(str(m["year"])) + r"[_\-\s]+", "", fb_stem, flags=re.IGNORECASE)
            if m.get("first_author"):
                fb_stem = re.sub(r"^" + re.escape(str(m["first_author"])) + r"[_\-\s]+", "", fb_stem, flags=re.IGNORECASE)
            if m.get("year"):
                fb_stem = re.sub(r"^" + re.escape(str(m["year"])) + r"[_\-\s]+", "", fb_stem, flags=re.IGNORECASE)
            fb_stem = fb_stem.strip("_- ") or (rec.get("normalized_work_stem") or Path(rec["filename"]).stem)
        short_title = make_short_title(m.get("title"), fb_stem, rules, ascii_only)
        # Avoid duplicate role suffix if already at end of short_title
        if role_suffix and short_title.lower().endswith(role_suffix.lower()):
            role_suffix_use = ""
        else:
            role_suffix_use = role_suffix
        # Avoid duplicate version suffix if already at end of short_title
        if version_suffix and short_title.lower().endswith(version_suffix.lower()):
            version_suffix_use = ""
        else:
            version_suffix_use = version_suffix
        cand = f"{yr}_{author}_{short_title}{role_suffix_use}{version_suffix_use}{ext}"

    max_fn = int(nc.get("max_filename_chars", 120))
    if len(cand) > max_fn:
        stem_part = cand[: len(cand) - len(ext)]
        stem_part = stem_part[: max(16, max_fn - len(ext))].rstrip("._-")
        cand = stem_part + ext
    return cand


def allocate_unique_path(
    desired_rel: str,
    sha256_hex: Optional[str],
    used_lower: Set[str],
    rules: Dict[str, Any],
) -> Tuple[str, bool]:
    norm = desired_rel.replace("\\", "/").lstrip("/")
    if norm.lower() not in used_lower:
        used_lower.add(norm.lower())
        return norm, False

    p = Path(norm)
    parent = p.parent.as_posix()
    stem = p.stem
    ext = p.suffix
    sha8 = (sha256_hex or "00000000")[:8]
    idx = 2
    while True:
        suffix = f"__c{idx}_h{sha8}"
        cand_name = f"{stem}{suffix}{ext}"
        cand_rel = f"{parent}/{cand_name}" if parent and parent != "." else cand_name
        if cand_rel.lower() not in used_lower:
            used_lower.add(cand_rel.lower())
            return cand_rel, True
        idx += 1


def flag_missing_metadata(rec: Dict[str, Any]) -> List[str]:
    role = rec.get("artifact_role", "other")
    m = rec.get("metadata", {})
    missing: List[str] = []
    if role == "main_paper":
        for k in ("title", "first_author", "year"):
            if not m.get(k):
                missing.append(k)
    elif role in ("supplement", "dataset", "instrument_raw", "code"):
        if not m.get("title") and not m.get("project_id") and not m.get("doi"):
            missing.append("title_or_project_id")
        if not m.get("year"):
            missing.append("year")
    elif role in ("notes", "figure", "other"):
        if not m.get("title") and not m.get("year"):
            missing.append("title_and_year")
    if missing and "[MISSING_METADATA]" not in rec["uncertainty_tags"]:
        rec["uncertainty_tags"].append("[MISSING_METADATA]")
    return missing


def build_search_index(catalog_entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    inverted: Dict[str, List[str]] = defaultdict(list)
    by_doi: Dict[str, List[str]] = defaultdict(list)
    by_arxiv: Dict[str, List[str]] = defaultdict(list)
    by_alias: Dict[str, List[str]] = defaultdict(list)
    by_project: Dict[str, List[str]] = defaultdict(list)

    for entry in catalog_entries:
        rp = entry["old_path"]
        m = entry.get("metadata", {})
        if m.get("doi"):
            by_doi[m["doi"].lower()].append(rp)
        if m.get("arxiv_id"):
            by_arxiv[m["arxiv_id"].lower()].append(rp)
        if m.get("project_id"):
            by_project[m["project_id"].lower()].append(rp)
        for al in entry.get("aliases", []):
            by_alias[al.lower()].append(rp)

        blob = " ".join([
            entry["old_path"],
            entry["new_path"],
            str(m.get("title") or ""),
            str(m.get("authors") or ""),
            str(m.get("year") or ""),
            str(m.get("doi") or ""),
            str(m.get("arxiv_id") or ""),
            str(m.get("project_id") or ""),
            str(m.get("instrument_model") or ""),
            entry.get("searchable_excerpt", "")[:1200],
        ])
        for tok in sorted(tokenize_text(blob)):
            if len(inverted[tok]) < 200:
                inverted[tok].append(rp)

    return {
        "schema_version": "1.0.0",
        "generated_at_utc": utc_now_iso(),
        "document_count": len(catalog_entries),
        "token_count": len(inverted),
        "by_doi": dict(sorted(by_doi.items())),
        "by_arxiv_id": dict(sorted(by_arxiv.items())),
        "by_project_id": dict(sorted(by_project.items())),
        "by_alias": dict(sorted(by_alias.items())),
        "inverted_index": dict(sorted(inverted.items())),
    }


def render_audit_report(
    case_id: Optional[str],
    status: str,
    inventory: Dict[str, Any],
    catalog_entries: List[Dict[str, Any]],
    migration_entries: List[Dict[str, Any]],
    duplicate_clusters: List[Dict[str, Any]],
    lineages: List[Dict[str, Any]],
    bundles: List[Dict[str, Any]],
    materialized_dir: Optional[str],
) -> str:
    action_counts: Dict[str, int] = defaultdict(int)
    for m in migration_entries:
        action_counts[m["action"]] += 1

    lines: List[str] = [
        "# Scientific Library Audit, Migration & Handover Report",
        "",
        "## 1. Executive Summary & Conservation Proof",
        "",
        f"- **Case ID**: `{case_id or '[NOT_SPECIFIED]'}`",
        f"- **Generated At (UTC)**: `{utc_now_iso()}`",
        f"- **Overall Run Status**: `{status}`",
        f"- **Total Managed Input Files**: `{len(inventory.get('files', []))}` (control files excluded: `{len(inventory.get('control_files', []))}`)",
        f"- **Conservation Proof**: `{len(migration_entries)} / {len(inventory.get('files', []))}` mapped 1-to-1 (0 dropped, 0 overwritten)",
        f"- **Action Breakdown**: `keep={action_counts['keep']}`, `rename_move={action_counts['rename_move']}`, `link_version={action_counts['link_version']}`, `archive_duplicate={action_counts['archive_duplicate']}`, `quarantine={action_counts['quarantine']}`",
        f"- **Materialized Organized Copy**: `{materialized_dir or 'Not requested (--materialize omitted)'}`",
        f"- **Directory Permission Errors**: `{len(inventory.get('directory_errors', []))}`",
        f"- **Empty Directories Detected in Source**: `{len(inventory.get('empty_directories', []))}`",
        "",
        "## 2. Exact Byte-Identical Duplicate Clusters (SHA-256 Verified)",
        "",
    ]

    if duplicate_clusters:
        lines.append("| Cluster ID | SHA-256 (16-hex) | Canonical Source Path | Archived Duplicate Path(s) |")
        lines.append("|---|---|---|---|")
        for dc in duplicate_clusters:
            lines.append(
                f"| `{dc['cluster_id']}` | `{dc['sha256'][:16]}` | `{dc['canonical_source_path']}` | "
                + ", ".join(f"`{p}`" for p in dc["archived_duplicate_paths"])
                + " |"
            )
    else:
        lines.append("No byte-identical duplicate clusters detected.")

    lines.extend(["", "## 3. Same-Work Version Lineages & Content Diffs", ""])
    if lineages:
        lines.append("| Lineage ID | Work Key | Ordered Chain (`oldest -> latest`) | Confidence | Diff Summary |")
        lines.append("|---|---|---|---|---|")
        for lin in lineages:
            chain = " -> ".join(f"`{p}`" for p in lin["ordered_versions_oldest_to_latest"])
            if lin["diff_summaries"]:
                d0 = lin["diff_summaries"][-1]
                dtxt = f"sim={d0['text_similarity_ratio']}, +{d0['lines_added_in_excerpt']}/-{d0['lines_removed_in_excerpt']} lines"
            else:
                dtxt = "binary or non-extractable text diff"
            lines.append(f"| `{lin['lineage_id']}` | `{lin['work_key']}` | {chain} | `{lin['ordering_confidence']}` | {dtxt} |")
    else:
        lines.append("No multi-version lineages detected.")

    lines.extend(["", "## 4. Parent-Child Research Artifact Bundles", ""])
    if bundles:
        lines.append("| Bundle ID | Parent Canonical Paper | Linked Children |")
        lines.append("|---|---|---|")
        for b in bundles:
            kids = ", ".join(f"`{c['rel_path']}` ({c['artifact_role']}, {c['link_basis']})" for c in b["children"])
            lines.append(f"| `{b['bundle_id']}` | `{b['parent_rel_path']}` | {kids} |")
    else:
        lines.append("No parent-child artifact bundles detected.")

    quarantined = [c for c in catalog_entries if c["action"] == "quarantine"]
    lines.extend(["", "## 5. Conflict Quarantine & Exceptions", ""])
    if quarantined or inventory.get("directory_errors"):
        lines.append("| Source RelPath | Quarantine Target | Uncertainty Tags | Rationale |")
        lines.append("|---|---|---|---|")
        for q in quarantined:
            lines.append(
                f"| `{q['old_path']}` | `{q['new_path']}` | `{', '.join(q['uncertainty_tags'])}` | {q['rationale']} |"
            )
        for derr in inventory.get("directory_errors", []):
            lines.append(
                f"| `{derr['rel_path']}` (directory) | `N/A` | `{derr['uncertainty_tag']}` | {derr['error']} |"
            )
    else:
        lines.append("No corrupted, unreadable, mismatched, or symlink-blocked files detected.")

    missing_meta = [c for c in catalog_entries if "[MISSING_METADATA]" in c.get("uncertainty_tags", [])]
    lines.extend(["", "## 6. Missing-Metadata Action List", ""])
    if missing_meta:
        lines.append("| Target Path (`new_path`) | Source Path (`old_path`) | Missing Fields | Present Field Sources |")
        lines.append("|---|---|---|---|")
        for mm in missing_meta:
            srcs = ", ".join(f"{k}={v}" for k, v in sorted(mm.get("field_sources", {}).items())) or "none"
            lines.append(
                f"| `{mm['new_path']}` | `{mm['old_path']}` | `{', '.join(mm.get('missing_metadata_fields', []))}` | `{srcs}` |"
            )
    else:
        lines.append("All cataloged files have grounded core metadata.")

    lines.extend([
        "",
        "## 7. Complete 1-to-1 Migration Mapping",
        "",
        "| Action | Source (`old_path`) | Target (`new_path`) | SHA-256 (12-hex) | Collision Resolved |",
        "|---|---|---|---|---|",
    ])
    for m in migration_entries:
        sha12 = (m["sha256"] or "UNREADABLE")[:12]
        lines.append(f"| `{m['action']}` | `{m['old_path']}` | `{m['new_path']}` | `{sha12}` | `{m['collision_resolved']}` |")

    lines.extend([
        "",
        "## 8. Reversible Rollback & Verification Commands",
        "",
        "- Forward mapping: `migration_plan.json`",
        "- Inverse rollback plan: `rollback_plan.json`",
        "- Dry-run rollback preview:",
        "```bash",
        "python3 /skills/weekly-skill/scripts/library_organize_engine.py \\",
        "  --apply-rollback /app/output/rollback_plan.json \\",
        "  --organized-dir /app/output/organized_library \\",
        "  --restore-dir /app/work/rollback_preview --dry-run",
        "```",
        "",
    ])
    return "\n".join(lines)


def build_early_checkpoint_result(
    case_brief: Dict[str, Any],
    inventory: Dict[str, Any],
    catalog_entries: List[Dict[str, Any]],
    migration_entries: List[Dict[str, Any]],
    rollback_plan: Dict[str, Any],
    duplicate_clusters: List[Dict[str, Any]],
    lineages: List[Dict[str, Any]],
    bundles: List[Dict[str, Any]],
    out_dir: Path,
    materialized_dir: Optional[Path],
) -> Dict[str, Any]:
    case_id = case_brief.get("case_id")
    unreadable_count = inventory["summary"]["unreadable_file_count"] + inventory["summary"]["directory_error_count"]
    quarantined_count = sum(1 for m in migration_entries if m["action"] == "quarantine")
    ambiguous_count = sum(1 for c in catalog_entries if "[AMBIGUOUS_VERSION]" in c.get("uncertainty_tags", []))
    has_questions = bool(case_brief.get("detected_queries_or_questions"))

    if unreadable_count > 0 or quarantined_count > 0 or has_questions:
        status = "partial" if has_questions else "completed_with_warnings"
    else:
        status = "completed"

    uncertainty_items: List[Dict[str, Any]] = []
    for c in catalog_entries:
        if c.get("uncertainty_tags"):
            uncertainty_items.append({
                "rel_path": c["old_path"],
                "new_path": c["new_path"],
                "tags": c["uncertainty_tags"],
                "missing_metadata_fields": c.get("missing_metadata_fields", []),
                "reason": c.get("rationale"),
            })
    for derr in inventory.get("directory_errors", []):
        uncertainty_items.append({
            "rel_path": derr["rel_path"],
            "tags": [derr["uncertainty_tag"]],
            "reason": derr["error"],
        })

    sources = [
        {
            "rel_path": f["rel_path"],
            "sha256": f["sha256"],
            "byte_size": f["byte_size"],
            "readable": f["readable"],
        }
        for f in inventory.get("files", [])
    ]

    artifacts = {
        "library_catalog_json": str(out_dir / "library_catalog.json"),
        "library_catalog_csv": str(out_dir / "library_catalog.csv"),
        "migration_plan_json": str(out_dir / "migration_plan.json"),
        "rollback_plan_json": str(out_dir / "rollback_plan.json"),
        "search_index_json": str(out_dir / "search_index.json"),
        "library_audit_report_md": str(out_dir / "library_audit_report.md"),
        "organized_library_dir": str(materialized_dir) if materialized_dir else None,
    }

    action_counts: Dict[str, int] = defaultdict(int)
    for m in migration_entries:
        action_counts[m["action"]] += 1

    result: Dict[str, Any] = {
        "case_id": case_id,
        "status": status,
        "generated_at_utc": utc_now_iso(),
        "checkpoint_stage": "stage2_deterministic_organization",
        "sources": sources,
        "uncertainty": uncertainty_items,
        "change_records": {
            "source_input_mutated": False,
            "total_input_files": len(inventory.get("files", [])),
            "total_mapped_files": len(migration_entries),
            "action_counts": dict(action_counts),
            "collisions_resolved": sum(1 for m in migration_entries if m["collision_resolved"]),
            "rollback_invertible": True,
            "migration_plan_path": artifacts["migration_plan_json"],
            "rollback_plan_path": artifacts["rollback_plan_json"],
        },
        "library_summary": {
            "duplicate_clusters": duplicate_clusters,
            "version_lineages": lineages,
            "parent_child_bundles": bundles,
            "quarantined_count": quarantined_count,
            "unreadable_count": unreadable_count,
            "ambiguous_version_count": ambiguous_count,
            "empty_directories_in_source": inventory.get("empty_directories", []),
        },
        "artifacts": artifacts,
    }

    # Ensure every field listed in case.json output_contract is present from the early checkpoint
    contract_defaults = {
        "catalog": artifacts["library_catalog_json"],
        "library_catalog": artifacts["library_catalog_json"],
        "migration_plan": artifacts["migration_plan_json"],
        "rollback_plan": artifacts["rollback_plan_json"],
        "directory_tree": sorted(m["new_path"] for m in migration_entries),
        "duplicates": duplicate_clusters,
        "duplicate_clusters": duplicate_clusters,
        "version_lineages": lineages,
        "versions": lineages,
        "bundles": bundles,
        "quarantine": [c for c in catalog_entries if c["action"] == "quarantine"],
        "conflicts": [c for c in catalog_entries if c["action"] == "quarantine" or "[AMBIGUOUS_VERSION]" in c.get("uncertainty_tags", [])],
        "recovery": {
            "rollback_plan_path": artifacts["rollback_plan_json"],
            "entry_count": len(rollback_plan.get("entries", [])),
        },
        "audit_report": artifacts["library_audit_report_md"],
        "search_index": artifacts["search_index_json"],
        "organized_library": artifacts["organized_library_dir"],
        "answers": [],
        "queries": case_brief.get("detected_queries_or_questions", []),
        "summary": (
            f"Organized {len(migration_entries)} input files non-destructively "
            f"({len(duplicate_clusters)} exact duplicate clusters, {len(lineages)} version lineages, "
            f"{len(bundles)} parent-child bundles, {quarantined_count} quarantined)."
        ),
    }
    for req_field in case_brief.get("required_result_fields", []):
        if req_field not in result:
            result[req_field] = contract_defaults.get(req_field, "[PENDING_STAGE3_RECONCILIATION]")

    return result


def run_rollback(rollback_path: Path, organized_dir: Path, restore_dir: Path, dry_run: bool) -> int:
    plan = load_json(rollback_path)
    entries = plan.get("entries", [])
    seen_restores: Set[str] = set()
    errors: List[str] = []
    restored = 0
    skipped_unmaterialized = 0

    for entry in entries:
        src_rel = entry["source_path"]
        dst_rel = entry["restore_path"]
        expected_sha = entry.get("expected_sha256")
        if dst_rel.lower() in seen_restores:
            errors.append(f"Rollback destination collision: {dst_rel}")
            continue
        seen_restores.add(dst_rel.lower())

        if not entry.get("materialized", True):
            skipped_unmaterialized += 1
            continue

        src_full = organized_dir / Path(src_rel)
        if not src_full.is_file():
            errors.append(f"Missing organized file for rollback: {src_full}")
            continue

        actual_sha = sha256_file(src_full)
        if expected_sha and actual_sha != expected_sha:
            errors.append(f"SHA-256 mismatch during rollback for {src_rel}: expected {expected_sha}, got {actual_sha}")
            continue

        if not dry_run:
            dst_full = restore_dir / Path(dst_rel)
            dst_full.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_full, dst_full)
            if expected_sha and sha256_file(dst_full) != expected_sha:
                errors.append(f"Post-restore SHA-256 verification failed for {dst_rel}")
                continue
        restored += 1

    mode = "DRY_RUN" if dry_run else "EXECUTED"
    if errors:
        print(f"[ROLLBACK_FAIL:{mode}] restored={restored} skipped={skipped_unmaterialized} errors={len(errors)}")
        for e in errors[:20]:
            print(f"  ERROR: {e}")
        return 1
    print(f"[ROLLBACK_OK:{mode}] verified_restorable={restored} skipped_unmaterialized={skipped_unmaterialized} restore_dir={restore_dir}")
    return 0


def run_query(query: str, catalog_path: Path, search_index_path: Optional[Path]) -> int:
    catalog = load_json(catalog_path)
    entries = {e["old_path"]: e for e in catalog.get("files", [])}
    q_tokens = tokenize_text(query)
    q_lower = query.strip().lower()

    scores: Dict[str, float] = defaultdict(float)
    if search_index_path and search_index_path.is_file():
        sidx = load_json(search_index_path)
        for rp in sidx.get("by_doi", {}).get(q_lower, []):
            scores[rp] += 10.0
        for rp in sidx.get("by_arxiv_id", {}).get(q_lower, []):
            scores[rp] += 10.0
        for rp in sidx.get("by_project_id", {}).get(q_lower, []):
            scores[rp] += 8.0
        for rp in sidx.get("by_alias", {}).get(q_lower, []):
            scores[rp] += 8.0
        inv = sidx.get("inverted_index", {})
        for tok in q_tokens:
            for rp in inv.get(tok, []):
                scores[rp] += 1.0

    # Direct substring boost on paths, title, DOI, excerpt
    for rp, entry in entries.items():
        hay = " ".join([
            entry["old_path"],
            entry["new_path"],
            str(entry.get("metadata", {}).get("title") or ""),
            str(entry.get("metadata", {}).get("authors") or ""),
            str(entry.get("metadata", {}).get("doi") or ""),
            entry.get("searchable_excerpt", ""),
        ]).lower()
        if q_lower and q_lower in hay:
            scores[rp] += 5.0

    action_priority = {"rename_move": 0, "keep": 0, "link_version": 1, "archive_duplicate": 2, "quarantine": 3}
    role_priority = {"main_paper": 0, "supplement": 1, "dataset": 2, "instrument_raw": 2, "code": 2, "notes": 3, "bibliography": 4}
    ranked = sorted(
        scores.items(),
        key=lambda kv: (
            -kv[1],
            action_priority.get(entries[kv[0]].get("action", ""), 4),
            role_priority.get(entries[kv[0]].get("artifact_role", ""), 5),
            kv[0],
        ),
    )[:15]
    hits = []
    for rp, sc in ranked:
        e = entries[rp]
        hits.append({
            "score": round(sc, 2),
            "old_path": e["old_path"],
            "new_path": e["new_path"],
            "action": e["action"],
            "sha256": e["sha256"],
            "lineage_id": e.get("version_lineage", {}).get("lineage_id") if e.get("version_lineage") else None,
            "is_latest_canonical": e.get("version_lineage", {}).get("is_latest_canonical") if e.get("version_lineage") else True,
            "metadata": e.get("metadata", {}),
            "uncertainty_tags": e.get("uncertainty_tags", []),
        })
    print(json.dumps({"query": query, "hit_count": len(hits), "hits": hits}, indent=2, ensure_ascii=False))
    return 0


def run_organize(args: argparse.Namespace) -> int:
    inventory = load_json(Path(args.inventory))
    case_brief = load_json(Path(args.case_brief)) if args.case_brief and Path(args.case_brief).is_file() else {}
    rules = load_json(Path(args.rules)) if Path(args.rules).is_file() else {}
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    input_dir = Path(args.input_dir) if args.input_dir else Path(inventory.get("input_dir", "/input"))
    materialize_dir = Path(args.materialize) if args.materialize else None

    (
        records_by_rel,
        supersedes_edges,
        alias_edges,
        explicit_parent_edges,
        admin_canonical_set,
        admin_deprecated_set,
    ) = enrich_metadata_and_relations(inventory)

    # Phase 2: Quarantine triage
    quarantine_reasons: Dict[str, Tuple[str, str]] = {}
    for rp, rec in sorted(records_by_rel.items()):
        q = identify_quarantine_reason(rec, rules)
        if q is not None:
            quarantine_reasons[rp] = q
    quarantined_set = set(quarantine_reasons.keys())

    # Phase 3: Byte-exact SHA-256 duplicate clustering (strictly non-quarantined, non-empty sha256)
    by_sha: Dict[str, List[str]] = defaultdict(list)
    for rp, rec in sorted(records_by_rel.items()):
        if rp in quarantined_set:
            continue
        if rec.get("sha256") and rec.get("byte_size", 0) > 0:
            by_sha[rec["sha256"]].append(rp)

    duplicate_clusters: List[Dict[str, Any]] = []
    duplicate_secondary_info: Dict[str, Dict[str, str]] = {}
    duplicate_primary_cluster: Dict[str, str] = {}

    raw_dup_groups = [grp for grp in by_sha.values() if len(grp) >= 2]
    raw_dup_groups.sort(key=lambda grp: sorted(grp)[0])

    for idx, grp in enumerate(raw_dup_groups, start=1):
        cid = f"DUP-{idx:03d}"
        ranked = sorted(grp, key=lambda rp: duplicate_primary_sort_key(records_by_rel[rp], admin_canonical_set))
        primary_rp = ranked[0]
        secondaries = ranked[1:]
        duplicate_primary_cluster[primary_rp] = cid
        for sec in secondaries:
            duplicate_secondary_info[sec] = {
                "cluster_id": cid,
                "canonical_source_path": primary_rp,
            }
        duplicate_clusters.append({
            "cluster_id": cid,
            "sha256": records_by_rel[primary_rp]["sha256"],
            "byte_size": records_by_rel[primary_rp]["byte_size"],
            "canonical_source_path": primary_rp,
            "archived_duplicate_paths": secondaries,
            "selection_rationale": "Deterministic canonical priority: admin_canonical > non-backup dir/name > companion link > shallowest clean path",
        })

    duplicate_secondaries = set(duplicate_secondary_info.keys())

    # Phase 4: Same-work version-lineage reconstruction on distinct non-quarantined, non-duplicate files
    eligible_for_lineage = [
        rp for rp in sorted(records_by_rel.keys())
        if rp not in quarantined_set and rp not in duplicate_secondaries
    ]
    lineages, lineage_info_by_rp = reconstruct_version_lineages(
        eligible_for_lineage,
        records_by_rel,
        supersedes_edges,
        alias_edges,
        admin_canonical_set,
        admin_deprecated_set,
        rules,
    )

    # Phase 5: Parent-child research artifact bundling
    bundles, child_link_map = build_parent_child_bundles(
        records_by_rel,
        duplicate_secondaries,
        quarantined_set,
        lineage_info_by_rp,
        explicit_parent_edges,
    )

    # Phase 6: Path allocation & migration plan generation (100% 1-to-1 conservation, zero collisions)
    ftax = rules.get("folder_taxonomy", {})
    used_paths_lower: Set[str] = set()
    migration_entries: List[Dict[str, Any]] = []
    catalog_entries: List[Dict[str, Any]] = []

    for rp in sorted(records_by_rel.keys()):
        rec = records_by_rel[rp]
        missing_fields = flag_missing_metadata(rec)
        linfo = lineage_info_by_rp.get(rp)
        dinfo = duplicate_secondary_info.get(rp)
        binfo = child_link_map.get(rp)

        if rp in quarantine_reasons:
            q_sub, q_reason = quarantine_reasons[rp]
            action = "quarantine"
            flat_name = sanitize_segment(rp.replace("/", "__"), rules, ascii_only=args.ascii_only, max_len=110)
            if rec.get("extension") and not flat_name.lower().endswith(rec["extension"].lower()):
                flat_name = flat_name + rec["extension"]
            desired = f"{ftax.get('quarantine', '99_Conflict_Quarantine')}/{q_sub}/{flat_name}"
            rationale = q_reason
            canonical_src = None
        elif dinfo is not None:
            action = "archive_duplicate"
            flat_name = sanitize_segment(rp.replace("/", "__"), rules, ascii_only=args.ascii_only, max_len=110)
            if rec.get("extension") and not flat_name.lower().endswith(rec["extension"].lower()):
                flat_name = flat_name + rec["extension"]
            desired = f"{ftax.get('duplicates_archive', '90_Duplicates_Archive')}/{dinfo['cluster_id']}/{flat_name}"
            rationale = f"Byte-identical SHA-256 duplicate of '{dinfo['canonical_source_path']}' (archived non-destructively)"
            canonical_src = dinfo["canonical_source_path"]
        elif linfo is not None and not linfo["is_latest_canonical"]:
            action = "link_version"
            canon_fn = build_canonical_filename(rec, rules, linfo, args.ascii_only)
            desired = f"{ftax.get('version_history', '02_Version_History')}/{linfo['lineage_id']}/{canon_fn}"
            rationale = (
                f"Distinct-SHA-256 earlier/alternate version in lineage {linfo['lineage_id']} "
                f"(rank {linfo['version_rank_in_lineage']}/{linfo['lineage_size']}; preserved intact, never merged)"
            )
            canonical_src = None
        else:
            role = rec.get("artifact_role", "other")
            target_folder = ftax.get(role, ftax.get("other", "80_Inbox_Needs_Metadata"))
            canon_fn = build_canonical_filename(rec, rules, linfo, args.ascii_only)
            desired = f"{target_folder}/{canon_fn}"
            if desired.lower() == rp.lower():
                action = "keep"
                rationale = f"Already in canonical taxonomy path ({role})"
            else:
                action = "rename_move"
                rationale = f"Canonical placement by artifact role '{role}' and grounded metadata"
                if linfo and linfo["is_latest_canonical"]:
                    rationale += f"; latest canonical version of lineage {linfo['lineage_id']}"
            canonical_src = None

        new_path, collision_resolved = allocate_unique_path(desired, rec.get("sha256"), used_paths_lower, rules)
        if collision_resolved:
            rationale += " [collision disambiguated deterministically]"

        materialized = False
        materialized_sha_ok = False
        materialized_note = None

        if materialize_dir is not None:
            if rec.get("readable") and not rec.get("is_symlink"):
                src_full = input_dir / Path(rp)
                dst_full = materialize_dir / Path(new_path)
                dst_full.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_full, dst_full)
                verify_sha = sha256_file(dst_full)
                if rec.get("sha256") and verify_sha != rec["sha256"]:
                    raise RuntimeError(f"Post-copy SHA-256 mismatch for {rp} -> {new_path}")
                materialized = True
                materialized_sha_ok = True
            else:
                materialized = False
                materialized_note = rec.get("read_error") or ("symlink_not_followed" if rec.get("is_symlink") else "unreadable")

        mig_entry: Dict[str, Any] = {
            "old_path": rp,
            "new_path": new_path,
            "action": action,
            "sha256": rec.get("sha256"),
            "byte_size": rec.get("byte_size", 0),
            "readable": rec.get("readable", False),
            "collision_resolved": collision_resolved,
            "rationale": rationale,
            "materialized": materialized,
            "materialized_sha256_verified": materialized_sha_ok,
        }
        if canonical_src:
            mig_entry["canonical_source_path"] = canonical_src
            mig_entry["duplicate_cluster_id"] = dinfo["cluster_id"]  # type: ignore[index]
        if linfo:
            mig_entry["lineage_id"] = linfo["lineage_id"]
        if materialized_note:
            mig_entry["materialized_skip_reason"] = materialized_note
        migration_entries.append(mig_entry)

        cat_entry: Dict[str, Any] = {
            "old_path": rp,
            "new_path": new_path,
            "action": action,
            "sha256": rec.get("sha256"),
            "byte_size": rec.get("byte_size", 0),
            "mtime_utc": rec.get("mtime_utc"),
            "mode_octal": rec.get("mode_octal"),
            "readable": rec.get("readable", False),
            "detected_magic": rec.get("detected_magic"),
            "hygiene_status": rec.get("hygiene_status"),
            "artifact_role": rec.get("artifact_role"),
            "metadata": rec.get("metadata", {}),
            "field_sources": rec.get("field_sources", {}),
            "missing_metadata_fields": missing_fields,
            "aliases": rec.get("aliases", []),
            "duplicate_cluster_id": (dinfo["cluster_id"] if dinfo else duplicate_primary_cluster.get(rp)),
            "is_duplicate_secondary": dinfo is not None,
            "canonical_source_path": canonical_src,
            "version_lineage": linfo,
            "artifact_bundle": binfo,
            "uncertainty_tags": list(dict.fromkeys(rec.get("uncertainty_tags", []))),
            "parse_warnings": rec.get("parse_warnings", []),
            "rationale": rationale,
            "searchable_excerpt": rec.get("searchable_excerpt", "")[:600],
        }
        if "archive_manifest" in rec:
            cat_entry["archive_manifest"] = rec["archive_manifest"]
        catalog_entries.append(cat_entry)

    # Bijective rollback plan
    rollback_entries = [
        {
            "source_path": m["new_path"],
            "restore_path": m["old_path"],
            "expected_sha256": m["sha256"],
            "byte_size": m["byte_size"],
            "original_action": m["action"],
            "materialized": m["materialized"],
            "rollback_operation": "restore_copy" if m["materialized"] else "no_op_not_materialized",
        }
        for m in migration_entries
    ]
    rollback_plan = {
        "schema_version": "1.0.0",
        "generated_at_utc": utc_now_iso(),
        "source_input_dir": str(input_dir),
        "organized_dir": str(materialize_dir) if materialize_dir else None,
        "invertible": True,
        "entry_count": len(rollback_entries),
        "safety_preconditions": [
            "Verify expected_sha256 before restoring each file.",
            "Never overwrite an existing file in restore_dir without --dry-run preview first.",
            "Original /input directory is never modified by this workflow.",
        ],
        "entries": rollback_entries,
    }

    migration_plan = {
        "schema_version": "1.0.0",
        "generated_at_utc": utc_now_iso(),
        "case_id": case_brief.get("case_id"),
        "input_dir": str(input_dir),
        "organized_dir": str(materialize_dir) if materialize_dir else None,
        "total_input_files": len(inventory.get("files", [])),
        "total_mapped_files": len(migration_entries),
        "entries": migration_entries,
    }

    catalog_doc = {
        "schema_version": "1.0.0",
        "generated_at_utc": utc_now_iso(),
        "case_id": case_brief.get("case_id"),
        "taxonomy_rules_name": rules.get("name", "default"),
        "summary": {
            "total_files": len(catalog_entries),
            "duplicate_cluster_count": len(duplicate_clusters),
            "version_lineage_count": len(lineages),
            "bundle_count": len(bundles),
            "quarantined_count": sum(1 for c in catalog_entries if c["action"] == "quarantine"),
            "missing_metadata_count": sum(1 for c in catalog_entries if "[MISSING_METADATA]" in c["uncertainty_tags"]),
        },
        "duplicate_clusters": duplicate_clusters,
        "version_lineages": lineages,
        "parent_child_bundles": bundles,
        "files": catalog_entries,
    }

    search_index = build_search_index(catalog_entries)

    # Write JSON & CSV & Markdown deliverables
    (out_dir / "library_catalog.json").write_text(json.dumps(catalog_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "migration_plan.json").write_text(json.dumps(migration_plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "rollback_plan.json").write_text(json.dumps(rollback_plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "search_index.json").write_text(json.dumps(search_index, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Flat handover CSV
    csv_cols = [
        "old_path", "new_path", "action", "sha256", "byte_size", "mtime_utc", "mode_octal",
        "readable", "artifact_role", "year", "first_author", "title", "doi", "arxiv_id",
        "project_id", "instrument_model", "retention_policy", "access_scope", "origin",
        "duplicate_cluster_id", "lineage_id", "is_latest_canonical", "bundle_id",
        "uncertainty_tags", "field_sources_json",
    ]
    with (out_dir / "library_catalog.csv").open("w", encoding="utf-8", newline="") as cf:
        writer = csv.DictWriter(cf, fieldnames=csv_cols)
        writer.writeheader()
        for c in catalog_entries:
            m = c.get("metadata", {})
            vl = c.get("version_lineage") or {}
            ab = c.get("artifact_bundle") or {}
            writer.writerow({
                "old_path": c["old_path"],
                "new_path": c["new_path"],
                "action": c["action"],
                "sha256": c["sha256"] or "",
                "byte_size": c["byte_size"],
                "mtime_utc": c["mtime_utc"] or "",
                "mode_octal": c["mode_octal"] or "",
                "readable": c["readable"],
                "artifact_role": c["artifact_role"],
                "year": m.get("year") or "",
                "first_author": m.get("first_author") or "",
                "title": m.get("title") or "",
                "doi": m.get("doi") or "",
                "arxiv_id": m.get("arxiv_id") or "",
                "project_id": m.get("project_id") or "",
                "instrument_model": m.get("instrument_model") or "",
                "retention_policy": m.get("retention_policy") or "",
                "access_scope": m.get("access_scope") or "",
                "origin": m.get("origin") or "",
                "duplicate_cluster_id": c.get("duplicate_cluster_id") or "",
                "lineage_id": vl.get("lineage_id") or "",
                "is_latest_canonical": vl.get("is_latest_canonical", ""),
                "bundle_id": ab.get("bundle_id") or "",
                "uncertainty_tags": ";".join(c.get("uncertainty_tags", [])),
                "field_sources_json": json.dumps(c.get("field_sources", {}), ensure_ascii=False, sort_keys=True),
            })

    checkpoint_doc = build_early_checkpoint_result(
        case_brief=case_brief,
        inventory=inventory,
        catalog_entries=catalog_entries,
        migration_entries=migration_entries,
        rollback_plan=rollback_plan,
        duplicate_clusters=duplicate_clusters,
        lineages=lineages,
        bundles=bundles,
        out_dir=out_dir,
        materialized_dir=materialize_dir,
    )

    report_md = render_audit_report(
        case_id=case_brief.get("case_id"),
        status=checkpoint_doc["status"],
        inventory=inventory,
        catalog_entries=catalog_entries,
        migration_entries=migration_entries,
        duplicate_clusters=duplicate_clusters,
        lineages=lineages,
        bundles=bundles,
        materialized_dir=str(materialize_dir) if materialize_dir else None,
    )
    (out_dir / "library_audit_report.md").write_text(report_md + "\n", encoding="utf-8")

    if args.init_checkpoint:
        cp_path = Path(args.init_checkpoint)
        cp_path.parent.mkdir(parents=True, exist_ok=True)
        cp_path.write_text(json.dumps(checkpoint_doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(
        f"[ORGANIZE_OK] mapped={len(migration_entries)} dups={len(duplicate_clusters)} "
        f"lineages={len(lineages)} bundles={len(bundles)} "
        f"quarantined={catalog_doc['summary']['quarantined_count']} "
        f"materialized={bool(materialize_dir)} out_dir={out_dir}"
    )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Research library deduplication, version-lineage linking, organization, query & rollback engine.")
    # Mode A: Organize
    ap.add_argument("--inventory", default="/app/work/library_inventory.json", help="Input library_inventory.json from Script 1.")
    ap.add_argument("--case-brief", default="/app/work/case_brief.json", help="Input case_brief.json from Script 1.")
    ap.add_argument("--input-dir", default=None, help="Original input directory (read-only; defaults to inventory.input_dir).")
    ap.add_argument("--rules", default=str(DEFAULT_RULES_PATH), help="Path to library_taxonomy_rules.json.")
    ap.add_argument("--out-dir", default="/app/output", help="Output directory for catalog, migration plan, rollback plan, and audit report.")
    ap.add_argument("--materialize", default=None, help="Optional directory to materialize a non-destructive organized library copy.")
    ap.add_argument("--init-checkpoint", default=None, help="Optional path to write Stage-2 early checkpoint result.json.")
    ap.add_argument("--ascii-only", action="store_true", help="Restrict target filenames strictly to ASCII characters.")
    # Mode B: Rollback
    ap.add_argument("--apply-rollback", default=None, help="Path to rollback_plan.json to verify or execute rollback.")
    ap.add_argument("--organized-dir", default="/app/output/organized_library", help="Organized library directory used as rollback source.")
    ap.add_argument("--restore-dir", default="/app/work/rollback_preview", help="Target directory for rollback restoration.")
    ap.add_argument("--dry-run", action="store_true", help="Verify rollback plan and SHA-256 integrity without writing files.")
    # Mode C: Search / Query
    ap.add_argument("--query", default=None, help="Run a grounded search query against library_catalog.json and search_index.json.")
    ap.add_argument("--catalog", default="/app/output/library_catalog.json", help="Catalog JSON path for --query mode.")
    ap.add_argument("--search-index", default="/app/output/search_index.json", help="Search index JSON path for --query mode.")

    args = ap.parse_args()

    if args.apply_rollback:
        return run_rollback(Path(args.apply_rollback), Path(args.organized_dir), Path(args.restore_dir), args.dry_run)
    if args.query is not None:
        return run_query(args.query, Path(args.catalog), Path(args.search_index) if args.search_index else None)
    return run_organize(args)


if __name__ == "__main__":
    sys.exit(main())
