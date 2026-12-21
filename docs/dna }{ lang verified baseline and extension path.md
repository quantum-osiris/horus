# dna::}{::lang: verified baseline and extension path

Dec 19, 2026 · @devin

**Scope.** dna::}{::lang (Dynamic Negentropic Autopoietic - Language) as implemented in quantum-osiris/dnalang-core at main `2f3789ff` (2026-12-15). Section 1 and 2 describe code I read at that commit. Sections 4 and 5 are proposals and are marked PROPOSED. Nothing here was run on hardware or against a cloud service.

**Test evidence.** Main's CI run 49679307829 reports 372 passed, 2 skipped on Python 3.10 and 3.12 (read from the GitHub job logs). I could not rerun the full suite in my sandbox because the core dependency `rfc8785` is not installed there and the repo's rules and mine both need your yes for installs.

## 1. What the language is today

- **One organism per file.** An organism holds circuit genes, key-value genes, one genome block, optional `meta`, `dna` and `metrics` blocks, and an optional `fitness` name.
- **Circuit genes** are parameterised gate templates: gates (18 names, 5 of them biological aliases), `wait`, `echo(X|Y)`, `cleave q -> c` (measure) and `barrier`. The genome instantiates them on physical qubits.
- **Key-value genes** are data: a *rule* gene (ternary `condition` plus an `action`) or a *regulator* gene (`trigger`, `action`, `dependencies`, `outputs`).
- **Types.** Gene parameters are `angle`, `duration` or `int`. `sema.py` folds constants as exact fractions and checks dimensions (scalar, duration, zero), arity, ports, measurement targets, genome bindings and DD parity.
- **Targets.** `Circuit` (flat IR with `validate()`, exact-timing OpenQASM 3, Qiskit), `RuleSet` and `RegulatoryGraph` (canonical JSON plus SHA-256). LCID and PCID identities use RFC 8785. Ledgers exist in versions 1, 2 and 3.
- **Runtime.** The closed action DSL has a tree-walking interpreter under a step budget. Triggers are parsed and checked, but what a rule or regulator *does* at runtime belongs to consumers such as `organism_sim`, not to the language. Circuits run on Aer; an IBM backend exists and is not exercised in CI.
- **Checks beyond sema.** Symbolic invariance audit (needs SymPy), differential conformance against an independent NumPy reference, and an exact OpenQASM 3 round-trip.
- **Not wired in.** `seq_ops.py` is a second "multi-typed sequence" dialect. It is exported and tested, but neither the parser nor the CLI reaches it.

## 2. Your ten requirement areas against the code

| # | Area | Status | Evidence |
| --- | --- | --- | --- |
| 1 | Formal grammar, type system, execution semantics | PARTIAL | Recursive-descent parser and an EBNF summary in `docs/LANGUAGE.md` that had drifted from the code in four places. Dimensional types in `sema.py`. No written execution semantics. |
| 2 | Composable system, service, database and agent abstractions | ABSENT | Regulator genes form a dependency graph, which is the nearest precursor. No system, service, database or agent construct. |
| 3 | Declarative infrastructure and workflow definitions | ABSENT | `RegulatoryGraph`'s topological order is the only workflow-shaped target. No infrastructure declarations. |
| 4 | Compiler and runtime interoperability | PARTIAL, quantum only | OpenQASM 3, Qiskit, Aer, IBM. The TKET path lives in osiris-cli, not here. |
| 5 | Transactional state and migration safety | ABSENT | The ledger records evidence; it does not manage state. |
| 6 | Deterministic authorization | ABSENT in the language | The closed DSL op set and step budget limit what an action can do, and `quarantine.py` gates inbound files. There is no permission or capability construct. |
| 7 | Reproducible execution and provenance | IMPLEMENTED\_AND\_TESTED for circuits | Canonical hashes, LCID/PCID, ledgers v1 to v3; tests `test_lcid_pcid`, `test_ledger*`, `test_rfc8785_conformance` (passing in main's CI; not rerun by me). |
| 8 | Fault detection, recovery and controlled adaptation | PARTIAL | The compiler fails closed. `on_error` is trigger syntax only. Evolutionary search with measured fitness is tested. No recovery construct. |
| 9 | Quantum-classical integration | PARTIAL | Mid-circuit measurement exists. No classical control flow or feed-forward in the language and no backend-selection construct; a feed-forward TKET pass exists as Python. |
| 10 | Testable invariants and measurable behavior | PARTIAL | Built-in checks only (sema, DD parity, invariance, conformance). Users cannot declare invariants. |

Repositioning note: `ROADMAP.md` (2026-10-28) positions dnalang as "the reproducibility layer for quantum experiments". Your new scope is wider, so that file will need an update you approve.

## 3. The grammar as it exists

The normative grammar is now `docs/grammar/dnalang.ebnf` on branch `feat/grammar-conformance`. It covers lexical rules, syntax and three parser-enforced rules (one genome block at most, a genome or a key-value gene required, one organism per file). It adds no syntax.

The syntax core:

```
file         = organism EOF ;
organism     = "organism" IDENT "{" { item } "}" ;
item         = "meta" block | ("dna" | "metrics") block | "gene" gene_body
             | "genome" genome | "fitness" IDENT [";"] ;
block        = "{" { key ":" value [","] } "}" ;
key          = IDENT | keyword ;
value        = STRING | NUMBER | "true" | "false" | list | IDENT ;
list         = "[" { value [","] } "]" ;
gene_body    = kv_gene | circuit_gene ;   (* "{" after the name selects kv_gene *)
kv_gene      = IDENT block ;
circuit_gene = IDENT "(" [param {"," param}] ")" "on" ports "{" {stmt} "}" ;
param        = IDENT ":" ("angle" | "duration" | "int") ;
stmt         = gate_name [args] qubits ";" | "wait" "(" expr ")" qubits ";"
             | "echo" "(" IDENT ")" qubits ";" | "cleave" IDENT "->" IDENT ";"
             | "barrier" qubits ";" ;
genome       = "{" { instance | "gene" kv_gene } "}" ;
instance     = IDENT [args] "@" "[" qindex {"," qindex} "]" ";" ;
expr         = term {("+"|"-") term} ;  term = unary {("*"|"/") unary} ;
unary        = "-" unary | primary ;
primary      = NUMBER | IDENT "(" [expr {"," expr}] ")" | IDENT | "(" expr ")" ;
```

**Open ambiguities (current behavior, pinned by tests, not endorsed):**

- A1: a second `meta` block silently replaces the first.
- A2: a repeated key in a block silently overwrites the earlier value, including fields of a rule or regulator gene.
- A3: a second `fitness` silently wins.
- A4: list elements need no commas.
- A5: an invalid numeral such as `1.2.3` raises `TimingError` with no line and column.
- A6: gate names are case-sensitive while keywords are not.
- A7: strings have no escapes.
- A8: non-ASCII letters are accepted in identifiers.
- A9: a qubit index may be written `1.0`.

A1 to A3 matter most for a governed language, because a file can say two things and the compiler keeps one without saying so.

## 4. Proposed extension path (PROPOSED, not implemented)

**Principles.** Declarative specifications and executable orchestration are separate top-level forms. A specification is pure data that lowers to a hashable IR. Orchestration reaches the world only through adapters, after a policy decision, with a write-ahead ledger entry. dna::}{::lang coordinates PostgreSQL, BigQuery, Kubernetes, Python and quantum backends through adapter contracts and does not reimplement them. Models propose, policy authorizes, adapters execute, evaluators measure.

**Backward compatibility.** A file with no version pragma parses exactly as v0.4 does today, which the new conformance corpus pins. New constructs need `lang dna 0.5;` at the top.

**IR layering.** Source → AST (exists) → typed AST (S3) → target IRs: `Circuit`, `RuleSet`, `RegulatoryGraph` (exist), then `SystemIR` (S4), `PlanIR` (S5), `PolicyIR` (S6) → adapter calls recorded in the ledger (S7).

| Stage | What it adds | How it is verified |
| --- | --- | --- |
| S0 (done, local branch) | Normative grammar file and conformance corpus | 49 tests; drift tests fail when the grammar file or lexer tables change alone |
| S1 | Decide A1 to A5: error, or warning first then error. Positioned numeral errors | Corpus cases flip from "pinned" to "rejected" |
| S2 | Version pragma `lang dna 0.5;` | Every existing example and corpus case is unchanged without it |
| S3 | Typed AST pass and a written typing-rules document (judgments for today's types first) | Golden typed-AST fixtures; every sema error mapped to a typing rule |
| S4 | Declarative `system` block: components, typed `interface`s, external `resource`s named by adapter kind and version, `connect` edges. Lowers to `SystemIR` with a canonical hash. No execution | Hash determinism, unknown adapter kinds rejected, interface type mismatches rejected |
| S5 | `plan` block: steps with declared effects, pre- and postconditions, dependencies. Lowers to a `PlanIR` DAG. Dry-run evaluator only | Cycle and undeclared-effect errors; dry-run traces as fixtures |
| S6 | `policy` block: capability grants. A static check that every declared effect is covered; a deterministic decision function with receipts in the v3 ledger | Same inputs give the same decision bytes; uncovered effects rejected |
| S7 | Adapter runtime contract: describe, plan, apply, verify, rollback. Apply only after an allow decision and a write-ahead ledger entry | A mock adapter with fault injection; ledger order checked |
| S8 | `migration` construct with up, down, schema-hash precondition and expected postcondition. First adapter: SQLite from the standard library for offline tests; Postgres/Neon later as an extra | Round-trip up/down on SQLite; precondition mismatch refuses to apply |
| S9 | `on_failure` per step: retry with bounds, compensate, or halt. Adaptation only as proposals that must pass policy | Injected faults in the mock adapter |
| S10 | Circuits as one component kind; a quantum step references an organism by LCID; backend choice is a resource. Feed-forward waits for the Guppy/HUGR design note already listed in the compiler gap analysis | LCID binding tests; no hardware in tests |
| S11 | `invariant` declarations on systems and plans, checked statically where decidable, otherwise by evaluators whose results are recorded as claims with a status, never promoted automatically | Seeded violations caught; sound cases pass |

**Decisions that are yours:**

- A1 to A3: hard errors now, or warnings for one release first.
- `seq_ops.py`: fold it into the main grammar, keep it as a separate dialect, or retire it.
- Whether to update `ROADMAP.md` to the wider scope.
- Where adapters live: extras inside dnalang-core, or a separate package.

## 5. First increment

Branch `feat/grammar-conformance` off main `2f3789ff`, in my sandbox only. Nothing is pushed.

- **Added:** `docs/grammar/dnalang.ebnf` and `tests/test_grammar_conformance.py`.
- **Changed:** the `parser.py` docstring (it listed `genome` twice and said `fitness` needs a semicolon, which the parser does not require), and a pointer to the grammar file in `docs/LANGUAGE.md`. No parser or lexer behavior changed.
- **Results here:** 49 passed; `ruff check dnalang tests` clean; `git diff --check` clean. Removing a keyword from the grammar file, or adding a gate alias to the lexer, each made one drift test fail, then passed again after restoring.
- **Not run here:** the full suite, because `rfc8785` is not installed in this sandbox. The test file only needs the core dependency, so CI will run it with everything else.
- **Patch copy:** `/mnt/project-files/dnalang-grammar-increment/grammar-conformance.patch`. It applies cleanly to main `2f3789ff`, and the 49 tests pass on the patched tree.
