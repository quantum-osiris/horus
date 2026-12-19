# HORUS task list (one line each: owner · files · status · next step)

- DONE · claude · desktop/bridge.py, tests/test_s3_browser_desktop.py · Notepad cleanup closes only the test-owned tab; verified success + forced failure, user tabs unchanged.
- DONE · claude · quality/orchestrator.py · restored `cancel_event`/`on_event` dropped by merge 995733a (plain `horus run` crashed).
- DONE · claude · cli.py, tui/runtime.py, tui/state/store.py, tui/commands/registry.py · `/checkpoint` works headless and persists; objective recorded at submission; bare `/resume` re-runs it.
- OPEN · unassigned · native engine on qwen25c-7b · does not add requested regression tests/README lines (fixes code only). Next: compare same task on aider/opencode via `horus run --engine`, adopt the stronger edit-verification step.
- OPEN · unassigned · repo root · untracked spec drafts, Zone.Identifier files, `upstream/*.pdf`, `.env.local` (secrets: keep ignored). Next: move docs into `docs/`, add ignores.
- OPEN · unassigned · branch feat/s11-missions-hardening · local-only commits; operator decides push/PR.
