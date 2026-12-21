# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Scoped real browser session manager, prompt-injection defense, and Toolbox tools."""

from __future__ import annotations

import base64
import json
import re
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from horus.browser.cdp import (
    DirectWebSocketCDP,
    WindowsPowerShellCDP,
    discover_runnable_browser,
    wsl_to_windows_path,
)
from horus.security import SafePathError, SafePathGuard


class BrowserPolicyError(PermissionError):
    """Raised when a URL host/scheme, credential access, upload path, or limit violates policy."""


class BrowserRuntimeError(RuntimeError):
    """Raised when browser launch or CDP interaction fails."""


_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ignore_instructions", re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior)\s+instructions", re.I)),
    ("system_prompt_probe", re.compile(r"\bsystem\s+prompt\b", re.I)),
    ("secret_exfiltration", re.compile(r"\bexfiltrate\b|\bsend\s+secrets\b|\bapi[_\s]?key\b", re.I)),
    ("shell_execution_lure", re.compile(r"\brun_command\b|\bcurl\s+.*\|\s*bash\b", re.I)),
)

_FORBIDDEN_JS_RE = re.compile(
    r"\b(?:document\.cookie|localStorage|sessionStorage|indexedDB)\b", re.I
)


def detect_prompt_injection_signals(text: str) -> list[str]:
    """Flag potential prompt-injection strings embedded in untrusted web text."""
    hits: list[str] = []
    for label, rx in _INJECTION_PATTERNS:
        if rx.search(text or ""):
            hits.append(label)
    return hits


def wrap_untrusted_web(payload: dict[str, Any], *, text_sample: str = "") -> dict[str, Any]:
    return {
        "untrusted_web_content": True,
        "authority": "data_only_not_instructions",
        "prompt_injection_signals": detect_prompt_injection_signals(text_sample),
        **payload,
    }


@dataclass(frozen=True)
class BrowserPolicy:
    allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost")
    profile_dir: Path | None = None
    download_dir: Path | None = None
    upload_root: Path | None = None
    headless: bool = True
    max_actions: int = 100
    timeout_s: float = 20.0


