# HORUS intelligence engine — local-first agent engine.
# SPDX-License-Identifier: Apache-2.0
"""HORUS engine: agent loop, Ollama chat provider, tools, editing, repo map, sessions.

Incorporates mechanisms from Apache-2.0 upstream sources (see edits.py header) and is
architecturally informed by pi (MIT) and mistral-vibe v2.25.5 (Apache-2.0).
"""

__all__ = ["loop", "tools", "edits", "repomap", "ollama_chat", "session", "cli", "experience"]
