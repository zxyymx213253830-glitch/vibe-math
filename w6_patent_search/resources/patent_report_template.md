# Patent & Technical Literature Search Report Template

> **Mandatory Scope & Legal Disclaimer `[NOT_LEGAL_ADVICE]`**
> This report provides structured technical prior-art, patent-family, and scientific-literature retrieval for R&D intelligence and audit verification only. It is **NOT** a patentability opinion, Freedom-to-Operate (FTO) clearance, infringement assessment, patent valuation, or legal advice. Consult qualified patent counsel for legal opinions.

---

## 1. Search Scope, Cutoff & Source Authorization Matrix

| Field | Value |
|---|---|
| `case_id` | `<verbatim case_id from /input/case.json>` |
| Search Mode | `<prior_art / fto_scoping_non_legal / landscape_and_topic / number_lookup>` |
| Priority Cutoff Date | `<YYYY-MM-DD or N/A (landscape)>` |
| Execution Environment | `LOCAL_CORPUS_ONLY [NOT_EXECUTED_OFFLINE]` |
| Official Legal Status | `UNKNOWN_UNVERIFIED_OFFLINE [LEGAL_STATUS_UNVERIFIED]` |
| Family Scope | `Observed corpus links only [FAMILY_COVERAGE_OBSERVED_ONLY]` |

### Source Inventory & Green / Yellow / Red Authorization Tiers

| Source File / DB | Doc Count | Record Type | Auth Tier (`GREEN`/`YELLOW`/`RED`) | Extraction Backend / OCR | Display & Verification Boundary |
|---|---|---|---|---|---|
| `<file_or_source>` | `<N>` | `<patent / npl>` | `<GREEN / YELLOW / RED>` | `<pymupdf / structured / tesseract>` | `<permitted display & official-check note>` |

---

## 2. Target Technical Problem & Feature Decomposition

| Feature ID | Technical Element | Key Functional / Structural Constraints | Suggested IPC / CPC Anchors | Search Keywords / Synonyms |
|---|---|---|---|---|
| `F1` | `<Core composition / mechanism>` | `<Quantitative or structural constraint>` | `<e.g., H01M 10/0525>` | `<synonym 1, synonym 2>` |
| `F2` | `<Secondary element>` | `<Constraint>` | `<IPC/CPC>` | `<synonyms>` |

---

## 3. Reproducible Search Queries (Number Lookups vs. Topic & NPL Queries)

### 3.1 Number-Lookup Queries
| Query Number | Normalized ID | Lookup Status | Matched Doc / Stage Pair | Observed Family ID | Source Locator |
|---|---|---|---|---|---|
| `<raw_number>` | `<canonical_id>` | `<EXACT_MATCH / STAGE_ONLY / NOT_FOUND_IN_LOCAL_CORPUS>` | `<doc_id (stage)>` | `<OFAM-001>` | `<file#locator>` |

### 3.2 Patent & NPL Topic Queries (Executed Deterministically on Local Corpus)
| Query ID | Reproducible Boolean / IPC-CPC Query String | Execution Scope | Patent Doc Hits | Unique Family Hits | NPL Hits | Zero-Hit / Adjustment Note |
|---|---|---|---|---|---|---|
| `Q1` | `IPC:H01M 10/0525 AND (...) AND PD<=YYYY-MM-DD` | `LOCAL_CORPUS_ONLY [NOT_EXECUTED_OFFLINE]` | `<N>` | `<M>` | `<K>` | `<note>` |

> **Recommended External Online Queries `[NOT_EXECUTED_OFFLINE]`**: Document any suggested USPTO / Espacenet / CNIPA / WIPO Patentscope / IEEE / Scopus queries clearly labeled as **recommended only — not executed offline**.

---

## 4. Deduplicated Patent Families & Claim-Version Comparison

> **Family & Claim-Scope Boundary `[FAMILY_COVERAGE_OBSERVED_ONLY]` `[CLAIM_SCOPE_NOT_EQUIVALENT_ACROSS_FAMILY]`**
> Observed family groupings rely solely on shared priority/PCT/stage links in `/input`. They are NOT exhaustive INPADOC families, and claim scope differs across jurisdictions and application (`A`/`A1`/`WO`) vs. grant (`B`/`B1`/`B2`) versions.

| Observed Family ID | Representative Doc | Corpus Members (Canonical ID + Stage) | Link Basis (Priority / PCT / Stage Pair) | Earliest Priority Date | Claim Version Inspected | Current Official Legal Status |
|---|---|---|---|---|---|---|
| `OFAM-001` | `<US...B2>` | `<US...B2 (GRANT); CN...A (APP); WO...A1 (PCT)>` | `<shared_priority_or_parent_app_number>` | `<YYYY-MM-DD>` | `<US...B2:GRANT_CLAIMS>` | `UNKNOWN [LEGAL_STATUS_UNVERIFIED]` |

---