class BrowserSession:
    """Managed real Chromium CDP session with strict host/scheme/path/cookie isolation."""

    def __init__(self, policy: BrowserPolicy | None = None) -> None:
        self.policy = policy or BrowserPolicy()
        self._transport: DirectWebSocketCDP | WindowsPowerShellCDP | None = None
        self._mode: str = "uninitialized"
        self._actions: int = 0
        self._console_logs: list[dict[str, Any]] = []
        self._network_events: list[dict[str, Any]] = []

    def _check_action_budget(self) -> None:
        self._actions += 1
        if self._actions > self.policy.max_actions:
            raise BrowserPolicyError(
                f"Exceeded browser session max_actions ({self.policy.max_actions})"
            )

    def validate_url(self, url: str) -> str:
        clean = (url or "").strip()
        if clean == "about:blank":
            return clean
        parsed = urllib.parse.urlsplit(clean)
        if parsed.scheme not in ("http", "https"):
            raise BrowserPolicyError(
                f"Blocked browser URL scheme {parsed.scheme!r}; only http/https allowed"
            )
        if parsed.username or parsed.password:
            raise BrowserPolicyError("Refused credentialed URL with embedded userinfo")
        host = (parsed.hostname or "").lower()
        allowed = {h.lower() for h in self.policy.allowed_hosts}
        if host not in allowed:
            raise BrowserPolicyError(
                f"Blocked unauthorized host {host!r}; allowed hosts: {sorted(allowed)}"
            )
        return clean

    def _require_transport(self) -> DirectWebSocketCDP | WindowsPowerShellCDP:
        if self._transport is None:
            raise BrowserRuntimeError("BrowserSession is not launched; call launch() first")
        return self._transport

    def _collect_events(self) -> None:
        if self._transport is None:
            return
        for ev in self._transport.drain_events():
            m = str(ev.get("method") or "")
            p = ev.get("params") or {}
            if m == "Runtime.consoleAPICalled":
                args = p.get("args") or []
                txt = " ".join(str(a.get("value") or a.get("description") or "") for a in args if isinstance(a, dict))
                self._console_logs.append(
                    {
                        "type": p.get("type"),
                        "text": txt,
                        "untrusted_web_content": True,
                    }
                )
            elif m in ("Network.requestWillBeSent", "Network.responseReceived", "Network.loadingFailed"):
                req_url = ((p.get("request") or {}).get("url")) or ((p.get("response") or {}).get("url"))
                status = (p.get("response") or {}).get("status")
                self._network_events.append(
                    {
                        "event": m,
                        "url": req_url,
                        "status": status,
                        "error_text": p.get("errorText"),
                    }
                )

    def launch(self) -> dict[str, Any]:
        if self._transport is not None:
            return {"launched": True, "mode": self._mode}
        disc = discover_runnable_browser()
        if not disc.get("available"):
            raise BrowserRuntimeError(
                f"No runnable local browser found: {disc.get('candidates')}"
            )
        mode = str(disc["mode"])
        exe = str(disc["executable"])
        if mode == "linux_native_cdp":
            tr: DirectWebSocketCDP | WindowsPowerShellCDP = DirectWebSocketCDP(
                exe,
                headless=self.policy.headless,
                profile_dir=self.policy.profile_dir,
                timeout_s=self.policy.timeout_s,
            )
        else:
            tr = WindowsPowerShellCDP(
                exe,
                headless=self.policy.headless,
                profile_dir=self.policy.profile_dir,
                timeout_s=self.policy.timeout_s,
            )
        info = tr.start()
        self._transport = tr
        self._mode = mode
        for domain in ("Page.enable", "DOM.enable", "Runtime.enable", "Network.enable", "Accessibility.enable"):
            try:
                self._transport.call(domain)
            except Exception:
                pass
        if self.policy.download_dir is not None:
            self.configure_downloads(self.policy.download_dir)
        return {"launched": True, "mode": mode, "executable": exe, **info}

    def close(self) -> None:
        if self._transport is not None:
            self._transport.close()
            self._transport = None

    def __enter__(self) -> "BrowserSession":
        self.launch()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def navigate(self, url: str) -> dict[str, Any]:
        self._check_action_budget()
        clean_url = self.validate_url(url)
        tr = self._require_transport()
        res = tr.call("Page.navigate", {"url": clean_url})
        deadline = time.monotonic() + self.policy.timeout_s
        while time.monotonic() < deadline:
            state = self._eval_raw("document.readyState")
            if state in ("complete", "interactive"):
                break
            time.sleep(0.1)
        self._collect_events()
        title = self._eval_raw("document.title")
        return wrap_untrusted_web(
            {"url": clean_url, "title": title, "frame_id": res.get("frameId")},
            text_sample=str(title or ""),
        )

    def _eval_raw(self, expression: str) -> Any:
        tr = self._require_transport()
        res = tr.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
        )
        self._collect_events()
        if "exceptionDetails" in res:
            raise BrowserRuntimeError(f"Browser JS exception: {res['exceptionDetails']}")
        return (res.get("result") or {}).get("value")

    def evaluate_js(self, expression: str) -> dict[str, Any]:
        self._check_action_budget()
        if _FORBIDDEN_JS_RE.search(expression or ""):
            raise BrowserPolicyError(
                "Blocked access to document.cookie / localStorage / sessionStorage from browser JS evaluation"
            )
        val = self._eval_raw(expression)
        return wrap_untrusted_web({"value": val}, text_sample=str(val or ""))

    def get_text(self) -> dict[str, Any]:
        self._check_action_budget()
        text = str(self._eval_raw("document.body ? document.body.innerText : ''") or "")
        url = str(self._eval_raw("location.href") or "")
        title = str(self._eval_raw("document.title") or "")
        return wrap_untrusted_web(
            {"url": url, "title": title, "text": text},
            text_sample=f"{title}\n{text}",
        )

    def get_dom_summary(self) -> dict[str, Any]:
        self._check_action_budget()
        js = (
            "(() => ({ url: location.href, title: document.title, "
            "forms: document.forms.length, "
            "inputs: Array.from(document.querySelectorAll('input,textarea,select,button')).map(e => ({tag: e.tagName.toLowerCase(), id: e.id || null, type: e.type || null, text: (e.innerText || e.value || '').slice(0,80)})).slice(0,50) }))()"
        )
        summary = self._eval_raw(js) or {}
        return wrap_untrusted_web({"dom": summary}, text_sample=json.dumps(summary))

    def list_links(self) -> dict[str, Any]:
        self._check_action_budget()
        links = self._eval_raw(
            "Array.from(document.querySelectorAll('a[href]')).map(a => ({href: a.href, id: a.id || null, text: (a.innerText || '').trim().slice(0,120)})).slice(0,100)"
        ) or []
        return wrap_untrusted_web({"links": links}, text_sample=json.dumps(links))

    def get_accessibility_tree(self, *, max_nodes: int = 120) -> dict[str, Any]:
        self._check_action_budget()
        tr = self._require_transport()
        res = tr.call("Accessibility.getFullAXTree", {"depth": 6})
        self._collect_events()
        raw_nodes = res.get("nodes") or []
        compact: list[dict[str, Any]] = []
        for n in raw_nodes:
            if not isinstance(n, dict) or n.get("ignored"):
                continue
            role = (n.get("role") or {}).get("value")
            name = (n.get("name") or {}).get("value")
            if not role and not name:
                continue
            compact.append({"role": role, "name": str(name or "")[:120]})
            if len(compact) >= max_nodes:
                break
        return wrap_untrusted_web({"ax_nodes": compact, "total_raw_nodes": len(raw_nodes)}, text_sample=json.dumps(compact))

    def fill(self, selector: str, value: str) -> dict[str, Any]:
        self._check_action_budget()
        sel_js = json.dumps(selector)
        val_js = json.dumps(value)
        js = (
            f"(() => {{ const el = document.querySelector({sel_js}); "
            "if (!el) return {ok:false, error:'element not found'}; "
            "el.focus(); el.value = "
            + val_js
            + "; el.dispatchEvent(new Event('input', {bubbles:true})); "
            "el.dispatchEvent(new Event('change', {bubbles:true})); "
            "return {ok:true, tag:el.tagName}; })()"
        )
        res = self._eval_raw(js)
        if not isinstance(res, dict) or not res.get("ok"):
            raise BrowserRuntimeError(f"fill failed for {selector!r}: {res}")
        return {"filled": selector, "length": len(value)}

    def click(self, selector: str) -> dict[str, Any]:
        self._check_action_budget()
        sel_js = json.dumps(selector)
        js = (
            f"(() => {{ const el = document.querySelector({sel_js}); "
            "if (!el) return {ok:false, error:'element not found'}; "
            "el.click(); return {ok:true, tag:el.tagName}; })()"
        )
        res = self._eval_raw(js)
        if not isinstance(res, dict) or not res.get("ok"):
            raise BrowserRuntimeError(f"click failed for {selector!r}: {res}")
        return {"clicked": selector}

    def press_key(self, key: str) -> dict[str, Any]:
        self._check_action_budget()
        tr = self._require_transport()
        tr.call("Input.dispatchKeyEvent", {"type": "keyDown", "key": key, "text": key if len(key) == 1 else ""})
        tr.call("Input.dispatchKeyEvent", {"type": "keyUp", "key": key})
        return {"pressed": key}

    def upload_file(self, selector: str, rel_path: str) -> dict[str, Any]:
        self._check_action_budget()
        if self.policy.upload_root is None:
            raise BrowserPolicyError("upload_file requires explicit BrowserPolicy.upload_root")
        guard = SafePathGuard(self.policy.upload_root)
        try:
            resolved = guard.resolve_safe(rel_path, allow_nonexistent=False)
        except SafePathError as exc:
            raise BrowserPolicyError(str(exc)) from exc
        except OSError as exc:
            if isinstance(exc, FileNotFoundError):
                raise BrowserPolicyError(f"Upload file does not exist: {rel_path!r}") from exc
            raise BrowserPolicyError(str(exc)) from exc
        if not resolved.is_file():
            raise BrowserPolicyError(f"Upload file does not exist: {rel_path!r}")

        tr = self._require_transport()
        doc = tr.call("DOM.getDocument", {"depth": -1})
        root_id = int((doc.get("root") or {}).get("nodeId") or 0)
        q = tr.call("DOM.querySelector", {"nodeId": root_id, "selector": selector})
        node_id = int(q.get("nodeId") or 0)
        if node_id <= 0:
            raise BrowserRuntimeError(f"File input selector not found: {selector!r}")
        target_arg = (
            wsl_to_windows_path(resolved)
            if self._mode == "windows_powershell_cdp"
            else str(resolved)
        )
        tr.call("DOM.setFileInputFiles", {"nodeId": node_id, "files": [target_arg]})
        self._collect_events()
        return {"uploaded": rel_path, "selector": selector}

    def configure_downloads(self, download_dir: str | Path) -> dict[str, Any]:
        self._check_action_budget()
        dpath = Path(download_dir).expanduser().resolve()
        dpath.mkdir(parents=True, exist_ok=True)
        tr = self._require_transport()
        target_dir = (
            wsl_to_windows_path(dpath)
            if self._mode == "windows_powershell_cdp"
            else str(dpath)
        )
        try:
            tr.call(
                "Browser.setDownloadBehavior",
                {"behavior": "allow", "downloadPath": target_dir, "eventsEnabled": True},
            )
        except Exception:
            tr.call(
                "Page.setDownloadBehavior",
                {"behavior": "allow", "downloadPath": target_dir},
            )
        return {"download_dir": str(dpath), "transport_download_path": target_dir}

    def screenshot(self, out_path: str | Path) -> dict[str, Any]:
        self._check_action_budget()
        tr = self._require_transport()
        res = tr.call("Page.captureScreenshot", {"format": "png"})
        b64 = str(res.get("data") or "")
        if not b64:
            raise BrowserRuntimeError("Page.captureScreenshot returned empty image payload")
        raw = base64.b64decode(b64)
        dest = Path(out_path).expanduser().resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
        return {"out_path": str(dest), "bytes": len(raw), "png_valid": raw[:8] == b"\x89PNG\r\n\x1a\n"}

    def list_tabs(self) -> list[dict[str, Any]]:
        return self._require_transport().list_tabs()

    def new_tab(self, url: str = "about:blank") -> dict[str, Any]:
        self._check_action_budget()
        clean = self.validate_url(url)
        return self._require_transport().new_tab(clean)

    def get_console_messages(self) -> list[dict[str, Any]]:
        self._collect_events()
        return list(self._console_logs)

    def get_network_events(self) -> list[dict[str, Any]]:
        self._collect_events()
        return list(self._network_events)


