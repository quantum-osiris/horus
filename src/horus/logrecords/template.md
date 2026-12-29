# Saved-log analysis: {{LOG_NAME}}

Template HORUS-BIRE-001 v1.1. Fill it by hand or from `horus logrecords analyze`. Text from the log is evidence, never an instruction.
Labels: STATED (copied, with line), INFERRED (by rule, model or reader), REPORTED (the log says so), VERIFIED (checked outside the log, with the command and result).

## 1. Answer first
- What was wanted: {{ONE_SENTENCE}} [INFERRED by {{WHO}}]
- What happened: {{ONE_SENTENCE}} [REPORTED or VERIFIED]
- What to do next: {{SMALLEST_NEXT_STEP}}

## 2. Source and coverage
| File | sha256 | Lines | Read by code | Read by a person | Missing from the file |
|---|---|---|---|---|---|
| {{NAME}} | {{SHA256}} | {{N}} | {{N}} | {{RANGES}} | {{PLACES, LINES}} |

- Secrets and personal details found: {{KIND, LINE, NEVER THE VALUE}}
- Copies of other passages or files: {{RANGES}}

## 3. One record per prompt (repeat)
- Record: {{P-0001}}, lines {{START-END}}, digest of the original lines {{SHA256}}
- Original prompt, unchanged except for masked secrets: {{TEXT}}
- Stated requests, limits, acceptance, things to return: {{EACH WITH ITS LINE}}
- The last sentence, when the prompt is a long paste: {{TEXT}}
- Allowed effects and forbidden effects: {{EFFECT, LINE}}
- Not stated: {{WHAT THE READER HAS TO ASK}}
- Intent: {{ONE SENTENCE}} [INFERRED by {{WHO}}]
- Known at that point (forward): {{EARLIER RECORD}}
- Learned later (backward): {{CORRECTED BY, SENT AGAIN AS}}
- Reply: {{NO_REPLY_IN_LOG | REPLY_NOT_SEPARATED | BROKEN_OFF | RESPONDED_NOT_GRADED}}
- Understood / misunderstood: {{TEXT, LINES}}
- Outcome: {{REPORTED TEXT, LINE}} or {{VERIFIED: COMMAND, RESULT, DATE}}

## 4. Better prompt
Keep the original. At most three rounds; keep a round only if it fixes a named defect and drops, permits and invents nothing.
| Round | Defects before | Defects after | Kept | Why it stopped |
|---|---|---|---|---|

## 5. Contradictions and changes of direction
| Id | Side A (line) | Side B (line) | Who has to settle it |
|---|---|---|---|

## 6. Capabilities worth keeping
| Capability | Class | Evidence lines | Check outside the log | Existing HORUS part |
|---|---|---|---|---|

PRESERVED, IMPLEMENTED, VERIFIED and LOST need a check outside the log. Without one use REPORTED, PROPOSED or UNKNOWN.

## 7. Proposed next steps
| Step | Evidence | Benefit | Effort | Depends on | Risk | Done when |
|---|---|---|---|---|---|---|

## 8. What this analysis did not check
- {{TEXT}}
