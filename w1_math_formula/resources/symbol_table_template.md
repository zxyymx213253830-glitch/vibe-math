# Reusable Formula Breakdown, Symbol Table & Derivation Audit Template

> Use this template to produce human-readable, verifiable formula analysis deliverables under `/app/output/` alongside `/app/output/result.json`. Replace bracketed placeholders with grounded values; never fabricate absent fields—use `[NOT_REPORTED]`, `[UNREADABLE]`, `[ASSUMPTION_UNSTATED]`, `[MISSING_IN_SOURCE]`, or `[INSUFFICIENT_EVIDENCE]`.

---

## 1. Case & Evidence Sufficiency Summary

- **Case ID**: `<verbatim case_id from /input/case.json>`
- **Run Status**: `<success | partial | insufficient_evidence | unreadable>`
- **Indexed Sources**: `<SRC-01 (path, format), SRC-02 (path, format), ...>`
- **Equations Extracted**: `<total>` (Clean: `<n>`, Degraded: `<n>`, Unreadable: `<n>`)
- **Recomputable Raw Data Available**: `<yes | no ([MISSING_IN_SOURCE])>`
- **Verification Engine Backend**: `<sympy-x.y.z | stdlib_ast_numeric>`

---

## 2. Canonical Equation Catalog

| eq_id | Source Eq. No. / XML ID | Canonical LaTeX | Readability | Exact Source Locator | Cross-Refs |
|---|---|---|---|---|---|
| `EQ-001` | `(1)` / `disp-formula-1` | `...` | `clean` | `SRC-01 / sec_2 / p_4` (or `page 2`) | `—` |
| `EQ-002` | `(2)` / `disp-formula-2` | `[UNREADABLE]` | `unreadable (cid_glyph)` | `SRC-01 / page 3` (crop: `/app/work/crops/...`) | `EQ-001` |

---

## 3. Grounded Symbol & Variable Table

| Symbol | Definition | Units / SI Dimensions | Domain / Range | Provenance Tier | First-Definition Locator & Verbatim Quote | Overload / Issue |
|---|---|---|---|---|---|---|
| `$x$` | `<definition>` | `m` (`L`) | `$x > 0$` | `explicit_in_source` | `SRC-01 / sec_2 / p_3`: `"where x denotes ..."` | `None` |
| `$\alpha$` | `[NOT_REPORTED]` | `[NOT_REPORTED]` | `[NOT_REPORTED]` | `not_reported` | `[MISSING_IN_SOURCE]` | `UNDEFINED_SYMBOL` |

---

## 4. Step-by-Step Derivation & Assumption Audit

### Derivation `<DERIV-01>`: `<Goal / Claim>`

- **Dependencies**: `EQ-001`, `EQ-002`
- **Explicit Source Assumptions**: `<list with locators>`
- **Unstated Assumptions Detected**: `<[ASSUMPTION_UNSTATED]: nonzero_denominator ...>`

| Step | Expression | Operation | Transition Verification | Witness / Counterexample / Notes |
|---|---|---|---|---|
| `S0` | `...` | `initial` | `—` | From `EQ-001` |
| `S1` | `...` | `differentiate (t)` | `PASS (sympy_diff)` | Exact symbolic match |
| `S2` | `...` | `algebraic_equiv` | `FAIL (sign_mismatch)` | Witness: `{a: 1.2, b: 0.7}`, prev=`0.25`, curr=`3.61` |

---

## 5. Dimensional Homogeneity, Numerical Substitution & Limiting Checks

### 5.1 Dimensional Homogeneity (7-SI Base: `M, L, T, I, Theta, N, J`)

| Check ID | Equation | LHS Dimension | RHS Dimension | Status | Findings |
|---|---|---|---|---|---|
| `DIM-01` | `EQ-001` | `M L T^-2` | `M L T^-2` | `PASS` | All additive terms and transcendental arguments consistent |

### 5.2 Numerical Substitution & Recomputation

| Check ID | Equation | Grounded Inputs | Computed Value | Reported / Expected Value | Rel. Error / OOM Gap | Status |
|---|---|---|---|---|---|---|
| `NUM-01` | `EQ-001` | `{m: 2.0, a: 3.0}` | `6.0` | `6.0` | `0.0` / `0.0` | `PASS` |
| `NUM-02` | `EQ-003` | `Missing: [k_eff]` | `[INSUFFICIENT_EVIDENCE]` | `[NOT_REPORTED]` | `—` | `INSUFFICIENT_INPUTS` |

### 5.3 Limiting & Boundary Cases

| Check ID | Expression | Limit | Computed Limit | Expected Limit | Status |
|---|---|---|---|---|---|
| `LIM-01` | `EQ-001` | `x -> 0+` | `1` | `1` | `PASS` |

---

## 6. Uncertainty, Gaps & Manual-Takeover Boundaries

1. **Missing / Unreadable Items**: `<List every [MISSING_IN_SOURCE], [UNREADABLE], [NOT_REPORTED], [INSUFFICIENT_EVIDENCE] item>`
2. **Unstated Assumptions**: `<List every [ASSUMPTION_UNSTATED] finding>`
3. **Human Verification Takeover Points**: `<Exact page/crop/section where a human reader should intervene>`
