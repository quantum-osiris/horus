#!/usr/bin/env python3
"""Try HORUS home chat with a temporary Python source copy and a temporary session.
From the HORUS repo use .venv/bin/python -I -B /path/to/horus-chat-preview.py.
Use --check for a local scripted test with no inference server.
"""
import argparse
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

def preview():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--model", default="qwen25c-7b-16k:latest")
    args = parser.parse_args()
    source = Path.cwd() / "src" / "horus"
    if sys.version_info < (3, 12) or not (source / "tui" / "runtime.py").is_file():
        sys.exit("Start in the HORUS checkout using Python 3.12 or newer.")
    if os.geteuid() == 0:
        sys.exit("Run this as the normal WSL user without sudo.")
    if any(k == "horus" or k.startswith("horus.") for k in sys.modules):
        sys.exit("HORUS was imported before the preview. Use the -I option.")
    sys.dont_write_bytecode = True
    with tempfile.TemporaryDirectory(prefix="horus-chat-", dir="/tmp") as d:
        tmp = Path(d)
        mirror = tmp / "src" / "horus"
        for folder, dirs, files in os.walk(source, followlinks=False):
            dirs[:] = [n for n in dirs if not n.startswith((".", "__pycache__"))]
            for name in files:
                if not name.endswith(".py"):
                    continue
                p = Path(folder) / name
                if not stat.S_ISREG(p.lstat().st_mode):
                    continue
                q = mirror / p.relative_to(source)
                q.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p, q)
        # No .git, repo data, tests or non-Python resources copied. Refuse context mismatches.
        for flags in (["--check"], []):
            proc = subprocess.run(["git", "apply", "--no-index", "--include=src/horus/*", *flags, "-"],
                                  input=PATCH.encode(), cwd=tmp,
                                  env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")})
            if proc.returncode:
                sys.exit("The local source differs. Preview aborted. Original checkout left alone.")
        os.environ["HORUS_HOME"] = str(tmp / "state")
        sys.path.insert(0, str(tmp / "src"))
        from horus.tui import launch_horus_tui, runtime
        from horus.engine import loop
        from horus.tui.views import inline
        from horus.tui.commands import registry
        for module in (runtime, loop, inline, registry):
            if not Path(module.__file__).resolve().is_relative_to(mirror):
                sys.exit("Import outside preview. Aborting.")
        if not hasattr(runtime, "PROJECT_REQUIRED"):
            sys.exit("Patch was not applied. Aborting.")
        opts = dict(mode="inline", repo=Path.home(), model=args.model, host="http://127.0.0.1:11434")
        if args.check:
            calls, output = [], []
            def simulated(**kw):
                calls.append(kw.get("tools"))
                return {"content": "PREVIEW_OK"}
            launch_horus_tui(**opts, chat_fn=simulated, output_fn=output.append,
                             scripted_inputs=["Give me a prompt to set up Docker.", "/exit"])
            if calls != [[]] or "PREVIEW_OK" not in output:
                sys.exit("Preview smoke test failed.")
            print("Preview verified with a simulated reply. No Ollama call.")
            return
        print("Temporary HORUS preview. Use /exit to end and discard this session.")
        launch_horus_tui(**opts)

PATCH = r'''diff --git a/src/horus/tui/runtime.py b/src/horus/tui/runtime.py
--- a/src/horus/tui/runtime.py
+++ b/src/horus/tui/runtime.py
@@ -55,6 +55,8 @@
 from horus.tui.rendering.ansi import sanitize_terminal_output
 from horus.tui.state.store import TuiState, reduce_event
 
+PROJECT_REQUIRED = "For project work, exit with /exit and run horus --repo /path/to/project."
+
 TUI_SESSIONS_SQL = """
 CREATE TABLE IF NOT EXISTS tui_engineering_sessions (
     session_id TEXT PRIMARY KEY,
@@ -85,6 +87,10 @@
     """Bind session continuity to bounded project contents, including already-dirty files."""
     import hashlib
 
+    # A non-project can never provide a valid edit baseline. Avoid a home-directory walk
+    # on startup and every time the session row is saved, including shutdown.
+    if not_a_project(repo):
+        return INCOMPLETE_TREE
     scan = WorkspaceScan(repo)
     h = hashlib.sha256()
     try:
@@ -196,6 +202,7 @@
     ) -> None:
         ensure_horus_home()
         self.repo = Path(repo).expanduser().resolve()
+        self.chat_only = bool(not_a_project(self.repo))
         self.db_target = init_db(db_path or default_db_path())
         self.conn = connect(self.db_target)
         self.conn.executescript(TUI_SESSIONS_SQL)
@@ -264,7 +271,7 @@
             raise ValueError("session belongs to a different workspace")
         recovery_incomplete = False
         with repo_work_lock(self.repo) as free:
-            if free:  # otherwise the unfinished edits belong to a job that is still running
+            if free and not self.chat_only:  # never restore transactions from a non-project
                 try:
                     recover_incomplete_transactions(self.repo)
                 except ScanError:
@@ -985,6 +992,9 @@
         self, text: str, kind: str, request_id: str, resumes: str | None, accept_current_files: bool,
         tests: Sequence[str] = (),
     ) -> Assignment | dict[str, Any]:
+        if self.chat_only and (kind != "chat" or resumes or accept_current_files):
+            return {"ok": False, "accepted": False, "code": "PROJECT_REQUIRED",
+                    "outcome": "PROJECT_REQUIRED", "error": PROJECT_REQUIRED}
         try:
             binding, duplicate = start_request(
                 self.conn, sid=self.state.session_id, rid=request_id,
@@ -1102,9 +1112,19 @@
             raw_objective.lstrip().startswith("?")
             or forbids_changes(raw_objective)
             or only_asks(raw_objective)
+            # Drafting a prompt is a request for text, even if the prompt describes changes.
+            or bool(re.match(r"(?i)^\s*(?:please\s+)?(?:give me|draft|write|generate)\s+"
+                             r"(?:(?:the|an?|exact|one|single|claude|code|codex)\s+)*prompt\b",
+                             raw_objective))
             or is_planning_request(raw_objective)
         )
-        broad_workspace = bool(not_a_project(self.repo))
+        broad_workspace = self.chat_only
+        if broad_workspace and not read_only_request:
+            if is_coding_request(raw_objective):
+                return {"ok": False, "code": "PROJECT_REQUIRED", "error": PROJECT_REQUIRED}
+            # Ordinary conversation at home is text only. No tool access, even for
+            # ambiguous input. Keep the incomplete baseline and every project gate.
+            read_only_request = True
         asked_before = read_only_request and self._asked_before(raw_objective)  # before it is recorded
         # A question changes nothing, so it need not wait for `/checkpoint`: it reads the files as they
         # are now. Anything that may write still waits, because the change may be the operator's own edit.
@@ -1158,7 +1178,10 @@
                 execution_node=self.node_id,
             )
 
-        expanded_obj, attached, blocked = expand_safe_file_references(raw_objective, self.repo)
+        if broad_workspace:
+            expanded_obj, attached, blocked = raw_objective, [], []
+        else:
+            expanded_obj, attached, blocked = expand_safe_file_references(raw_objective, self.repo)
         if raw_objective.lstrip().startswith("?"):
             expanded_obj = expanded_obj.lstrip().removeprefix("?").lstrip()
         corr_id = f"turn_{uuid.uuid4().hex[:10]}"
@@ -1212,14 +1235,21 @@
         if self._task_note:  # what the procedure did, so a follow-up question has the facts
             expanded_obj = f"{self._task_note}\n\n{expanded_obj}"
             self._task_note = ""
-        facts = prompt_block(self)  # empty when the session already has these facts
+        if not broad_workspace and re.fullmatch(
+            r"(?i)(?:develop|gain|get|build)\s+(?:a\s+)?deep understanding[.!]?", expanded_obj.strip()
+        ):
+            expanded_obj += (
+                "\nInspect this workspace now. Report its purpose, entry points, data flow and tests. "
+                "Cite actual files for each finding. If it is empty or lacks evidence, say exactly what is missing."
+            )
+        facts = "" if broad_workspace else prompt_block(self)
         if facts:
             expanded_obj = f"{facts}\n\n{expanded_obj}"
-        if self.state.reconcile_required:  # only a read-only request gets here (see above)
+        if self.state.reconcile_required and not broad_workspace:  # only a read-only request gets here
             expanded_obj = ("Files in this repository changed since this session last saw them. Read them again; "
                             "do not rely on earlier messages for their contents.\n\n" + expanded_obj)
 
-        exp_hits = retrieve_verified_experience(self.conn, raw_objective, limit=3)
+        exp_hits = [] if broad_workspace else retrieve_verified_experience(self.conn, raw_objective, limit=3)
         mem_ctx = "\n".join(
             f"- {h.get('title') or h.get('task_class')}: {h.get('content') or h.get('repair_strategy')}"
             for h in exp_hits
@@ -1252,7 +1282,8 @@
                 append_user_turn=True,
                 compact_max_chars=self.compact_max_chars,
                 chat_fn=self.chat_fn,
-                on_token=_handle_token if on_delta is not None else None,
+                # A read-only answer may need retries. Only its final text should reach the user.
+                on_token=_handle_token if on_delta is not None and not read_only else None,
                 on_event=_handle_loop_event,
                 read_only=read_only,
                 question_runs_tests=not read_only or asks_about_tests(raw_objective),
@@ -1268,6 +1299,10 @@
             if fresh is not None:
                 fresh.path.unlink(missing_ok=True)
             err_s = sanitize_terminal_output(str(exc))
+            if "Ollama HTTP 404 on /api/chat" in err_s:
+                err_s += (f" Selected model: {sanitize_terminal_output(self.model)}. "
+                          "Use /model to list installed tags, then /model <tag>. "
+                          "If the tag exists, check the configured Ollama host.")
             self.journal.emit(
                 "error.structured",
                 producer="horus.inference",
@@ -1281,11 +1316,21 @@
             answer = str(msgs[-1].get("content") or "")
         else:  # the last message is a tool result or an instruction, not something the model said
             answer = f"[Stopped without a final answer: {stats.failure_class or 'turn limit reached'}]"
+        final_txt = sanitize_terminal_output(answer, allow_sgr=False, redact=True)
+        if read_only and (not msgs or msgs[-1].get("role") != "assistant" or msgs[-1].get("tool_calls")
+                          or not final_txt.strip() or stats.failure_class == "no_answer"):
+            if fresh is not None:
+                fresh.path.unlink(missing_ok=True)
+            why = "Stopped without a final answer. The model returned no usable response. Try a specific file or /model."
+            self.journal.emit("error.structured", producer="horus.inference", correlation_id=corr_id,
+                              payload={"code": "NO_ANSWER", "message": why})
+            return {"ok": False, "code": "NO_ANSWER", "error": why, "content": "", "stats": stats.__dict__}
         if fresh is not None:  # the fresh run's question and answer, so a follow-up question has them
             self.loop_session.event("user_message", content=expanded_obj)
             self.loop_session.event("llm_turn", content=answer, tool_calls=[])
             fresh.path.unlink(missing_ok=True)
-        final_txt = sanitize_terminal_output(answer, allow_sgr=False, redact=True)
+        if read_only and on_delta is not None:
+            _handle_token(final_txt)
         # Note: stream.completed marks acceptance_state = PROPOSED (never VERIFIED_SUCCESS!)
         self.journal.emit(
             "stream.completed",
@@ -1312,6 +1357,7 @@
         return {
             "ok": True,
             "content": final_txt,
+            "read_only": read_only,
             "stats": stats.__dict__,
             "acceptance_state": self.state.acceptance_state.value,
             "attached_files": attached,
diff --git a/src/horus/tui/views/inline.py b/src/horus/tui/views/inline.py
--- a/src/horus/tui/views/inline.py
+++ b/src/horus/tui/views/inline.py
@@ -30,7 +30,7 @@
 from horus.tui.rendering.ansi import TerminalStateGuard, clip_to_width, sanitize_terminal_output
 from horus.tui.rendering.prompt import LiveActivity, PromptPainter
 from horus.tui.rendering.theme import RenderProfile, detect_render_profile, render_startup_banner
-from horus.tui.runtime import HorusRuntimeController
+from horus.tui.runtime import PROJECT_REQUIRED, HorusRuntimeController
 
 try:
     import termios
@@ -44,6 +44,8 @@
     cols = profile.columns
     st = controller.state
     badge = profile.state_badge(st.acceptance_state.value)
+    if controller.chat_only and st.acceptance_state.value in {"BLOCKED", "PROPOSED"}:
+        badge = profile.style("slate_blue", "CHAT · no project")
     pol_tag = f"/{st.policy}" if st.policy != "single" else ""
     running_part = next(
         (f" [{pid}:{info.get('engine')}]" for pid, info in st.team_parts.items() if info.get("status") == "RUNNING"),
@@ -98,7 +100,7 @@
         elif item["role"] == "error":
             text = profile.style("state_red", text)
         lines.append(text)
-    if controller.state.reconcile_required:
+    if controller.state.reconcile_required and not controller.chat_only:
         lines.append(
             profile.style("state_amber", "[Files changed since this session stopped. Run `/checkpoint` to accept them as they are.]")
         )
@@ -269,6 +271,8 @@
                         mode=mode,
                     )
                 )
+                if controller.chat_only:
+                    emit(profile.style("slate_blue", f"[Text chat. No project tools or @files. {PROJECT_REQUIRED}]"))
                 recap = render_session_recap(controller, profile)
                 if recap:
                     emit(recap)
@@ -468,6 +472,8 @@
                         if not turn_res.get("ok"):
                             emit(profile.style("state_red", f"[{turn_res.get('code', 'ERROR')}] {turn_res.get('error', '')}"))
                             continue
+                        if turn_res.get("read_only"):
+                            continue
                         edits = int((turn_res.get("stats") or {}).get("edits_applied") or 0)
                         if edits:
                             emit(profile.style("slate_blue", f"[{edits} edit(s) applied · `/diff` shows them · `/undo` takes them back]"))
diff --git a/src/horus/tui/commands/registry.py b/src/horus/tui/commands/registry.py
--- a/src/horus/tui/commands/registry.py
+++ b/src/horus/tui/commands/registry.py
@@ -24,7 +24,7 @@
 from horus.tui.components.approval import AuthorizationError, render_approval_dialog
 from horus.tui.rendering.diff_view import render_diff_lines
 from horus.tui.rendering.theme import RenderProfile, render_theme_preview
-from horus.tui.runtime import HorusRuntimeController
+from horus.tui.runtime import PROJECT_REQUIRED, HorusRuntimeController
 
 
 @dataclass(frozen=True)
@@ -533,6 +533,8 @@
         return CommandResult(command=cmd, ok=bool(vrep["accepted"]), text=txt, data=vrep)
 
     if cmd == "/checkpoint":
+        if controller.chat_only:
+            return CommandResult(command=cmd, ok=False, code="PROJECT_REQUIRED", text=PROJECT_REQUIRED)
         import sqlite3
         from horus.assimilated.vibe_checkpoints import FileStateError
         from horus.workspace_scan import ScanError
diff --git a/src/horus/engine/loop.py b/src/horus/engine/loop.py
--- a/src/horus/engine/loop.py
+++ b/src/horus/engine/loop.py
@@ -128,6 +128,22 @@
 3. Answer clearly and concisely once you have enough evidence. Do not propose or apply file edits."""
 
 
+_TEXT_CHAT = ("You are HORUS in text chat. Answer directly from this conversation. "
+              "No project, files or tools are attached. Never claim to have inspected or executed anything.")
+
+
+def _defers_inspection(text: str) -> bool:
+    """Catch short inspection promises and hand-backs, without rejecting substantive analysis."""
+    return bool(re.fullmatch(
+        r"(?is)\s*(?:understood[.!]\s*)?(?:i(?:['’]ll| will| can)|let me)\s+"
+        r"(?:inspect|review|examine|analy[sz]e|explore|check)\b[^.!?\n]{0,240}[.!]?"
+        r"(?:\s+please let me know (?:what|if) [^.!?\n]{1,160}[.!?]?)?\s*", text
+    ) or re.fullmatch(
+        r"(?is)\s*(?:sure[,!] )?(?:i can (?:answer|help) [^.!?\n]{1,180}\.\s*)?"
+        r"please let me know what (?:specific )?(?:information|analysis|details) [^.!?\n]{1,130}[.!?]?\s*", text
+    ))
+
+
 def build_system_prompt(plan: VerificationPlan, *, read_only: bool = False) -> str:
     """System prompt whose verification step matches what the repository can actually run."""
     if read_only:
@@ -425,12 +441,16 @@
     `completion_gate` sends an unfinished or unchecked final answer back to the model (at most
     three times). Leave it off when the caller verifies independently and redispatches itself.
     """
+    from horus.quality.procedures import not_a_project
+
     repo = Path(repo).resolve()
+    text_only = read_only and bool(not_a_project(repo))
     try:
         from .structured_tools import recover_incomplete_transactions
 
         with task_fence.guard() if task_fence else nullcontext():
-            recover_incomplete_transactions(repo)
+            if not text_only:
+                recover_incomplete_transactions(repo)
     except OSError:
         pass
     repository_scan = scan_repo_files(repo, limits=repository_limits)
@@ -535,7 +555,7 @@
             return text
 
         box.register_tool(CHECK_TOOL_SCHEMA, _check_behavior)
-    tools = box.schemas()
+    tools = [] if text_only else box.schemas()
     req_test_targets: list[str] = [str(p).strip() for p in (required_new_tests or ()) if str(p).strip()]
     if not req_test_targets and isinstance(allow_new_tests, (list, tuple, set, frozenset)):
         req_test_targets = [str(p).strip() for p in allow_new_tests if str(p).strip()]
@@ -596,12 +616,16 @@
         )
 
     messages: list[dict[str, Any]] = session.messages()
-    if not any(m.get("role") == "system" for m in messages):
+    if text_only:
+        # A resumed session can have an old system prompt asking for repository tools.
+        messages = [m for m in messages if m.get("role") != "system"]
+        messages.insert(0, {"role": "system", "content": _TEXT_CHAT})
+    elif not any(m.get("role") == "system" for m in messages):
         system_prompt = build_system_prompt(plan, read_only=read_only)
         messages.insert(0, {"role": "system", "content": system_prompt})
         session.event("system_message", content=system_prompt)
     if not any(m.get("role") == "user" for m in messages):
-        um = _user_message(
+        um = objective if text_only else _user_message(
             objective, repo, with_files, memory_context=memory_context, plan=plan,
             read_only=read_only, limits=repository_limits, scan=repository_scan,
         )
@@ -998,6 +1022,20 @@
 
         assistant: dict[str, Any] = {"role": "assistant", "content": resp.get("content", "")}
         tool_calls = resp.get("tool_calls") or []
+        if read_only and ((text_only and tool_calls) or
+                          (not tool_calls and _defers_inspection(resp.get("content") or ""))):
+            # A provider may still return a call even when it was offered zero tools.
+            # Never dispatch it or record intermediate filler as an operator-visible answer.
+            if stall_nudges >= 1 or stats.turns >= max_turns:
+                stats.failure_class = "no_answer"
+                break
+            stall_nudges += 1
+            nudge = ("Answer the original question now in text. Do not call tools." if text_only else
+                     "Inspect the relevant files now or give concrete findings from the provided evidence. "
+                     "Do not promise future work. State any specific missing evidence.")
+            session.event("user_message", content=nudge)
+            messages.append({"role": "user", "content": nudge})
+            continue
         if not tool_calls and active_tools:
             allowed_source = active_tools if dynamic_tool_exposure else tools
             allowed_names = {
@@ -1069,12 +1107,14 @@
                     break  # verified and complete
                 if edited_files and content.strip():
                     break  # gate budget spent; verification_state records that it is unverified
-            stalled = not content.strip() or (not proposed and (PROMISSORY_RE.search(content) or refused))
+            stalled = not content.strip() or (not read_only and not proposed and (PROMISSORY_RE.search(content) or refused))
             if stalled and stall_nudges < 3:
                 # reasoning models can burn the budget thinking and emit nothing; models also
                 # stop on promissory text ("I'll now ...") or spurious refusals without acting — nudge, don't accept
                 stall_nudges += 1
-                if read_only:
+                if text_only:
+                    nudge = "Answer the question directly in plain text."
+                elif read_only:
                     nudge = ("Inspect the relevant repository files with read_file / grep / list_files "
                              "if needed, or answer the objective directly now without describing future steps.")
                 elif refused:
@@ -1496,7 +1536,7 @@
     last = messages[-1] if messages else {}
     answered = last.get("role") == "assistant" and not last.get("tool_calls") and str(last.get("content") or "").strip()
     if read_only and not answered and stats.llm_errors < 3 and stats.failure_class not in (
-        "timeout", "inference_error", "recovery_exhausted", "context_exhausted",
+        "timeout", "inference_error", "recovery_exhausted", "context_exhausted", "no_answer",
     ):
         # A question that ran out of useful tool calls still gets an answer from what was read,
         # instead of nothing (a repeated read or a turn limit is not a reason to stay silent).
@@ -1514,7 +1554,8 @@
             else:
                 text = str(resp.get("content") or "").strip()
                 names = {str(((t.get("function") or {}).get("name")) or "") for t in box.schemas()}
-                if text and not resp.get("tool_calls") and not parse_text_tool_calls(text, names):
+                if (text and not _defers_inspection(text) and not resp.get("tool_calls")
+                        and not parse_text_tool_calls(text, names)):
                     session.event("llm_turn", content=text, tool_calls=[], final_without_tools=True)
                     messages.append({"role": "assistant", "content": text})
                     stats.errors.append(f"answered without tools after the loop stopped ({stats.failure_class})")
'''

if __name__ == "__main__":
    preview()