## 5. Qualifying Prior-Art & Scientific Comparison Literature Table

### 5.1 Qualifying Patent Candidates (Deduplicated by Observed Family)
| Relevance (`X`/`Y`/`E`/`A`) | Canonical ID (Kind / Stage) | Observed Family | Pub Date / Filing Date | Assignees | IPC / CPC | Claim Version & Locator | Verbatim Key Evidence |
|---|---|---|---|---|---|---|---|
| `<X / Y / E / A>` | `<doc_id>` | `<OFAM-xxx>` | `<pub / filing>` | `<assignee>` | `<codes>` | `<claim_version_tag @ locator>` | `"<verbatim snippet from index>"` |

### 5.2 Scientific Comparison Papers (Non-Patent Literature — NPL)
| Relevance (`X`/`Y`/`A`) | Doc ID / DOI / arXiv | Pub Date (Precision) | Authors & Venue | Technical Method / Key Comparison Point | Source Locator |
|---|---|---|---|---|---|
| `<X / Y / A>` | `<NPL:10.xxxx/...>` | `<YYYY-MM-DD or YYYY>` | `<authors; journal>` | `<comparison vs patent claims>` | `<file#p1>` |

### 5.3 Excluded Post-Dated & Unverified-Date Documents (NOT Cited as Prior Art)
| Doc ID | Record Type | Pub Date / Filing Date | Cutoff Status | Exclusion Rationale |
|---|---|---|---|---|
| `<doc_id>` | `<patent / npl>` | `<dates>` | `POST_DATED_NOT_PRIOR_ART` / `DATE_MISSING_UNVERIFIED` | `<Explicit reason excluded from prior art>` |

---

## 6. Element-by-Element Claim-Feature Matrix

| Doc ID (Stage / Family) | Cutoff Status | Category | `F1` | `F2` | `F3` | Claim-Version & Locator Notes |
|---|---|---|---|---|---|---|
| `<doc_id>` (`<OFAM-xxx>`) | `QUALIFIES_PRIOR_ART_PUBLISHED` | `X` | `DISCLOSED_EXPLICIT` (`claim_1`, `file#p10`) | `DISCLOSED_EXPLICIT` (`claim_1`) | `DISCLOSED_EXPLICIT` (`claim_3`) | `<claim_version_tag; scope not projected to family>` |

### Minimal Cross-Family `Y + Y` Combinations (Where Applicable)
- `<Doc A (OFAM-001)>` (covers `F1, F2`) + `<Doc B (OFAM-002 / NPL)>` (covers `F3`) -> combined feature coverage across distinct families.

---

## 7. Deduplicated Landscape Summary (Family-Level Counts)

- **Raw Documents Indexed**: `<P>` patent documents + `<N>` NPL papers = `<T>` total records.
- **Deduplicated Entities**: `<F>` unique observed patent families (`<P - F>` duplicate family members collapsed) + `<N>` unique NPL papers.
- **Top Assignees (Family-Level)**: `<Assignee A (count); Assignee B (count)>`
- **Top IPC/CPC Subclasses (Family-Level)**: `<H01M (count); ...>`

---

## 8. Uncertainty, OCR/Facsimile Boundaries, Conflicts & Human-Review Checklist

1. **Official Legal Status `[LEGAL_STATUS_UNVERIFIED]`**: Recorded document stage/grant dates come strictly from local snapshots/facsimiles. Live official registers (USPTO Patent Center, EPO Register, CNIPA, WIPO Patentscope) must be queried to confirm maintenance, lapse, opposition, or invalidation.
2. **Offline Scope `[NOT_EXECUTED_OFFLINE]`**: Only `/input` materials were searched. Global recall requires executing the documented queries on authorized official/commercial databases.
3. **Family & Claim-Scope Limits `[FAMILY_COVERAGE_OBSERVED_ONLY]` `[CLAIM_SCOPE_NOT_EQUIVALENT_ACROSS_FAMILY]`**: Verify complete INPADOC families and inspect granted claims per jurisdiction before making business or R&D clearance decisions.
4. **OCR / Facsimile Boundaries `[OCR_BOUNDARY_UNCERTAIN]`**: List any `FACSIMILE_IMAGE_PDF`, `WO_MERGED_OCR_BOUNDARY`, `OCR_MERGED_TOKENS_DETECTED`, or `CID_OR_GARBLED_GLYPHS` flags with exact `file#page` locators.
5. **Source Field Conflicts & Missing Metadata**: List any `SOURCE_FIELD_CONFLICT` items (e.g., metadata CSV vs. original USPTO PDF facsimile date mismatch) and missing fields (`[DATE_MISSING_UNVERIFIED]`, `[DATE_PRECISION_YEAR_ONLY]`).
6. **Non-Legal-Advice Boundary `[NOT_LEGAL_ADVICE]`**: Escalate any `X`, `Y`, or `E` candidates to qualified patent counsel for formal validity or FTO analysis.