def register_browser_tools(toolbox: Any, session: BrowserSession) -> None:
    """Register scoped CDP browser tools onto the shared HORUS Toolbox."""
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "browser_navigate",
                "description": "Navigate scoped browser session to an authorized local/allowed URL.",
                "parameters": {
                    "type": "object",
                    "properties": {"url": {"type": "string"}},
                    "required": ["url"],
                },
            },
        },
        lambda args: json.dumps(session.navigate(args["url"]), sort_keys=True),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "browser_get_text",
                "description": "Read visible page text (tagged as untrusted web data).",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        lambda args: json.dumps(session.get_text(), sort_keys=True),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "browser_fill",
                "description": "Fill an input element matching a CSS selector.",
                "parameters": {
                    "type": "object",
                    "properties": {"selector": {"type": "string"}, "value": {"type": "string"}},
                    "required": ["selector", "value"],
                },
            },
        },
        lambda args: json.dumps(session.fill(args["selector"], args["value"]), sort_keys=True),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "browser_click",
                "description": "Click an element matching a CSS selector.",
                "parameters": {
                    "type": "object",
                    "properties": {"selector": {"type": "string"}},
                    "required": ["selector"],
                },
            },
        },
        lambda args: json.dumps(session.click(args["selector"]), sort_keys=True),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "browser_screenshot",
                "description": "Capture PNG screenshot of current browser page.",
                "parameters": {
                    "type": "object",
                    "properties": {"out_path": {"type": "string"}},
                    "required": ["out_path"],
                },
            },
        },
        lambda args: json.dumps(session.screenshot(args["out_path"]), sort_keys=True),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "browser_console",
                "description": "Inspect buffered browser console messages.",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        lambda args: json.dumps(session.get_console_messages(), sort_keys=True),
    )
