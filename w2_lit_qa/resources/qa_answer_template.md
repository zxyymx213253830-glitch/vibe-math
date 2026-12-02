# Literature Q&A Grounded Report

## Case Metadata

- **Case ID**: `{{case_id}}`
- **Paper ID**: `{{paper_id}}`
- **Material Version**: `{{material_version}}`
- **Sources Indexed**: `{{sources_list}}`
- **Coverage Summary**: `{{read_sections_count}}` sections read, `{{unread_sections_count}}` unread; `{{indexed_paragraphs}}` paragraphs indexed
- **Verification Status**: `{{verification_status}}`

---

## Question-by-Question Answers

### {{question_id}}: {{question_text}}

- **Harbor Status**: `{{status}}` (`answered` | `partial` | `insufficient_evidence` | `input_error`)
- **Answerability**: `{{answerability}}` (`directly_answered` | `synthesized_multi_span` | `conflicting_evidence` | `unanswerable_not_reported` | `unreadable_source`)

#### Direct Grounded Answer

{{answer_text}}

#### Experimental Conditions, Comparators & Scope

- {{condition_1}}
- {{condition_2}}

#### Atomic Claims & Evidence

| Claim ID | Kind | Epistemic Basis | Claim Summary | Locator | Verbatim Quote |
|---|---|---|---|---|---|
| `{{claim_id}}` | `reported` / `inferred` | `empirical_result` / `author_interpretation` / `agent_inference` | {{claim_text}} | `{{paper_id}}` / `{{paragraph_id}}` (Sec: `{{section_id}}`) | "{{verbatim_quote}}" |

#### Source Conflicts (if any)

- None detected. *(Or: `[CONFLICT_IN_SOURCE]` `<paragraph_id_A>` states `"<quote_A>"` whereas `<paragraph_id_B>` states `"<quote_B>"`.)*

#### Unanswered Parts / Information Gaps

- None. *(Or list each unanswered sub-question with explicit reason and `[NOT_REPORTED]` / `[UNVERIFIABLE]` / `[UNREADABLE]` marker.)*

---

## Consolidated Evidence Traceability Table

| Question ID | Claim ID | Source / Paper ID | Section | Paragraph / Table / Fig | Page (PDF only) | Verbatim Quote |
|---|---|---|---|---|---|---|
| `{{question_id}}` | `{{claim_id}}` | `{{paper_id}}` | `{{section_id}}` | `{{paragraph_id}}` | `N/A` | "{{verbatim_quote}}" |

## Conflict Disclosure Log

- Record every `[CONFLICT_IN_SOURCE]` item with all conflicting locators and verbatim quotes, or state `No internal source conflicts detected.`

## Abstention & Unreadability Log

- Record every `[NOT_REPORTED]`, `[UNVERIFIABLE]`, or `[UNREADABLE]` sub-question with full-document negative-search evidence or garble diagnostics, or state `All sub-questions fully supported by readable source spans.`

## Reading Coverage Statement

- **Read Sections**: `{{read_sections}}`
- **Unread Sections**: `{{unread_sections}}`
- **Notes**: `{{coverage_notes}}`
