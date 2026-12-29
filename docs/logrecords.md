# Saved-log analysis (`horus logrecords`)

Reads saved chat and terminal logs and writes one record per prompt: what was asked, what was allowed or forbidden, what came back, and a clearer reusable prompt. It follows protocol HORUS-BIRE-001 v1.1.

`horus devlog FILE` is the quick look: one file up to 2,000,000 bytes and 50,000 lines, recent candidate excerpts, nothing written. Use `horus logrecords` when a long log, or several, need a full record on disk. The two share no code or schema, and this command changes nothing about how `devlog` or the edit guards behave.

It only reads. Text in a log is never run, sent or obeyed. No model, network or new package is used.

```bash
horus logrecords template > analysis.md
horus logrecords analyze LOG [LOG ...] --out NEW_FOLDER [--notes notes.json] [--json]
horus logrecords verify NEW_FOLDER
```

`analyze` exits 0 on success, 1 when a record breaks the schema or a line is unaccounted for, 2 when a file or the notes cannot be used. It never overwrites a folder that has files in it.

## What comes out

| File | Content |
|---|---|
| `report.md` | readable index: files, stages, every prompt in order, contradictions, capabilities |
| `records.jsonl` | one record per different prompt, checked against `intent-record.schema.json` |
| `refinements.jsonl` | original prompt, each round, why it stopped, five versions |
| `analysis.json` | stages, coverage, places where the export hides lines, kind and line of masked secrets, timeline |
| `manifest.json` | sha256 of every input and output |

The same inputs and notes give the same bytes.

## What it can and cannot tell

- It masks known kinds of secrets and personal details before anything else. Pattern matching misses some. Read the output before sharing it, and keep it as private as the log.
- Intent written by a rule is labelled `INFERRED` by `rule`. Notes from a person are labelled `analyst`.
- An outcome in a log stays `NOT_VERIFIED_FROM_LOG`. A log shows what was reported.
- It finds prompts in Claude Code, Antigravity, Vibe, Copilot, Gemini and ChatGPT copies, Markdown headings and JSON Lines. Where a log has no visible border between question and answer it says `REPLY_NOT_SEPARATED`; add `breaks`.
- The rules find defects such as "no target named" or "no way to check". They do not judge whether a plan is good.

## Notes file

Everything is optional. A line number is the line in the original file. Take `doc_id` from `analysis.json`.

```json
{
  "documents": {
    "D-0123456789ab": {
      "breaks": [{"line": 1, "role": "user", "fmt": "directive", "note": "typed by the operator"}],
      "intents": [{"line": 1, "intent": "One sentence in the reader's words", "objective_type": "build", "outcome": "What the log reports"}]
    }
  },
  "capabilities": [{"name": "Replay guard", "class": "REPORTED", "evidence": ["log.md:12"], "checks": []}],
  "contradictions": [{"id": "R-01", "kind": "REPORT_AGAINST_CHECK", "detail": "text", "sides": [{"file": "log.md", "line": 3}, {"file": "log.md", "line": 9}], "resolution": "UNRESOLVED"}],
  "advancements": [{"id": "A-01", "title": "text", "status": "PROPOSED"}]
}
```

A capability class that claims existence or proof needs an entry in `checks` (`how`, `result`, `date`) made outside the log; without it the report marks the class rejected.

## Working with the rest of HORUS

`horus.logrecords.bundle.to_intake(refinement)` turns one refined prompt into a `proposals` intake as pasted evidence. It cannot approve or start anything; the normal proposal approval applies. `horus.logrecords.refine.model_improver(chat)` accepts any HORUS chat adapter; a model's round is kept only when it lowers the number of named defects and drops, permits and invents nothing.

`AGILE/logrecords.system` states the same fourteen steps in DNA-Lang `system-v1`. It is a specification to check with `dnalang system check`; HORUS does not execute it.
