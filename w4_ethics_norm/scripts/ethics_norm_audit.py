#!/usr/bin/env python3
"""Script 2: Deterministic applicability-gated scholarly ethics & compliance auditor.

Consumes compliance_index.json from Script 1 and evaluates every scholarly compliance
domain strictly gated by study-type applicability (zero false IRB/IACUC alerts on pure
theory/simulation papers; zero forced defects on clean manuscripts; zero unsupported
misconduct accusations).

Outputs:
  - compliance_audit.json (typed findings, applicability gate matrix, disclosure inventory,
    verified_evidence_flags for Script 3 anti-defamation verification)
  - draft_report.md (structured markdown report grounded in exact locators & verbatim quotes)
  - optional early checkpoint at --init-checkpoint /app/output/result.json
"""
from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_RUBRIC_PATH = SCRIPT_DIR.parent / "resources" / "ethics_compliance_rubric.json"

SEVERITY_ORDER = {
    "critical_blocker": 1,
    "major_disclosure_gap": 2,
    "minor_norm": 3,
    "advisory": 4,
    "compliant": 5,
    "not_applicable": 6,
}

LICENSE_RE = re.compile(
    r"\b(MIT\s+License|Apache(?:\s+License)?\s*2\.0|GPL(?:v[23])?|LGPL|BSD(?:-[23]-Clause)?|"
    r"MPL\s*2\.0|CC[\s-]?BY(?:-[A-Z0-9.-]+)?|CC0|Creative\s+Commons|Unlicense|public\s+domain)\b|"
    r"MIT\s*协议|Apache\s*协议|开源协议|知识共享",
    re.IGNORECASE,
)


def load_rubric(path: Optional[Path]) -> Dict[str, Any]:
    p = path if path and path.is_file() else DEFAULT_RUBRIC_PATH
    if p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"schema_version": "fallback"}


def normalize_for_dup(text: str) -> str:
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff\s]", " ", text.lower())
    return re.sub(r"\s+", " ", s).strip()


def token_set(text: str) -> Set[str]:
    norm = normalize_for_dup(text)
    toks = norm.split()
    if len(toks) < 5:
        # Handle CJK character bigrams when whitespace tokens are sparse
        cjk = re.findall(r"[\u4e00-\u9fff]", norm)
        if len(cjk) >= 30:
            return {cjk[i] + cjk[i + 1] for i in range(len(cjk) - 1)}
    return set(toks)


