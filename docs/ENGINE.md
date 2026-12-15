# HORUS Intelligence Engine — architecture, contract, continuation

Baseline: `d33ff36c1e032882f31223d1fa121039d651d06b` (Antigravity main) + branch
`engine/ve3-intelligence-engine` in worktree `/home/osiris/src/quantum-osiris/horus-engine`.

## Layout

```
src/horus/engine/
├── loop.py         # single authoritative agent loop (max-turns, tool dispatch, failure classes)
├── ollama_chat.py  # stdlib /api/chat client: tools, num_ctx, token usage, loopback guard
├── tools.py        # list/read/grep/apply_edit/write_file/run_command; workspace confinement,
│                   # tests/ protection, command denylist, bounded timeouts
├── edits.py        # SEARCH/REPLACE parser + fuzzy applier (vendored from aider, Apache-2.0)
├── repomap.py      # stdlib repo map (ast for Python, regex else) ranked by objective relevance
├── session.py      # JSONL session: every turn/tool/error; resume rebuilds message list
├── experience.py   # experience-candidate publication (trusted=false until governed promotion)
└── cli.py          # headless contract: run / resume / models, JSON result
```

## Execution contract (THOTH/Workforce-facing)

Request: `--repo --task --model [--max-turns] [--num-ctx] [--temperature] [--session] [--with-files]`
Result JSON: `{agent, model, provider, repo, task, session, failure_class, stats{turns,
tool_calls, invalid_tool_calls, edits_applied, edits_failed, prompt_tokens,
completion_tokens, wall_s}, errors[]}`. Experience records land in `--experience-dir`.

## Security properties (actual, documented)

- Paths confined to workspace (resolve + prefix check); tests/ edits refused by the engine.
- Commands: denylist (rm -rf, git push/reset --hard, ollama pull, pipe-to-shell, ...), cwd=workspace, hard timeout.
- Inference: loopback-only Ollama URL validation, redirect refusal, no model pulls, no commercial providers.
- Qualification runs additionally use bwrap (ro root, hidden grader tmpfs-hidden) — see qualification/qualify2.py.
- NOT claimed: bwrap is not a complete isolation boundary (shared net namespace for loopback Ollama);
  prompts/denylists are not isolation.

## Minimum continuation procedure (after commercial access expires)

```bash
cd /home/osiris/src/quantum-osiris/horus-engine
PYTHONPATH=src /usr/bin/python3 -m horus.engine models        # list local models
PYTHONPATH=src /usr/bin/python3 -m horus.engine run \
  --repo /path/to/repo --task "objective" --model qwen3-8b-16k \
  --session /tmp/s.jsonl --json-out /tmp/r.json --with-files
PYTHONPATH=src /home/osiris/.venvs/osiris/bin/python -m pytest tests/test_engine.py -q  # engine self-tests
```

No commercial inference, no downloads, no network required beyond 127.0.0.1:11434.
