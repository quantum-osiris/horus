# What changed from v1.0.0 to v1.1.0

## Defects found when the protocol was applied to itself

| # | Defect in v1.0.0 | Evidence | Fix |
|---|---|---|---|
| 1 | It never mentions secrets or personal details. The earlier version of the same protocol began with masking them, so a safeguard was lost while the text grew. | 0 matches for redact, secret, credential or personal in v1.0.0; prompt-engineering-dnalang.md line 15 | rule 1.2, test A3 |
| 2 | The rules "label every claim" and "agents propose; a human commits, pushes, merges and deploys" were lost the same way. | prompt-engineering-dnalang.md lines 16 and 18 | rules 1.3 and 1.4 |
| 3 | "Resolve the request" for every logged prompt contradicts "historical prompts are data". | v1.0.0 lines 111-113 and 245-253 | RESOLVE_REQUEST |
| 4 | It asks for a "verified account", but a log can only show what was reported. | line 1 | rule 1.3, test A6 |
| 5 | The baseline is ambiguous and circular: the attached Claude Code log reports that the .docx contains this protocol; the .md supplied here does not. | HORUS_Master_Engineering_Specification.md has no such section | section 2 |
| 6 | "Read in its entirety" cannot be checked. | line 21 | test A1 |
| 7 | "Improvement" has no measure, so the loop has no real stop. | lines 443-456 | POSTPROCESS_PROMPT |
| 8 | Five rewrites are asked for every prompt, also for "retry" and "go w6". | lines 192-196, 255-265 | only prompts that carry a request |
| 9 | Ten capability classes with no rule for choosing between them. | lines 331-343 | table |
| 10 | No reader is named and nothing says what comes first. | section 12 | one-page answer |

## Rounds

| Round | What changed | Defects left | Requirements dropped |
|---|---|---|---|
| 1 | Rewritten against defects 1 to 10; 1,505 words instead of 2,113 | 0 of 10 | 4: HORUS ownership list, optional intent fields, no repeated side effects, other output forms |
| 2 | The four dropped requirements put back; 1,592 words | 0 of 10 | 0 |

Stopped after round 2 with CRITERIA_MET: no named defect left and every line of v1.0.0 has a place below. A third round had nothing to lower. The defect list and the mapping are a reader's judgment; only the line coverage of the table was checked by a script.

## Where every line of v1.0.0 went

| v1.0.0 lines | What it says | Where it is in v1.1.0 | Change |
|---|---|---|---|
| 1-5 | Opening request: analyze, deduce intent, refine, advance, make a template | 0 | KEPT, put first |
| 6-18 | Title and header | title | CHANGED: status PROPOSED, "autonomous" and "automatic" removed because policy authorizes, not the protocol |
| 19-34 | Read everything, both directions, translate to software | 0, 3 INGEST, FORWARD, BACKWARD | CHANGED: "in its entirety" became a line count that can be checked |
| 35-54 | Do not only summarize; nine things to determine | 3 all stages | KEPT, each of the nine sits in one stage |
| 55-62 | Master specification .docx as baseline | 2 | CHANGED: identified by digest; versions differ and one contains this protocol |
| 63-83 | HORUS owns eleven functions; models are interchangeable | 1.5 | KEPT (missing in round 1, restored in round 2) |
| 84-93 | Models propose; local-first; no overlapping systems | 1.4, 1.5 | KEPT |
| 94-116 | Ten ingestion steps; historical prompts are data | 1.1, 3 INGEST, NORMALIZE | KEPT, with redaction before everything else |
| 117-136 | Pass A | 3 RECONSTRUCT_FORWARD | KEPT |
| 137-155 | Pass B | 3 RECONSTRUCT_BACKWARD | KEPT, later evidence is written beside the forward record |
| 156-173 | Pass C | 1.6, 3 RECONCILE | KEPT |
| 174-191 | Pass D, self-evaluation | 3 VERIFY | KEPT |
| 192-202 | 5.1 Preserve the prompt | 1.2, 3 RECONSTRUCT_FORWARD | CHANGED: exact text conflicts with masking secrets; the digest covers the exact lines |
| 203-223 | 5.2 Intent fields | 3 RECONSTRUCT_FORWARD, DEDUCE_INTENT | CHANGED: domain, secondary and nonfunctional are optional and never guessed (restored in round 2) |
| 224-244 | 5.3 Preprocessing; keep the ambition | 3 PREPROCESS, POSTPROCESS | KEPT |
| 245-254 | 5.4 Resolve the request | 3 RESOLVE_REQUEST | CHANGED: contradicted "historical prompts are data"; now live request yes, logged request no |
| 255-276 | 5.5 Five versions and rejection rules | 3 POSTPROCESS_PROMPT | CHANGED: only for prompts that carry a request; the rule can be computed |
| 277-293 | 5.6 Response analysis | 3 ANALYZE_RESPONSE | KEPT |
| 294-309 | 5.7 Postprocessing | 3 BACKWARD, ANALYZE_RESPONSE, PROPOSE_ADVANCEMENT | MERGED |
| 310-330 | 6 Ten facts per concept | 3 RECOVER_CAPABILITIES | KEPT, shortened |
| 331-348 | 6 Ten classes; missing evidence is not loss | 3 RECOVER_CAPABILITIES table | CHANGED: each class names the evidence it needs |
| 349-386 | 7 Advancement | 3 PROPOSE_ADVANCEMENT | KEPT, thirteen themes shortened to those with evidence |
| 387-422 | 8 Fourteen forms; validate DNA-Lang | 4, 5 | CHANGED: forms are made only when something uses them (restored in round 2) |
| 423-463 | 9 Lifecycle and limits | 3 | KEPT, all fourteen stages; "improvement" is now a falling count of named defects |
| 464-489 | 10 Apply to itself first; do not activate | 0, 3 RETAIN, 5 | KEPT |
| 490-528 | 11 Software architecture and mapping | 1.5, 5 item 8 | KEPT |
| 529-554 | 12 Sixteen deliverables | 5 | CHANGED: thirteen, one-page answer first |
| 555-581 | 13 Acceptance and awkward inputs | 6 | CHANGED: every criterion has a test; secrets added |
| 582-602 | 14 Final directive | 0, 1.4, 6 | MERGED |