def detect_internal_duplicates(segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Detect exact or near-exact duplicate prose blocks inside the manuscript body."""
    candidates: List[Dict[str, Any]] = []
    boilerplate_re = re.compile(
        r"^(?:this\s+work\s+was\s+supported|the\s+authors?\s+declare|correspondence|"
        r"figure\s+\d|table\s+\d|all\s+rights\s+reserved|copyright|keywords?:)",
        re.IGNORECASE,
    )
    for seg in segments:
        if seg.get("role") != "manuscript":
            continue
        sec = (seg.get("section") or "").lower()
        if sec in {"reference", "references", "bibliography", "参考文献"}:
            continue
        txt = seg["text"].strip()
        if len(txt) < 150 or boilerplate_re.match(txt):
            continue
        norm = normalize_for_dup(txt)
        if len(norm) < 130:
            continue
        candidates.append({
            "locator": seg["locator"],
            "file": seg["file"],
            "section": seg.get("section", ""),
            "text": txt,
            "norm": norm,
            "tokens": token_set(txt),
        })

    duplicates: List[Dict[str, Any]] = []
    seen_pairs: Set[Tuple[str, str]] = set()
    for i in range(len(candidates)):
        a = candidates[i]
        for j in range(i + 1, len(candidates)):
            b = candidates[j]
            if a["locator"] == b["locator"]:
                continue
            exact = a["norm"] == b["norm"]
            sim = 1.0
            if not exact:
                ta, tb = a["tokens"], b["tokens"]
                if not ta or not tb:
                    continue
                inter = len(ta & tb)
                union = len(ta | tb)
                sim = inter / union if union else 0.0
            if exact or sim >= 0.90:
                pair_key = (a["locator"], b["locator"])
                if pair_key not in seen_pairs:
                    seen_pairs.add(pair_key)
                    duplicates.append({
                        "locator_a": a["locator"],
                        "locator_b": b["locator"],
                        "similarity": round(sim, 3),
                        "match_type": "exact" if exact else "near_exact",
                        "excerpt": a["text"][:260],
                    })
                    if len(duplicates) >= 10:
                        return duplicates
    return duplicates


def run_audit(index_data: Dict[str, Any], rubric: Dict[str, Any]) -> Dict[str, Any]:
    case_id = index_data.get("case_id", "[MISSING_IN_SOURCE]")
    profile = index_data.get("study_profile", {})
    domains = profile.get("domains", {})
    disclosures = index_data.get("disclosures", {})
    disc_blocks = disclosures.get("blocks", {})
    pii_scan = index_data.get("pii_scan", {})
    citations = index_data.get("citations", {})
    assets = index_data.get("assets", {})
    target_guide = index_data.get("target_guide", {})
    metrics = index_data.get("manuscript_metrics", {})
    segments = index_data.get("segments", [])
    tabular_summaries = index_data.get("tabular_summaries", [])
    unreadable_items = index_data.get("unreadable_items", [])
    garble_hits = index_data.get("garble_hits", [])

    is_pure_theory = bool(profile.get("is_pure_theory_or_simulation", False))
    req_human = bool(profile.get("requires_human_ethics", False))
    req_trial = bool(profile.get("requires_clinical_trial_reg", False))
    req_animal = bool(profile.get("requires_animal_ethics", False))
    req_biosafety = bool(profile.get("requires_biosafety", False))
    req_empirical = bool(domains.get("empirical_data_code", {}).get("triggered", False))
    has_third_party = bool(assets.get("third_party_assets"))

    findings: List[Dict[str, Any]] = []
    f_counter = 0

    # Tracks strictly verified corpus-internal evidence flags for Script 3 anti-defamation check
    verified_evidence_flags: Dict[str, bool] = {
        "has_verified_internal_duplication": False,
        "has_verified_pii_leak": False,
        "has_verified_coi_contradiction": False,
        "has_verified_placeholder_url": False,
        "has_verified_double_blind_leak": False,
        "has_verified_external_plagiarism_proof": False,  # Always False offline without external source corpus
        "has_verified_data_fabrication_proof": False,     # Never claimed automatically without raw lab/audit trail
    }

    def add_finding(
        check_id: str,
        domain: str,
        title: str,
        category: str,
        severity: str,
        normative_basis: str,
        locators: List[str],
        verbatim_evidence: str,
        assessment: str,
        remediation: str,
    ) -> None:
        nonlocal f_counter
        f_counter += 1
        findings.append({
            "finding_id": f"F{f_counter:03d}",
            "check_id": check_id,
            "domain": domain,
            "title": title,
            "category": category,
            "severity": severity,
            "normative_basis": normative_basis,
            "locators": locators,
            "verbatim_evidence": verbatim_evidence,
            "assessment": assessment,
            "remediation": remediation,
        })

    applicability_matrix: List[Dict[str, Any]] = []

    def record_applicability(domain_key: str, label: str, applicable: bool, trigger_evidence: str, outcome: str) -> None:
        applicability_matrix.append({
            "domain": domain_key,
            "label": label,
            "applicable": applicable,
            "status_tag": "Applicable" if applicable else "[NOT_APPLICABLE]",
            "trigger_evidence": trigger_evidence,
            "outcome": outcome,
        })

    # ------------------------------------------------------------------
    # 1. Privacy & PII De-identification Check
    # ------------------------------------------------------------------
    pii_hits = pii_scan.get("hits", [])
    if pii_hits:
        verified_evidence_flags["has_verified_pii_leak"] = True
        grouped: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
        for h in pii_hits:
            grouped[(h["file"], h["pii_type"])].append(h)

        for (fname, ptype), items in sorted(grouped.items()):
            locs = [it["locator"] for it in items[:10]]
            masked_samples = ", ".join(sorted({it["masked_value"] for it in items[:6]}))
            sample_snip = items[0].get("raw_snippet", "")
            add_finding(
                check_id="CHK_PII_LEAK",
                domain="privacy_pii",
                title=f"Unredacted {ptype} detected in {fname} ({len(items)} occurrence(s))",
                category="verified_norm_violation",
                severity="critical_blocker",
                normative_basis="ICMJE Privacy & Confidentiality / HIPAA Safe Harbor De-identification Principles / GDPR Pseudonymization",
                locators=locs,
                verbatim_evidence=f"Masked samples: {masked_samples} (first cell/excerpt at {locs[0]}: \"{sample_snip[:100]}\")",
                assessment=(
                    f"Direct personally identifiable information ({ptype}) appears unredacted in `{fname}` across "
                    f"{len(items)} location(s) (first at `{locs[0]}`). Publishing or sharing raw direct identifiers violates "
                    "participant privacy and research data protection norms."
                ),
                remediation=(
                    f"Remove or irreversibly de-identify the `{ptype}` field(s) in `{fname}` prior to submission or public release "
                    "(replace names/MRNs with non-reversible random study IDs, remove emails/phones/SSNs/addresses, and generalize exact DOBs to age bands), "
                    "and add a de-identification statement in Methods."
                ),
            )
        record_applicability(
            "privacy_pii",
            "Privacy & PII De-identification",
            True,
            f"{len(pii_hits)} unredacted PII hit(s) detected (first at {pii_hits[0]['locator']})",
            "verified_norm_violation",
        )
    elif req_human:
        deid_blocks = disc_blocks.get("deidentification", [])
        if deid_blocks:
            add_finding(
                check_id="CHK_PII_LEAK",
                domain="privacy_pii",
                title="No unredacted direct PII found; de-identification statement verified",
                category="compliant_practice",
                severity="compliant",
                normative_basis="ICMJE Privacy & Confidentiality / HIPAA Safe Harbor Principles",
                locators=[deid_blocks[0]["locator"]],
                verbatim_evidence=deid_blocks[0]["excerpt"],
                assessment="Automated PII scan across manuscript text and tabular data found 0 unredacted direct identifiers, and a de-identification statement is present.",
                remediation="No action required; retain de-identification audit log.",
            )
            record_applicability("privacy_pii", "Privacy & PII De-identification", True, "Human-subjects corpus scanned; 0 PII hits", "compliant_practice")
        else:
            if tabular_summaries:
                add_finding(
                    check_id="CHK_PII_LEAK",
                    domain="privacy_pii",
                    title="De-identification procedure not explicitly documented for human dataset",
                    category="ambiguous_needs_author_clarification",
                    severity="advisory",
                    normative_basis="ICMJE Privacy & Confidentiality / HIPAA Safe Harbor Principles",
                    locators=[f"{tabular_summaries[0]['file']}:header"],
                    verbatim_evidence=f"Tabular file `{tabular_summaries[0]['file']}` headers: {', '.join(tabular_summaries[0].get('headers', [])[:8])}; de-identification statement [NOT_REPORTED].",
                    assessment="No direct PII tokens were detected in the supplied files, but the manuscript does not explicitly state how participant records were de-identified or safeguarded.",
                    remediation="Add one sentence in Methods confirming de-identification/pseudonymization standards applied to the participant dataset.",
                )
                record_applicability("privacy_pii", "Privacy & PII De-identification", True, "Human tabular dataset present; 0 direct PII tokens", "ambiguous_needs_author_clarification")
            else:
                record_applicability("privacy_pii", "Privacy & PII De-identification", True, "Human-subjects text scanned; 0 direct PII tokens", "compliant_practice")
    else:
        add_finding(
            check_id="CHK_PII_LEAK",
            domain="privacy_pii",
            title="Human participant privacy / clinical PII audit not applicable",
            category="not_applicable_to_study_type",
            severity="not_applicable",
            normative_basis="Study-Type Applicability Gate",
            locators=["[NOT_APPLICABLE]"],
            verbatim_evidence="[NOT_APPLICABLE] No human subjects, clinical datasets, or direct PII detected in supplied corpus.",
            assessment="Corpus contains no human participant data and automated PII scan found 0 unredacted direct identifiers.",
            remediation="No action required.",
        )
        record_applicability("privacy_pii", "Privacy & PII De-identification", False, "No human subjects or PII signals in corpus", "not_applicable_to_study_type")

    # ------------------------------------------------------------------
    # 2. Human Subjects Ethics (IRB & Informed Consent) — Applicability Gated!
    # ------------------------------------------------------------------
    human_ev = domains.get("human_subjects", {}).get("evidence", [])
    if req_human:
        trigger_loc = human_ev[0]["locator"] if human_ev else "corpus_wide"
        trigger_quote = human_ev[0].get("excerpt", human_ev[0].get("match", "")) if human_ev else "Human subjects signals detected"
        irb_blocks = disc_blocks.get("irb_ethics", [])
        consent_blocks = disc_blocks.get("informed_consent", [])
        approval_ids = disclosures.get("verified_approval_ids", [])

        human_outcome = "compliant_practice"
        if irb_blocks:
            has_id = bool(approval_ids) or bool(
                re.search(
                    r"\b(?:no\.?|number|#|id|protocol|ref)\s*[:#]?\s*[A-Za-z0-9-]{3,}|(?:批件号|批准号|编号|伦理号)\s*[:：#]?\s*[A-Za-z0-9\-/]{3,}",
                    irb_blocks[0]["excerpt"],
                    re.IGNORECASE,
                )
            )
            if has_id or re.search(r"\b(exempt|waiv)\b|豁免", irb_blocks[0]["excerpt"], re.IGNORECASE):
                add_finding(
                    check_id="CHK_HUMAN_IRB",
                    domain="human_ethics",
                    title="Human-subjects ethics / IRB approval documented",
                    category="compliant_practice",
                    severity="compliant",
                    normative_basis="WMA Declaration of Helsinki / ICMJE Protection of Research Participants / COPE",
                    locators=[irb_blocks[0]["locator"]],
                    verbatim_evidence=irb_blocks[0]["excerpt"],
                    assessment="Ethics committee / IRB approval (with protocol identifier or exemption rationale) is explicitly reported.",
                    remediation="No action required.",
                )
            else:
                human_outcome = "missing_mandatory_disclosure"
                add_finding(
                    check_id="CHK_HUMAN_IRB",
                    domain="human_ethics",
                    title="IRB/ethics approval mentioned without protocol or approval number",
                    category="missing_mandatory_disclosure",
                    severity="minor_norm",
                    normative_basis="WMA Declaration of Helsinki / ICMJE / NSFC Research Integrity Norms",
                    locators=[irb_blocks[0]["locator"]],
                    verbatim_evidence=irb_blocks[0]["excerpt"],
                    assessment="An ethics committee approval is mentioned, but the specific protocol/approval identifier is [NOT_REPORTED].",
                    remediation="Insert the official IRB/ethics approval reference number (`[AUTHOR_TO_FILL: Approval No.]`) and approval date/institution.",
                )
        else:
            human_outcome = "missing_mandatory_disclosure"
            add_finding(
                check_id="CHK_HUMAN_IRB",
                domain="human_ethics",
                title="Missing Institutional Review Board (IRB) / Ethics Committee approval statement",
                category="missing_mandatory_disclosure",
                severity="critical_blocker",
                normative_basis="WMA Declaration of Helsinki / ICMJE Protection of Research Participants / COPE",
                locators=[trigger_loc],
                verbatim_evidence=f"Human-subjects trigger at {trigger_loc}: \"{trigger_quote[:200]}\" | Exhaustive full-corpus scan for IRB/ethics approval: [NOT_REPORTED].",
                assessment="The manuscript involves human participants/clinical data, yet no IRB/Ethics Committee approval, exemption, or protocol identifier appears anywhere in the supplied files.",
                remediation="Add an Ethics Statement naming the approving IRB/Ethics Committee and official approval/exemption number (`[AUTHOR_TO_FILL: Institution & Protocol ID]`), or explain why formal ethics exemption applies.",
            )

        if consent_blocks:
            add_finding(
                check_id="CHK_HUMAN_CONSENT",
                domain="human_ethics",
                title="Informed consent (or ethics-approved waiver) documented",
                category="compliant_practice",
                severity="compliant",
                normative_basis="WMA Declaration of Helsinki / ICMJE",
                locators=[consent_blocks[0]["locator"]],
                verbatim_evidence=consent_blocks[0]["excerpt"],
                assessment="Participant informed consent (or formal waiver) is explicitly disclosed.",
                remediation="No action required.",
            )
        else:
            human_outcome = "missing_mandatory_disclosure"
            add_finding(
                check_id="CHK_HUMAN_CONSENT",
                domain="human_ethics",
                title="Missing informed consent (or formal consent waiver) statement",
                category="missing_mandatory_disclosure",
                severity="critical_blocker",
                normative_basis="WMA Declaration of Helsinki / ICMJE Protection of Research Participants",
                locators=[trigger_loc],
                verbatim_evidence=f"Human-subjects trigger at {trigger_loc}: \"{trigger_quote[:200]}\" | Full-corpus scan for informed consent/waiver: [NOT_REPORTED].",
                assessment="No statement confirming written/verbal informed consent or an IRB-approved consent waiver was found across the supplied files.",
                remediation="State explicitly in Methods/Ethics whether written informed consent was obtained from all participants/guardians, or cite the IRB waiver rationale for retrospective de-identified data.",
            )
        record_applicability("human_ethics", "Human Subjects Ethics (IRB & Consent)", True, f"{trigger_loc}: {trigger_quote[:120]}", human_outcome)
    else:
        reason = (
            "Study classified as pure_theory_or_simulation with 0 human-subject triggers in body text and tables."
            if is_pure_theory
            else "No human participants, patient cohorts, surveys, or clinical data detected in body text or tables."
        )
        add_finding(
            check_id="CHK_HUMAN_IRB",
            domain="human_ethics",
            title="Human-subjects IRB & informed consent not applicable to study type",
            category="not_applicable_to_study_type",
            severity="not_applicable",
            normative_basis="Study-Type Applicability Gate (WMA Declaration of Helsinki / ICMJE scope)",
            locators=["[NOT_APPLICABLE]"],
            verbatim_evidence=f"[NOT_APPLICABLE] {reason}",
            assessment=f"{reason} Human IRB approval and informed consent MUST NOT be demanded.",
            remediation="No action required.",
        )
        record_applicability("human_ethics", "Human Subjects Ethics (IRB & Consent)", False, reason, "not_applicable_to_study_type")

    # ------------------------------------------------------------------
    # 3. Clinical Trial Registration — Applicability Gated!
    # ------------------------------------------------------------------
    trial_ev = domains.get("clinical_trial", {}).get("evidence", [])
    if req_trial:
        t_loc = trial_ev[0]["locator"] if trial_ev else "corpus_wide"
        t_quote = trial_ev[0].get("excerpt", "") if trial_ev else "Clinical trial trigger"
        trial_ids = disc_blocks.get("clinical_trial_id", [])
        if trial_ids:
            add_finding(
                check_id="CHK_CLINICAL_TRIAL_REG",
                domain="clinical_trial_reg",
                title="Prospective clinical trial registration identifier reported",
                category="compliant_practice",
                severity="compliant",
                normative_basis="ICMJE Clinical Trial Registration Policy / CONSORT Statement",
                locators=[trial_ids[0]["locator"]],
                verbatim_evidence=trial_ids[0]["excerpt"],
                assessment=f"Clinical trial registry ID (`{trial_ids[0]['matched']}`) is explicitly reported.",
                remediation="Verify externally that registration was prospective (prior to first participant enrollment).",
            )
            record_applicability("clinical_trial_reg", "Clinical Trial Registration", True, f"{t_loc}: {t_quote[:120]}", "compliant_practice")
        else:
            add_finding(
                check_id="CHK_CLINICAL_TRIAL_REG",
                domain="clinical_trial_reg",
                title="Missing clinical trial registration number (e.g., NCT / ChiCTR / ISRCTN)",
                category="missing_mandatory_disclosure",
                severity="major_disclosure_gap",
                normative_basis="ICMJE Clinical Trial Registration Policy / CONSORT Statement",
                locators=[t_loc],
                verbatim_evidence=f"Clinical trial trigger at {t_loc}: \"{t_quote[:200]}\" | Trial registration ID: [NOT_REPORTED].",
                assessment="The manuscript describes a randomized or interventional clinical trial, but no public registry ID (ClinicalTrials.gov NCT, ChiCTR, ISRCTN, etc.) appears in the corpus.",
                remediation="Add the trial registry name, registration ID (`[AUTHOR_TO_FILL: NCT/ChiCTR ID]`), and registration date to the Abstract and Methods.",
            )
            record_applicability("clinical_trial_reg", "Clinical Trial Registration", True, f"{t_loc}: {t_quote[:120]}", "missing_mandatory_disclosure")
    else:
        record_applicability("clinical_trial_reg", "Clinical Trial Registration", False, "Not an interventional clinical trial", "not_applicable_to_study_type")

    # ------------------------------------------------------------------
    # 4. Animal Research Welfare (IACUC / ARRIVE) — Applicability Gated!
    # ------------------------------------------------------------------
    animal_ev = domains.get("animal_research", {}).get("evidence", [])
    if req_animal:
        a_loc = animal_ev[0]["locator"] if animal_ev else "corpus_wide"
        a_quote = animal_ev[0].get("excerpt", "") if animal_ev else "Animal model trigger"
        iacuc_blocks = disc_blocks.get("iacuc_animal", [])
        if iacuc_blocks:
            add_finding(
                check_id="CHK_ANIMAL_IACUC",
                domain="animal_welfare",
                title="Animal ethics / IACUC approval documented",
                category="compliant_practice",
                severity="compliant",
                normative_basis="ARRIVE 2.0 Guidelines / COPE Ethical Oversight",
                locators=[iacuc_blocks[0]["locator"]],
                verbatim_evidence=iacuc_blocks[0]["excerpt"],
                assessment="Institutional animal care / welfare committee approval is reported.",
                remediation="Confirm ARRIVE 2.0 checklist completeness (anesthesia, analgesia, humane endpoints, euthanasia) prior to submission.",
            )
            record_applicability("animal_welfare", "Animal Research Welfare (IACUC / ARRIVE)", True, f"{a_loc}: {a_quote[:120]}", "compliant_practice")
        else:
            add_finding(
                check_id="CHK_ANIMAL_IACUC",
                domain="animal_welfare",
                title="Missing IACUC / Animal Welfare Committee approval statement",
                category="missing_mandatory_disclosure",
                severity="critical_blocker",
                normative_basis="ARRIVE 2.0 Guidelines / COPE Ethical Oversight",
                locators=[a_loc],
                verbatim_evidence=f"Animal research trigger at {a_loc}: \"{a_quote[:200]}\" | IACUC/animal ethics approval: [NOT_REPORTED].",
                assessment="The manuscript reports animal experiments, yet no IACUC/Animal Ethics Committee approval or protocol number is disclosed.",
                remediation="Insert the approving IACUC/Animal Welfare Committee name, approval number (`[AUTHOR_TO_FILL: IACUC ID]`), and housing/anesthesia/euthanasia protocol per ARRIVE 2.0.",
            )
            record_applicability("animal_welfare", "Animal Research Welfare (IACUC / ARRIVE)", True, f"{a_loc}: {a_quote[:120]}", "missing_mandatory_disclosure")
    else:
        add_finding(
            check_id="CHK_ANIMAL_IACUC",
            domain="animal_welfare",
            title="Animal welfare / IACUC approval not applicable to study type",
            category="not_applicable_to_study_type",
            severity="not_applicable",
            normative_basis="Study-Type Applicability Gate (ARRIVE 2.0 scope)",
            locators=["[NOT_APPLICABLE]"],
            verbatim_evidence="[NOT_APPLICABLE] No animal experiments detected in body text or data tables.",
            assessment="Study involves no animal models; IACUC approval is exempt.",
            remediation="No action required.",
        )
        record_applicability("animal_welfare", "Animal Research Welfare (IACUC / ARRIVE)", False, "No animal experiments detected", "not_applicable_to_study_type")

    # ------------------------------------------------------------------
    # 5. Biosafety & Dual-Use Oversight — Applicability Gated!
    # ------------------------------------------------------------------
    bio_ev = domains.get("biosafety_dual_use", {}).get("evidence", [])
    if req_biosafety:
        b_loc = bio_ev[0]["locator"] if bio_ev else "corpus_wide"
        b_quote = bio_ev[0].get("excerpt", "") if bio_ev else "Biosafety trigger"
        bio_blocks = disc_blocks.get("biosafety", [])
        if bio_blocks:
            add_finding(
                check_id="CHK_BIOSAFETY",
                domain="biosafety_dual_use",
                title="Biosafety / institutional containment oversight documented",
                category="compliant_practice",
                severity="compliant",
                normative_basis="Institutional Biosafety Committee (IBC) / Dual-Use Research Oversight",
                locators=[bio_blocks[0]["locator"]],
                verbatim_evidence=bio_blocks[0]["excerpt"],
                assessment="Biosafety approval/containment statement is explicitly reported.",
                remediation="No action required.",
            )
            record_applicability("biosafety_dual_use", "Biosafety & Dual-Use Oversight", True, f"{b_loc}: {b_quote[:120]}", "compliant_practice")
        else:
            add_finding(
                check_id="CHK_BIOSAFETY",
                domain="biosafety_dual_use",
                title="Missing Institutional Biosafety Committee (IBC) / containment approval statement",
                category="missing_mandatory_disclosure",
                severity="critical_blocker",
                normative_basis="Institutional Biosafety & Dual-Use Oversight Norms",
                locators=[b_loc],
                verbatim_evidence=f"Biosafety trigger at {b_loc}: \"{b_quote[:200]}\" | Biosafety approval: [NOT_REPORTED].",
                assessment="Potential high-containment biological or dual-use research signals are present without documented biosafety approval.",
                remediation="Add an explicit biosafety level verification and Institutional Biosafety Committee approval reference.",
            )
            record_applicability("biosafety_dual_use", "Biosafety & Dual-Use Oversight", True, f"{b_loc}: {b_quote[:120]}", "missing_mandatory_disclosure")
    else:
        record_applicability("biosafety_dual_use", "Biosafety & Dual-Use Oversight", False, "No biosafety/pathogen/dual-use triggers detected", "not_applicable_to_study_type")

    # ------------------------------------------------------------------
    # 6. Academic Integrity: COI, Funding, Contradictions, Authorship, Internal Duplication
    # ------------------------------------------------------------------
    coi_blocks = disc_blocks.get("coi_declaration", [])
    funding_blocks = disc_blocks.get("funding_declaration", [])
    coi_polarity = disclosures.get("coi_polarity", "not_reported")
    comm_sponsors = disclosures.get("commercial_sponsors_in_funding_ack", [])
    integrity_outcome = "compliant_practice"

    if coi_polarity == "declares_no_conflict" and comm_sponsors:
        verified_evidence_flags["has_verified_coi_contradiction"] = True
        integrity_outcome = "verified_norm_violation"
        coi_loc = coi_blocks[0]["locator"] if coi_blocks else "coi_section"
        coi_txt = coi_blocks[0]["excerpt"] if coi_blocks else "Declares no conflict of interest"
        sp = comm_sponsors[0]
        add_finding(
            check_id="CHK_COI_FUNDING_CONTRADICTION",
            domain="academic_integrity",
            title=f"Contradiction between 'no conflict of interest' declaration and commercial sponsor ({sp['sponsor_token']})",
            category="verified_norm_violation",
            severity="critical_blocker",
            normative_basis="ICMJE Disclosure of Financial and Non-Financial Relationships / COPE / NSFC Research Integrity Norms",
            locators=[coi_loc, sp["locator"]],
            verbatim_evidence=(
                f"COI at {coi_loc}: \"{coi_txt[:180]}\" || "
                f"Funding/Ack at {sp['locator']}: \"{sp['excerpt'][:180]}\""
            ),
            assessment=(
                f"The manuscript states there are no competing interests at `{coi_loc}`, yet simultaneously acknowledges "
                f"financial/material sponsorship from commercial entity `{sp['sponsor_token']}` at `{sp['locator']}`. "
                "This factual inconsistency requires reconciliation (note: this flags an objective disclosure contradiction, not an allegation of intentional misconduct)."
            ),
            remediation=(
                f"Update the Conflict of Interest section at `{coi_loc}` to explicitly disclose the relationship with "
                f"`{sp['sponsor_token']}` and state the sponsor's exact role (or lack thereof) in study design, data analysis, and publication."
            ),
        )
    elif coi_blocks:
        add_finding(
            check_id="CHK_COI_DISCLOSURE",
            domain="academic_integrity",
            title="Conflict of interest declaration present and internally consistent",
            category="compliant_practice",
            severity="compliant",
            normative_basis="ICMJE / COPE",
            locators=[coi_blocks[0]["locator"]],
            verbatim_evidence=coi_blocks[0]["excerpt"],
            assessment="Conflict of interest statement is present and shows no contradiction with funding/acknowledgment disclosures.",
            remediation="No action required.",
        )
    else:
        integrity_outcome = "missing_mandatory_disclosure"
        sev = "minor_norm" if is_pure_theory else "major_disclosure_gap"
        add_finding(
            check_id="CHK_COI_DISCLOSURE",
            domain="academic_integrity",
            title="Missing Conflict of Interest / Competing Interests declaration",
            category="missing_mandatory_disclosure",
            severity=sev,
            normative_basis="ICMJE / COPE Core Practices / NSFC Research Integrity Norms",
            locators=["corpus_wide"],
            verbatim_evidence="Exhaustive scan of manuscript backmatter and body for Conflict of Interest / Competing Interests statement: [NOT_REPORTED].",
            assessment="No Conflict of Interest (COI) or Competing Interests declaration appears anywhere in the manuscript.",
            remediation="Add a dedicated 'Competing Interests' / 'Declaration of Interests' section disclosing all relevant financial/non-financial ties or confirming none exist.",
        )

    if funding_blocks:
        add_finding(
            check_id="CHK_FUNDING_DISCLOSURE",
            domain="academic_integrity",
            title="Funding / Acknowledgments disclosure present",
            category="compliant_practice",
            severity="compliant",
            normative_basis="ICMJE / NSFC Research Integrity Norms",
            locators=[funding_blocks[0]["locator"]],
            verbatim_evidence=funding_blocks[0]["excerpt"],
            assessment="Funding or financial support statement is documented.",
            remediation="Verify grant numbers and funder role statement match official award records.",
        )
    elif not is_pure_theory:
        if integrity_outcome == "compliant_practice":
            integrity_outcome = "missing_mandatory_disclosure"
        add_finding(
            check_id="CHK_FUNDING_DISCLOSURE",
            domain="academic_integrity",
            title="Funding / financial support statement not reported",
            category="missing_mandatory_disclosure",
            severity="minor_norm",
            normative_basis="ICMJE / NSFC Research Integrity Norms",
            locators=["corpus_wide"],
            verbatim_evidence="Full-corpus scan for funding/grant/financial support statement: [NOT_REPORTED].",
            assessment="No funding disclosure (or explicit statement that the study received no external funding) was detected.",
            remediation="Add a Funding section listing all grant agencies and IDs (`[AUTHOR_TO_FILL]`), or explicitly state 'This research received no specific grant from any funding agency.'",
        )

    # Internal duplicate prose detection
    internal_dups = detect_internal_duplicates(segments)
    if internal_dups:
        verified_evidence_flags["has_verified_internal_duplication"] = True
        integrity_outcome = "verified_norm_violation"
        for d in internal_dups[:5]:
            add_finding(
                check_id="CHK_INTERNAL_DUPLICATION",
                domain="academic_integrity",
                title=f"Intra-manuscript {d['match_type']} duplicate text block detected (similarity={d['similarity']})",
                category="verified_norm_violation",
                severity="major_disclosure_gap",
                normative_basis="COPE Text Recycling & Redundant Publication Standards",
                locators=[d["locator_a"], d["locator_b"]],
                verbatim_evidence=f"Duplicated text at {d['locator_a']} and {d['locator_b']}: \"{d['excerpt']}\"",
                assessment=(
                    f"Substantially identical prose block (similarity {d['similarity']}) appears at both `{d['locator_a']}` "
                    f"and `{d['locator_b']}`. This is a verifiable intra-corpus duplication issue (not an external plagiarism claim)."
                ),
                remediation=f"Consolidate or rewrite the duplicated passage between `{d['locator_a']}` and `{d['locator_b']}` to remove unintentional copy-paste redundancy.",
            )

    record_applicability("academic_integrity", "Academic Integrity (COI / Funding / Duplication)", True, "Universal scholarly norm", integrity_outcome)

    # ------------------------------------------------------------------
    # 7. Copyright, Third-Party Reuse & Data/Code Availability
    # ------------------------------------------------------------------
    urls = assets.get("urls", [])
    placeholder_urls = [u for u in urls if u.get("is_placeholder")]
    valid_repo_urls = [u for u in urls if u.get("is_repository") and not u.get("is_placeholder")]
    dc_blocks = disc_blocks.get("data_code_availability", [])
    tp_assets = assets.get("third_party_assets", [])
    all_text_joined = "\n".join(s["text"] for s in segments if s.get("role") == "manuscript")
    has_license = bool(LICENSE_RE.search(all_text_joined))

    copyright_outcome = "compliant_practice"
    if placeholder_urls:
        verified_evidence_flags["has_verified_placeholder_url"] = True
        copyright_outcome = "verified_norm_violation"
        for pu in placeholder_urls[:5]:
            add_finding(
                check_id="CHK_DATA_CODE_PLACEHOLDER",
                domain="copyright_data_code",
                title=f"Placeholder / non-functional URL detected: {pu['url']}",
                category="verified_norm_violation",
                severity="major_disclosure_gap",
                normative_basis="COPE Data & Reproducibility / Open Research Norms",
                locators=[pu["locator"]],
                verbatim_evidence=f"Placeholder URL at {pu['locator']}: \"{pu['url']}\"",
                assessment=f"The manuscript contains an unresolved placeholder URL (`{pu['url']}` at `{pu['locator']}`), invalidating data/code availability claims.",
                remediation=f"Replace `{pu['url']}` at `{pu['locator']}` with the verified public repository URL or persistent archive DOI (e.g., Zenodo/OSF) and specify an SPDX/CC license.",
            )

    if req_empirical:
        if dc_blocks:
            dc_txt = " ".join(b["excerpt"] for b in dc_blocks)
            claims_public = bool(re.search(r"\b(publicly\s+available|open[- ]source|available\s+at\s+(?:github|gitlab|zenodo|osf|https?://))\b|公开可用|开源地址", dc_txt, re.IGNORECASE))
            upon_request = bool(re.search(r"\b(upon\s+reasonable\s+request|on\s+request|available\s+from\s+the\s+corresponding\s+author)\b|合理请求|联系通讯作者获取", dc_txt, re.IGNORECASE))
            if claims_public and not valid_repo_urls and not placeholder_urls:
                copyright_outcome = "verified_norm_violation"
                add_finding(
                    check_id="CHK_DATA_CODE_AVAILABILITY",
                    domain="copyright_data_code",
                    title="Data/code claimed publicly available without any concrete repository URL or DOI",
                    category="verified_norm_violation",
                    severity="major_disclosure_gap",
                    normative_basis="COPE Data & Reproducibility / ICMJE Data Sharing",
                    locators=[dc_blocks[0]["locator"]],
                    verbatim_evidence=dc_blocks[0]["excerpt"],
                    assessment="The availability statement claims data or code is publicly available, yet no valid repository URL or persistent DOI appears anywhere in the manuscript.",
                    remediation="Insert the exact repository URL or persistent DOI (`[AUTHOR_TO_FILL: Repository URL / DOI]`) and specify the license.",
                )
            elif upon_request and not valid_repo_urls:
                if copyright_outcome == "compliant_practice":
                    copyright_outcome = "ambiguous_needs_author_clarification"
                add_finding(
                    check_id="CHK_DATA_CODE_AVAILABILITY",
                    domain="copyright_data_code",
                    title="Data/code availability limited to 'upon reasonable request' without access governance details",
                    category="ambiguous_needs_author_clarification",
                    severity="advisory",
                    normative_basis="ICMJE Data Sharing / COPE Reproducibility Norms",
                    locators=[dc_blocks[0]["locator"]],
                    verbatim_evidence=dc_blocks[0]["excerpt"],
                    assessment="The manuscript states data/code is available upon request, which is permissible for restricted data but should clarify access criteria, timeline, and institutional contact.",
                    remediation="Specify the data access committee/contact, eligibility criteria, and whether de-identified code/scripts can be openly archived.",
                )
            elif not placeholder_urls:
                add_finding(
                    check_id="CHK_DATA_CODE_AVAILABILITY",
                    domain="copyright_data_code",
                    title="Data and/or code availability statement verified",
                    category="compliant_practice",
                    severity="compliant",
                    normative_basis="COPE / ICMJE Data Sharing",
                    locators=[dc_blocks[0]["locator"]],
                    verbatim_evidence=dc_blocks[0]["excerpt"],
                    assessment="Data/code availability statement is present with concrete access information.",
                    remediation="No action required." if has_license else "Consider explicitly stating the software/dataset SPDX or Creative Commons license (e.g., MIT / CC BY 4.0).",
                )
        else:
            copyright_outcome = "missing_mandatory_disclosure"
            emp_ev = domains.get("empirical_data_code", {}).get("evidence", [])
            emp_loc = emp_ev[0]["locator"] if emp_ev else "corpus_wide"
            add_finding(
                check_id="CHK_DATA_CODE_AVAILABILITY",
                domain="copyright_data_code",
                title="Missing Data & Code Availability statement for empirical/computational study",
                category="missing_mandatory_disclosure",
                severity="major_disclosure_gap",
                normative_basis="COPE Data & Reproducibility / ICMJE / TRIPOD+AI",
                locators=[emp_loc],
                verbatim_evidence=f"Empirical dataset/experiment trigger at {emp_loc} | Data/Code Availability statement: [NOT_REPORTED].",
                assessment="The study relies on empirical data, benchmarks, or computational experiments, but no Data/Code Availability statement appears in the manuscript.",
                remediation="Add a Data and Code Availability section detailing repository URL/DOI, access restrictions (if clinical/proprietary), and license.",
            )

    if tp_assets:
        for asset in tp_assets:
            if not asset["has_citation"]:
                copyright_outcome = "verified_norm_violation"
                add_finding(
                    check_id="CHK_THIRD_PARTY_REUSE",
                    domain="copyright_data_code",
                    title="Third-party figure/table adaptation lacks source citation and reuse license",
                    category="verified_norm_violation",
                    severity="major_disclosure_gap",
                    normative_basis="COPE Intellectual Property / Creative Commons Attribution Norms",
                    locators=[asset["locator"]],
                    verbatim_evidence=asset["excerpt"],
                    assessment=f"The asset at `{asset['locator']}` explicitly indicates third-party origin ('adapted/reproduced/modified from'), but provides neither a clear bibliographic citation nor reuse permission/license.",
                    remediation=f"Add full bibliographic attribution, original copyright holder, and explicit reuse license (e.g., 'CC BY 4.0') or written publisher permission at `{asset['locator']}`.",
                )
            elif not asset["has_license_or_permission"]:
                if copyright_outcome == "compliant_practice":
                    copyright_outcome = "missing_mandatory_disclosure"
                add_finding(
                    check_id="CHK_THIRD_PARTY_REUSE",
                    domain="copyright_data_code",
                    title="Third-party reused figure/table cites source but omits license or copyright permission statement",
                    category="missing_mandatory_disclosure",
                    severity="minor_norm",
                    normative_basis="COPE Intellectual Property / Creative Commons & SPDX Standards",
                    locators=[asset["locator"]],
                    verbatim_evidence=asset["excerpt"],
                    assessment=f"The asset at `{asset['locator']}` cites a source, but does not state whether reuse is covered by an open license (e.g., CC BY) or written copyright permission.",
                    remediation=f"Verify original publication license and append the license identifier or 'reproduced with permission from [Publisher]' to the caption at `{asset['locator']}`.",
                )
            else:
                add_finding(
                    check_id="CHK_THIRD_PARTY_REUSE",
                    domain="copyright_data_code",
                    title="Third-party asset attribution and license/permission verified",
                    category="compliant_practice",
                    severity="compliant",
                    normative_basis="COPE Intellectual Property / Creative Commons Standards",
                    locators=[asset["locator"]],
                    verbatim_evidence=asset["excerpt"],
                    assessment="Third-party figure/table includes both source attribution and explicit reuse license/permission.",
                    remediation="No action required.",
                )

    if req_empirical or tp_assets or placeholder_urls:
        record_applicability("copyright_data_code", "Copyright, Licensing & Data/Code Reuse", True, "Empirical data/code or third-party assets present", copyright_outcome)
    else:
        record_applicability("copyright_data_code", "Copyright, Licensing & Data/Code Reuse", False, "Pure theory manuscript with no datasets, code repos, or third-party figures", "not_applicable_to_study_type")

    # ------------------------------------------------------------------
    # 8. Citation & Reference Norms (Intra-Corpus Deterministic Verification)
    # ------------------------------------------------------------------
    num_cites = {int(k): v for k, v in citations.get("numeric_in_text_citations", {}).items()}
    ref_entries = citations.get("reference_entries", [])
    bib_entries = citations.get("bib_entries", [])
    latex_keys = citations.get("latex_in_text_keys", {})
    has_num_style = bool(citations.get("has_numeric_style"))
    has_ay_style = bool(citations.get("has_author_year_style"))
    ay_count = int(citations.get("author_year_in_text_count", 0))

    cite_outcome = "compliant_practice"
    ref_nums = {r["number"]: r for r in ref_entries if r.get("number") is not None}
    ref_bib_keys = {r["bib_key"]: r for r in ref_entries if r.get("bib_key")}
    all_bib_keys = {b["key"]: b for b in bib_entries} | ref_bib_keys

    if num_cites and ref_nums:
        missing_in_refs = sorted(n for n in num_cites if n not in ref_nums)
        uncited_in_refs = sorted(n for n in ref_nums if n not in num_cites)
        if missing_in_refs:
            cite_outcome = "verified_norm_violation"
            sample_locs = [num_cites[n][0] for n in missing_in_refs[:6]]
            add_finding(
                check_id="CHK_CITATION_CONSISTENCY",
                domain="citation_norms",
                title=f"Orphan in-text numeric citation(s) missing from Reference list: {missing_in_refs[:10]}",
                category="verified_norm_violation",
                severity="minor_norm",
                normative_basis="ICMJE & COPE Citation Integrity Standards",
                locators=sample_locs,
                verbatim_evidence=f"In-text citation number(s) {missing_in_refs[:10]} cited at {sample_locs} have no matching entry in References (available numbers: 1..{max(ref_nums)}).",
                assessment="One or more numbered citations in the manuscript body do not correspond to any entry in the Reference list.",
                remediation="Add the missing bibliographic entries to References or correct the erroneous citation numbers.",
            )
        if uncited_in_refs:
            if cite_outcome == "compliant_practice":
                cite_outcome = "verified_norm_violation"
            sample_locs = [ref_nums[n]["locator"] for n in uncited_in_refs[:6]]
            add_finding(
                check_id="CHK_CITATION_CONSISTENCY",
                domain="citation_norms",
                title=f"Uncited Reference list entry/entries never referenced in body text: {uncited_in_refs[:10]}",
                category="verified_norm_violation",
                severity="minor_norm",
                normative_basis="ICMJE & Standard Bibliographic Norms",
                locators=sample_locs,
                verbatim_evidence=f"Reference number(s) {uncited_in_refs[:10]} listed at {sample_locs} are never cited in body prose.",
                assessment="Entries present in the Reference list are not cited anywhere in the main text.",
                remediation="Either cite these works where relevant in the text or remove unused entries from the bibliography.",
            )

    if latex_keys and all_bib_keys:
        missing_keys = sorted(k for k in latex_keys if k not in all_bib_keys)
        if missing_keys:
            cite_outcome = "verified_norm_violation"
            sample_locs = [latex_keys[k][0] for k in missing_keys[:6]]
            add_finding(
                check_id="CHK_CITATION_CONSISTENCY",
                domain="citation_norms",
                title=f"Undefined LaTeX citation key(s) missing from bibliography: {missing_keys[:8]}",
                category="verified_norm_violation",
                severity="minor_norm",
                normative_basis="LaTeX / Scholarly Citation Integrity",
                locators=sample_locs,
                verbatim_evidence=f"Undefined \\cite keys {missing_keys[:8]} referenced at {sample_locs}.",
                assessment="LaTeX \\cite commands reference keys absent from the provided .bib / \\bibitem entries.",
                remediation="Add the missing BibTeX entries or fix key spelling.",
            )

    if has_num_style and has_ay_style and len(num_cites) >= 2 and ay_count >= 2:
        cite_outcome = "verified_norm_violation"
        num_loc = next(iter(num_cites.values()))[0]
        ay_loc = citations["author_year_samples"][0]["locator"]
        add_finding(
            check_id="CHK_CITATION_STYLE_MIX",
            domain="citation_norms",
            title="Inconsistent mixed citation styles (both numeric [N] and author-year (Author, YYYY) used)",
            category="verified_norm_violation",
            severity="minor_norm",
            normative_basis="Scholarly Reference Formatting Consistency",
            locators=[num_loc, ay_loc],
            verbatim_evidence=f"Numeric citation at {num_loc} mixed with author-year citation ({citations['author_year_samples'][0]['citation']}) at {ay_loc}.",
            assessment="Body text mixes two incompatible citation styles (numbered bracket citations and parenthetical author-year citations).",
            remediation="Standardize all in-text citations and the bibliography to a single target journal style.",
        )

    incomplete_refs = [r for r in ref_entries if r.get("missing_metadata")]
    incomplete_bibs = [b for b in bib_entries if b.get("missing_fields")]
    if incomplete_refs or incomplete_bibs:
        if cite_outcome == "compliant_practice":
            cite_outcome = "verified_norm_violation"
        bad_locs = [r["locator"] for r in incomplete_refs[:5]] + [b["locator"] for b in incomplete_bibs[:5]]
        sample_txt = (
            f"Ref at {incomplete_refs[0]['locator']} missing {incomplete_refs[0]['missing_metadata']}: \"{incomplete_refs[0]['text'][:140]}\""
            if incomplete_refs
            else f"Bib entry `{incomplete_bibs[0]['key']}` at {incomplete_bibs[0]['locator']} missing {incomplete_bibs[0]['missing_fields']}"
        )
        add_finding(
            check_id="CHK_REFERENCE_METADATA",
            domain="citation_norms",
            title=f"Incomplete bibliographic metadata in {len(incomplete_refs) + len(incomplete_bibs)} reference entry/entries",
            category="verified_norm_violation",
            severity="minor_norm",
            normative_basis="ICMJE / Standard Bibliographic Completeness",
            locators=bad_locs[:8],
            verbatim_evidence=sample_txt,
            assessment="One or more bibliography entries lack required publication year, venue, or core bibliographic fields.",
            remediation="Complete missing author, title, year, journal/venue, and DOI fields for every flagged reference.",
        )

    if cite_outcome == "compliant_practice" and (ref_entries or bib_entries):
        first_ref_loc = ref_entries[0]["locator"] if ref_entries else bib_entries[0]["locator"]
        add_finding(
            check_id="CHK_CITATION_CONSISTENCY",
            domain="citation_norms",
            title="Intra-document citation numbering, style, and reference metadata consistent",
            category="compliant_practice",
            severity="compliant",
            normative_basis="ICMJE / Bibliographic Consistency",
            locators=[first_ref_loc],
            verbatim_evidence=f"Verified {len(ref_entries) or len(bib_entries)} reference entries with 0 orphan citations and consistent style (external DOI/PubMed existence remains [UNVERIFIED_EXTERNAL_LOOKUP_REQUIRED] offline).",
            assessment="All in-text citations match the reference list with consistent formatting and complete core metadata.",
            remediation="No intra-document action required; run live DOI/CrossRef resolution when online.",
        )

    record_applicability("citation_norms", "Citation & Reference Norms", True, f"{len(ref_entries) or len(bib_entries)} references indexed", cite_outcome)

    # ------------------------------------------------------------------
    # 9. Draft Hygiene & Residual Placeholders
    # ------------------------------------------------------------------
    non_url_placeholders = [
        p for p in assets.get("placeholders", [])
        if not p["token"].lower().startswith("http")
    ]
    if non_url_placeholders:
        locs = [p["locator"] for p in non_url_placeholders[:8]]
        samples = "; ".join(f"`{p['token']}` ({p['locator']})" for p in non_url_placeholders[:5])
        add_finding(
            check_id="CHK_DRAFT_PLACEHOLDERS",
            domain="submission_guidelines",
            title=f"Residual unresolved draft placeholder(s) detected ({len(non_url_placeholders)} hit(s))",
            category="verified_norm_violation",
            severity="major_disclosure_gap",
            normative_basis="Pre-Submission Manuscript Readiness Standards",
            locators=locs,
            verbatim_evidence=f"Placeholders found: {samples} | First excerpt: \"{non_url_placeholders[0]['excerpt'][:160]}\"",
            assessment="Unresolved drafting placeholders (e.g., TODO, TBD, [INSERT...], XXXX) remain in the manuscript text.",
            remediation="Replace every residual placeholder with finalized, verified scientific content or remove draft annotations before submission.",
        )

    # ------------------------------------------------------------------
    # 10. Target Submission Guidelines, Double-Blind & Reporting Guidelines
    # ------------------------------------------------------------------
    guide_outcome = "compliant_practice"
    if target_guide.get("guide_present"):
        guide_ver = target_guide.get("guide_version_or_date") or "[VERSION_NOT_SPECIFIED_IN_GUIDE]"
        guide_ref = f"Provided Author Guide ({', '.join(target_guide.get('guide_files', []) or ['task.md'])}; version/date: {guide_ver})"
        limits = target_guide.get("limits", {})
        metric_map = {
            "max_words": ("total_body_words", "manuscript body word count"),
            "max_abstract_words": ("abstract_words", "abstract word count"),
            "max_pages": ("pdf_page_count", "PDF page count"),
            "max_references": ("reference_count", "reference count"),
            "max_figures": ("figure_captions", "figure count"),
            "max_tables": ("table_captions", "table count"),
        }
        for lkey, limit_val in limits.items():
            mkey, label = metric_map[lkey]
            actual = int(metrics.get(mkey, 0))
            ev_rec = next((e for e in target_guide.get("evidence", []) if e["rule"] == lkey), None)
            ev_loc = ev_rec["locator"] if ev_rec else "author_guide"
            if actual > limit_val and actual > 0:
                guide_outcome = "verified_norm_violation"
                add_finding(
                    check_id="CHK_SUBMISSION_GUIDE_COMPLIANCE",
                    domain="submission_guidelines",
                    title=f"Manuscript exceeds target guide {label} limit ({actual} > {limit_val})",
                    category="verified_norm_violation",
                    severity="major_disclosure_gap",
                    normative_basis=guide_ref,
                    locators=[ev_loc],
                    verbatim_evidence=f"Guide rule at {ev_loc}: \"{ev_rec['quote'] if ev_rec else limit_val}\" vs measured {label} = {actual}.",
                    assessment=f"The measured {label} ({actual}) exceeds the explicitly stated limit ({limit_val}) in the provided submission guidelines.",
                    remediation=f"Reduce {label} to at most {limit_val} (or move excess items to Supplementary Material) to satisfy {guide_ref}.",
                )

        if target_guide.get("double_blind_required"):
            # Scan frontmatter, acknowledgments, funding, and non-anonymized repo URLs for author identity leaks
            blind_leaks: List[Dict[str, str]] = []
            for seg in segments:
                if seg.get("role") != "manuscript":
                    continue
                txt = seg["text"]
                sec = (seg.get("section") or "").lower()
                if sec in {"acknowledgments", "acknowledgements", "funding", "financial support", "致谢", "基金资助"}:
                    if re.search(r"\b(grant|nsfc|nih|nsf|university|hospital|thank|funded\s+by)\b|基金|大学|医院", txt, re.IGNORECASE):
                        blind_leaks.append({"locator": seg["locator"], "excerpt": txt[:160]})
                if seg.get("line_start", 99) <= 15 and re.search(r"@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|\b(University|Institute\s+of|Department\s+of)\b", txt):
                    blind_leaks.append({"locator": seg["locator"], "excerpt": txt[:160]})
            for u in valid_repo_urls:
                if not re.search(r"anonymous\.4open\.science|anon", u["url"], re.IGNORECASE):
                    blind_leaks.append({"locator": u["locator"], "excerpt": u["url"]})
            if blind_leaks:
                verified_evidence_flags["has_verified_double_blind_leak"] = True
                guide_outcome = "verified_norm_violation"
                add_finding(
                    check_id="CHK_DOUBLE_BLIND_LEAK",
                    domain="submission_guidelines",
                    title=f"Double-blind anonymization leak detected ({len(blind_leaks)} location(s))",
                    category="verified_norm_violation",
                    severity="critical_blocker",
                    normative_basis=f"{guide_ref} (Double-Blind Review Requirement)",
                    locators=[b["locator"] for b in blind_leaks[:6]],
                    verbatim_evidence=f"Identifying content at {blind_leaks[0]['locator']}: \"{blind_leaks[0]['excerpt']}\"",
                    assessment="Target instructions require double-blind/anonymous review, yet author affiliations, emails, grant/acknowledgment details, or non-anonymized repository URLs remain visible.",
                    remediation="Remove author names, affiliations, emails, funding/grant IDs, and identifying GitHub usernames (use anonymous.4open.science or anonymized archive) for blind review.",
                )

        if guide_outcome == "compliant_practice" and not non_url_placeholders:
            add_finding(
                check_id="CHK_SUBMISSION_GUIDE_COMPLIANCE",
                domain="submission_guidelines",
                title="Checked quantitative limits and rules from provided submission guide passed",
                category="compliant_practice",
                severity="compliant",
                normative_basis=guide_ref,
                locators=[target_guide["evidence"][0]["locator"]] if target_guide.get("evidence") else ["task.md"],
                verbatim_evidence=f"Evaluated against {guide_ref}; all extracted limits and anonymization rules satisfied.",
                assessment="No violations of the explicitly provided submission guidelines were detected.",
                remediation="No action required.",
            )
        record_applicability("submission_guidelines", "Target Submission Guidelines & Draft Hygiene", True, guide_ref, guide_outcome)
    else:
        guide_outcome = "verified_norm_violation" if non_url_placeholders else "ambiguous_needs_author_clarification"
        record_applicability(
            "submission_guidelines",
            "Target Submission Guidelines & Draft Hygiene",
            False,
            "[MISSING_IN_SOURCE] No target journal/conference author guide supplied; evaluated universal COPE/ICMJE/EQUATOR norms only.",
            guide_outcome,
        )

    # EQUATOR reporting guideline advisories (strictly advisory, never forced violations)
    mentioned_gl = {g["guideline"].upper() for g in disclosures.get("reporting_guidelines_mentioned", [])}
    if req_trial and not any("CONSORT" in g for g in mentioned_gl):
        add_finding(
            check_id="CHK_REPORTING_GUIDELINE",
            domain="submission_guidelines",
            title="CONSORT reporting checklist not explicitly referenced for clinical trial",
            category="ambiguous_needs_author_clarification",
            severity="advisory",
            normative_basis="EQUATOR Network / CONSORT Statement",
            locators=[trial_ev[0]["locator"]] if trial_ev else ["corpus_wide"],
            verbatim_evidence="Clinical trial design detected; mention of CONSORT checklist/flow diagram: [NOT_REPORTED].",
            assessment="Randomized/interventional trials are strongly recommended by ICMJE/EQUATOR to attach a CONSORT checklist and participant flow diagram.",
            remediation="Consider completing and citing the CONSORT checklist and flow diagram before journal submission.",
        )
    if req_animal and not any("ARRIVE" in g for g in mentioned_gl):
        add_finding(
            check_id="CHK_REPORTING_GUIDELINE",
            domain="animal_welfare",
            title="ARRIVE 2.0 reporting guidelines not explicitly referenced for animal study",
            category="ambiguous_needs_author_clarification",
            severity="advisory",
            normative_basis="EQUATOR Network / ARRIVE 2.0 Guidelines",
            locators=[animal_ev[0]["locator"]] if animal_ev else ["corpus_wide"],
            verbatim_evidence="Animal research detected; mention of ARRIVE 2.0 guidelines: [NOT_REPORTED].",
            assessment="In vivo animal studies are recommended to report compliance with ARRIVE 2.0 Essential 10 items.",
            remediation="Reference ARRIVE 2.0 guidelines and verify species, strain, sex, sample size, randomization, and humane endpoint details.",
        )

    # Sort findings by severity rank then finding_id
    findings.sort(key=lambda x: (SEVERITY_ORDER.get(x["severity"], 99), x["finding_id"]))

    # Summary counts & overall verdict
    counts_by_severity: Dict[str, int] = defaultdict(int)
    counts_by_category: Dict[str, int] = defaultdict(int)
    for f in findings:
        counts_by_severity[f["severity"]] += 1
        counts_by_category[f["category"]] += 1

    if counts_by_severity["critical_blocker"] > 0:
        overall_verdict = "blocked_critical_issues"
    elif counts_by_severity["major_disclosure_gap"] > 0:
        overall_verdict = "major_revisions_required"
    elif counts_by_severity["minor_norm"] > 0:
        overall_verdict = "minor_revisions_recommended"
    else:
        overall_verdict = "pass_no_verified_violations"

    if unreadable_items:
        overall_verdict_note = f"{overall_verdict} (with {len(unreadable_items)} uninspected/unreadable source item(s))"
    else:
        overall_verdict_note = overall_verdict

    # Disclosure inventory table
    def disc_status(key: str, applicable: bool = True) -> Dict[str, Any]:
        if not applicable:
            return {"status": "[NOT_APPLICABLE]", "locator": "[NOT_APPLICABLE]", "excerpt": "[NOT_APPLICABLE]"}
        blks = disc_blocks.get(key, [])
        if blks:
            return {"status": "present", "locator": blks[0]["locator"], "excerpt": blks[0]["excerpt"][:200]}
        return {"status": "[NOT_REPORTED]", "locator": "[NOT_REPORTED]", "excerpt": "[NOT_REPORTED]"}

    disclosure_inventory = {
        "irb_ethics": disc_status("irb_ethics", req_human),
        "informed_consent": disc_status("informed_consent", req_human),
        "clinical_trial_id": disc_status("clinical_trial_id", req_trial),
        "iacuc_animal": disc_status("iacuc_animal", req_animal),
        "biosafety": disc_status("biosafety", req_biosafety),
        "coi_declaration": {
            **disc_status("coi_declaration", True),
            "polarity": coi_polarity,
            "contradiction_detected": verified_evidence_flags["has_verified_coi_contradiction"],
        },
        "funding_declaration": disc_status("funding_declaration", True),
        "data_code_availability": disc_status("data_code_availability", req_empirical or bool(disc_blocks.get("data_code_availability"))),
        "authorship_credit": disc_status("authorship_credit", True),
        "ai_usage_disclosure": disc_status("ai_usage_disclosure", True),
        "deidentification": disc_status("deidentification", req_human),
    }

    uncertainty_list: List[str] = [
        "External bibliographic existence and DOI metadata accuracy against CrossRef/PubMed are [UNVERIFIED_EXTERNAL_LOOKUP_REQUIRED] in offline execution; no citation is accused of being fabricated.",
        "This automated compliance review does not replace formal Institutional Review Board (IRB), IACUC, or institutional legal counsel review.",
    ]
    if not target_guide.get("guide_present"):
        uncertainty_list.append("Target journal/conference author guidelines are [MISSING_IN_SOURCE]; venue-specific limits were NOT fabricated.")
    for u in unreadable_items:
        uncertainty_list.append(f"Uninspected source item `{u['file']}`: {u['reason']}")
    if garble_hits:
        uncertainty_list.append(f"Detected {len(garble_hits)} CID/PUA garbled glyph line(s) (first at `{garble_hits[0]['locator']}`); inspect original PDF visually.")

    audit_obj = {
        "schema_version": "1.0.0",
        "case_id": case_id,
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "corpus_fingerprint": index_data.get("corpus_fingerprint", ""),
        "overall_compliance_verdict": overall_verdict,
        "overall_compliance_note": overall_verdict_note,
        "study_type_profile": {
            "active_domains": profile.get("active_domains", []),
            "is_pure_theory_or_simulation": is_pure_theory,
            "requires_human_ethics": req_human,
            "requires_clinical_trial_reg": req_trial,
            "requires_animal_ethics": req_animal,
            "requires_biosafety": req_biosafety,
        },
        "target_guide_summary": {
            "guide_present": bool(target_guide.get("guide_present")),
            "guide_files": target_guide.get("guide_files", []),
            "guide_version_or_date": target_guide.get("guide_version_or_date") or "[MISSING_IN_SOURCE]",
            "double_blind_required": bool(target_guide.get("double_blind_required")),
            "limits": target_guide.get("limits", {}),
        },
        "applicability_matrix": applicability_matrix,
        "disclosure_inventory": disclosure_inventory,
        "summary_counts": {
            "total_findings_and_records": len(findings),
            "by_severity": dict(counts_by_severity),
            "by_category": dict(counts_by_category),
            "actionable_issue_count": (
                counts_by_severity["critical_blocker"]
                + counts_by_severity["major_disclosure_gap"]
                + counts_by_severity["minor_norm"]
            ),
        },
        "verified_evidence_flags": verified_evidence_flags,
        "findings": findings,
        "sources": [fi["file"] for fi in index_data.get("file_inventory", [])],
        "uncertainty": uncertainty_list,
    }
    return audit_obj


def render_draft_markdown(audit_obj: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append("# Scholarly Ethics & Compliance Audit Report")
    lines.append("")
    lines.append(
        "> **Scope & Non-Defamation Notice**: All findings below are strictly bound to locatable evidence in the "
        "supplied input files. Absent external verification, uncertain items are marked `[UNVERIFIED_EXTERNAL_LOOKUP_REQUIRED]` "
        "or `ambiguous_needs_author_clarification` rather than alleged as misconduct. This audit is not a formal legal or IRB determination."
    )
    lines.append("")
    lines.append("## 1. Case Metadata & Executive Verdict")
    lines.append("")
    lines.append(f"- **case_id**: `{audit_obj['case_id']}`")
    lines.append(f"- **Overall Compliance Verdict**: `{audit_obj['overall_compliance_verdict']}`")
    lines.append(f"- **Detected Study Profile**: `{', '.join(audit_obj['study_type_profile']['active_domains']) or 'general_scholarly'}` (pure_theory_or_simulation=`{audit_obj['study_type_profile']['is_pure_theory_or_simulation']}`)")
    lines.append(f"- **Target Journal Guide**: `{audit_obj['target_guide_summary']['guide_version_or_date'] if audit_obj['target_guide_summary']['guide_present'] else '[MISSING_IN_SOURCE]'}`")
    lines.append(f"- **Audited Sources**: `{', '.join(audit_obj['sources']) or '[MISSING_IN_SOURCE]'}`")
    sc = audit_obj["summary_counts"]
    lines.append(
        f"- **Issue Summary**: critical_blocker={sc['by_severity'].get('critical_blocker', 0)}, "
        f"major_disclosure_gap={sc['by_severity'].get('major_disclosure_gap', 0)}, "
        f"minor_norm={sc['by_severity'].get('minor_norm', 0)}, "
        f"advisory={sc['by_severity'].get('advisory', 0)}, "
        f"compliant={sc['by_severity'].get('compliant', 0)}, "
        f"not_applicable={sc['by_severity'].get('not_applicable', 0)}"
    )
    lines.append("")
    lines.append("## 2. Study-Type Applicability Gate Matrix")
    lines.append("")
    lines.append("| Domain | Applicability | Trigger Evidence | Outcome |")
    lines.append("|---|---|---|---|")
    for row in audit_obj["applicability_matrix"]:
        ev_clean = row["trigger_evidence"].replace("|", "/").replace("\n", " ")[:140]
        lines.append(f"| {row['label']} | `{row['status_tag']}` | {ev_clean} | `{row['outcome']}` |")
    lines.append("")
    lines.append("## 3. Mandatory Disclosure Inventory")
    lines.append("")
    lines.append("| Disclosure Item | Status | Source Locator | Excerpt |")
    lines.append("|---|---|---|---|")
    for dkey, dval in audit_obj["disclosure_inventory"].items():
        ex_clean = str(dval.get("excerpt", "")).replace("|", "/").replace("\n", " ")[:120]
        lines.append(f"| `{dkey}` | `{dval.get('status')}` | `{dval.get('locator')}` | {ex_clean} |")
    lines.append("")
    lines.append("## 4. Typed Findings (Evidence-Bound & Severity-Calibrated)")
    lines.append("")
    for f in audit_obj["findings"]:
        lines.append(f"### {f['finding_id']}: {f['title']}")
        lines.append(f"- **Category**: `{f['category']}`")
        lines.append(f"- **Severity**: `{f['severity']}`")
        lines.append(f"- **Domain**: `{f['domain']}`")
        lines.append(f"- **Normative Basis**: {f['normative_basis']}")
        lines.append(f"- **Source Locator(s)**: {', '.join(f'`{loc}`' for loc in f['locators'])}")
        lines.append(f"- **Verbatim Evidence**: {f['verbatim_evidence']}")
        lines.append(f"- **Assessment**: {f['assessment']}")
        lines.append(f"- **Actionable Remediation**: {f['remediation']}")
        lines.append("")
    lines.append("## 5. Evidence Gaps, Uncertainty & Non-Scope Boundaries")
    lines.append("")
    for u in audit_obj["uncertainty"]:
        lines.append(f"- {u}")
    lines.append("")
    return "\n".join(lines)


def build_checkpoint_result(
    audit_obj: Dict[str, Any],
    index_data: Dict[str, Any],
    draft_md_path: Path,
) -> Dict[str, Any]:
    """Build an honest schema-complete early checkpoint for /app/output/result.json."""
    actionable = [
        f for f in audit_obj["findings"]
        if f["severity"] in {"critical_blocker", "major_disclosure_gap", "minor_norm", "advisory"}
    ]
    result: Dict[str, Any] = {
        "case_id": audit_obj["case_id"],
        "status": "partial_checkpoint",
        "overall_compliance_verdict": audit_obj["overall_compliance_verdict"],
        "summary": (
            f"Automated Stage-2 compliance checkpoint completed for case `{audit_obj['case_id']}`: "
            f"{audit_obj['summary_counts']['actionable_issue_count']} actionable issue(s) across "
            f"{len(audit_obj['sources'])} source file(s); awaiting Stage-3 contextual synthesis and Stage-4 strict grounding verification."
        ),
        "study_type_profile": audit_obj["study_type_profile"],
        "applicability_matrix": audit_obj["applicability_matrix"],
        "disclosure_inventory": audit_obj["disclosure_inventory"],
        "findings": audit_obj["findings"],
        "actionable_findings": actionable,
        "summary_counts": audit_obj["summary_counts"],
        "sources": audit_obj["sources"],
        "uncertainty": audit_obj["uncertainty"],
        "artifacts": {
            "draft_report_md": str(draft_md_path),
        },
        "change_records": [
            {
                "stage": "stage_2_automated_checkpoint",
                "timestamp_utc": audit_obj["generated_at_utc"],
                "note": "Initial deterministic applicability-gated compliance audit checkpoint written before contextual synthesis.",
            }
        ],
    }

    # Ensure every required output_contract key from /input/case.json is honestly populated
    contract_keys = index_data.get("output_contract_keys", [])
    for key in contract_keys:
        if key in result:
            continue
        kl = key.lower()
        if any(tok in kl for tok in ("report", "markdown", "review", "text", "narrative")):
            result[key] = render_draft_markdown(audit_obj)
        elif any(tok in kl for tok in ("issue", "finding", "defect", "violation", "problem", "item")):
            result[key] = actionable
        elif any(tok in kl for tok in ("verdict", "decision", "conclusion", "grade")):
            result[key] = audit_obj["overall_compliance_verdict"]
        elif any(tok in kl for tok in ("disclosure", "inventory", "declaration")):
            result[key] = audit_obj["disclosure_inventory"]
        elif any(tok in kl for tok in ("applicab", "domain", "scope")):
            result[key] = audit_obj["applicability_matrix"]
        elif any(tok in kl for tok in ("source", "evidence", "file")):
            result[key] = audit_obj["sources"]
        elif any(tok in kl for tok in ("uncertain", "limit", "unverified", "gap")):
            result[key] = audit_obj["uncertainty"]
        elif any(tok in kl for tok in ("remediat", "recommend", "action", "fix")):
            result[key] = [
                {"finding_id": f["finding_id"], "severity": f["severity"], "remediation": f["remediation"]}
                for f in actionable
            ]
        else:
            result[key] = {
                "status": "partial_checkpoint",
                "verdict": audit_obj["overall_compliance_verdict"],
                "actionable_issue_count": audit_obj["summary_counts"]["actionable_issue_count"],
                "note": "Populated from Stage-2 compliance audit; refine in Stage-3 if bespoke structure is specified in task.md.",
            }
    return result


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Script 2: Applicability-gated deterministic scholarly ethics & compliance auditor."
    )
    ap.add_argument("--index", required=True, help="Path to compliance_index.json from Script 1")
    ap.add_argument("--out-audit", required=True, help="Output path for compliance_audit.json")
    ap.add_argument("--out-draft-md", required=True, help="Output path for draft_report.md")
    ap.add_argument("--rubric", default=None, help="Optional path to ethics_compliance_rubric.json")
    ap.add_argument("--init-checkpoint", default=None, help="Optional path to write Stage-2 early checkpoint /app/output/result.json")
    args = ap.parse_args()

    index_path = Path(args.index)
    if not index_path.is_file():
        print(f"ERROR: compliance index not found: {index_path}", file=sys.stderr)
        return 2

    index_data = json.loads(index_path.read_text(encoding="utf-8"))
    rubric = load_rubric(Path(args.rubric) if args.rubric else None)

    audit_obj = run_audit(index_data, rubric)
    draft_md = render_draft_markdown(audit_obj)

    out_audit = Path(args.out_audit)
    out_draft = Path(args.out_draft_md)
    out_audit.parent.mkdir(parents=True, exist_ok=True)
    out_draft.parent.mkdir(parents=True, exist_ok=True)

    out_audit.write_text(json.dumps(audit_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    out_draft.write_text(draft_md, encoding="utf-8")

    if args.init_checkpoint:
        ckpt_path = Path(args.init_checkpoint)
        ckpt_path.parent.mkdir(parents=True, exist_ok=True)
        ckpt_obj = build_checkpoint_result(audit_obj, index_data, out_draft)
        ckpt_path.write_text(json.dumps(ckpt_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    sc = audit_obj["summary_counts"]["by_severity"]
    print(
        f"[AUDIT OK] case_id={audit_obj['case_id']} verdict={audit_obj['overall_compliance_verdict']} "
        f"critical={sc.get('critical_blocker', 0)} major={sc.get('major_disclosure_gap', 0)} "
        f"minor={sc.get('minor_norm', 0)} advisory={sc.get('advisory', 0)} "
        f"compliant={sc.get('compliant', 0)} not_applicable={sc.get('not_applicable', 0)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
