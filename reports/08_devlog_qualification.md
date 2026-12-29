# Sprint 08 · Saved-log intent reconstruction

**Status — scoped regression checks passed. HORUS-BIRE-001 v1.1.0 conformance remains unverified.**

The Cloud workspace and connected Drive filename search produced no copy of `HORUS-BIRE-001-v1.1.0.md`, `integration-spec.md` or `horus-devlog.txt`. The tracked tree did not identify acceptance criteria for DL-03, DL-04 or DL-06. The implementation follows the reported incident. Reconcile the missing originals and their follow-up tests before claiming version compatibility or closing those items.

## Review a log

```sh
horus devlog "AGILE/Backlog/Mistral Vibe v3.2.6 coding session.txt"
horus devlog - --json < saved-conversation.txt
```

The offline command reads one UTF-8 file or stdin. The `horus.devlog/1` report includes the SHA-256 of the exact original bytes, line count, redaction count, inert command lines, and up to twelve recent candidate operator excerpts with 1-based source lines. A role label cannot authenticate a speaker. A missing operator turn leaves intent unresolved. The report grants no actions, selects no edit targets and writes no source or output files. It uses the existing proposal intake limits of 2,000,000 bytes and 50,000 lines.

Recognized transcripts go to evidence review before inline or workspace command dispatch. A separately typed explicit planning request in the inline console retains the existing proposal route and approval checks. The runtime keeps the original request digest, labels the submitted message as saved evidence, and refuses procedural work sourced from a transcript. Native file tools and transaction commits protect the archive and recognized text captures, even with test-file protection disabled. Ordinary reads remain available under existing permissions.

## Evidence

The tracked Mistral incident file has 69,169 bytes, 766 lines and SHA-256 `3ec26658e1814d3a4c5317159f6553cdfecaf8d4af6ae355d6fd7f526eb05a6f`. The command reported no candidate operator excerpts, no actions and no edit targets. A separate read-only check recognized and protected the incident file and all eleven local files in the ignored developer-log directory. No local transcripts are included here.

Four original negative cases reproduced unauthorized mutation in temporary fixture files before the guard. An extra mocked shell test exposed a quoted redirect without intervening whitespace. The follow-up tests cover the fixed redirect and literal directory changes, transaction rollback before writes, duplicate request identity, ordinary edits, redaction, terminal controls, input ceilings and no inference on recognized conversations.

The following commands ran from the HORUS root on the Sprint 08 checkout based on `dbf2b9d`.

```sh
PYTHONPATH=$PWD/src /tmp/horus-tests/bin/python -m pytest -p no:cacheprovider --tb=short tests/test_devlog.py tests/test_engine.py tests/test_proposals.py tests/test_config_security.py tests/test_config_integration.py tests/test_mission_enforcement_transaction.py tests/test_cfg_mission_regression.py tests/test_session_assignments.py
PYTHONPATH=$PWD/src /tmp/horus-tests/bin/python -m pytest -p no:cacheprovider tests/test_devlog.py
PYTHONPATH=$PWD/src /tmp/horus-tests/bin/python -m horus devlog "AGILE/Backlog/Mistral Vibe v3.2.6 coding session.txt" --json
git diff --check -- src/horus
```

The combined run passed 132 tests. After narrowing ambiguous provider headings, the focused rerun passed 15 tests and all twelve local captures still matched. The incident command and whitespace check passed.

## Independent checks

[HORUS 212a6d2](https://github.com/quantum-osiris/horus/commit/212a6d2e8ce0e5c3cd2bdae6c86e2f6f0dca92fb) adds a repeatable [local integration test](https://github.com/quantum-osiris/horus/blob/212a6d2e8ce0e5c3cd2bdae6c86e2f6f0dca92fb/scripts/check_qal_sessions.py). The built QAL proxy carried a synthetic conversation to the HORUS service. The service produced a built-in evidence review without modifying the sentinel file. The test also checked duplicate and conflicting requests, rejected an unrelated origin and verified that responses excluded the service token. The [verification report](08_cross_repo_verification.md) records commands and results.

## Limits

Role detection and credential masking use recognizable patterns. Unlabelled prose can be ambiguous. Use the explicit offline command when provenance is uncertain and keep raw logs private. Outside the known archive, mutation checks examine the first 2,000,000 bytes of existing `.txt`, `.md` and `.log` files. Checks on literal tool arguments do not isolate arbitrary subprocesses, dynamically constructed paths or external agents. The tests used fixtures and a scripted inline console. This workstream did not run a live LLM, a physical Termux session or an end-to-end Textual screen test.
