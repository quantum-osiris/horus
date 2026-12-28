# SPDX-License-Identifier: Apache-2.0
"""Standalone operator chat and the bounded Termux stdin protocol for the Android app."""
from __future__ import annotations

import argparse
import getpass
import json
import sqlite3
import sys
import warnings

from horus.inference import neon, terminal
from horus.inference.base import InferenceRequest, ProviderUnavailableError
from horus.inference.ollama import OllamaInferenceProvider

NOTICE = "Neon development · only this message goes to the cloud. No files, tools or history."
ERROR = "Gateway unavailable. Check your Termux installation and private storage."


def register(subparsers):
    parser = subparsers.add_parser("gateway", help="Choose local Ollama or opt into Neon development chat")
    parser.set_defaults(func=run)
    actions = parser.add_subparsers(dest="action")
    actions.add_parser("login", help="Validate and store an existing development token using a hidden prompt")
    actions.add_parser("logout", help="Forget the token on this device and disable paid chat")
    actions.add_parser("budget", help="Set a daily device limit interactively, in USD (default zero)")
    actions.add_parser("models", help="Discover enabled text models and verify current prices")
    actions.add_parser("status", help="Show device usage and the UTC daily limit without networking")
    actions.add_parser("bridge", help="Read one Android chat request on stdin")
    ask = actions.add_parser("ask", help="Send one message to Neon, free models only by default")
    ask.add_argument("--model", default="free", help="Exact ID from gateway models or 'free'")
    ask.add_argument("--max-tokens", type=int, default=1200)
    ask.add_argument("--json", action="store_true", help="Return a structured answer")
    ask.add_argument("message", nargs="?", help="Omit to read from stdin")


def summary(result):
    return (f"UTC {result['day']} · {result['calls']} calls · "
            f"{result['inputTokens']} in / {result['outputTokens']} out · "
            f"est. ${result['used']/neon.MILLION:.6f} of ${result['cap']/neon.MILLION:.2f} "
            f"({result['pending']} pending)")


def label(m):
    return m["name"] + (" · free" if m["free"] else f" · ${m['input']} in / ${m['output']} out per 1M")


def describe(result):
    lines = [summary(result)]
    if not result["connected"]:
        lines.append(neon.LOGIN)
    if "models" in result:
        lines.append(NOTICE)
        lines.extend(f"{m['id']}  {label(m)}" for m in result["models"])
        if not result["models"]:
            lines.append("No enabled text models with verified pricing.")
        elif result["cap"] == 0:
            lines.append("Paid models locked. Run horus gateway budget to set a limit.")
    return "\n".join(lines)


def _tty():
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise neon.GatewayError("Use an interactive Termux terminal for this action.")


def _login():
    _tty()
    print("Use only an existing ai_gateway:invoke credential for quantum-agent-lab-dev / development.")
    print(neon.ORIGIN)
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)  # never fall back to echo
        credential = getpass.getpass("Development token (hidden): ").strip()
    neon.login(credential)
    print("Development access verified. Free-only mode is active. Reopen the Chat model picker.")


def _budget():
    _tty()
    print(summary(neon.status()))
    print("Shared by HORUS on this device. Positive limits allow explicitly selected paid chats.")
    limit = input("Daily USD limit, 0 for free only: ").strip()
    if input(f"Apply {limit} USD per UTC day? [y/N] ").lower() != "y":
        return
    neon.set_budget(limit)
    print(summary(neon.status()))


def _pick():
    from horus.configuration.settings import load_settings
    from horus.tui.rendering.ansi import sanitize_terminal_output

    _tty()
    host = load_settings().get("models.ollama_url")
    local = OllamaInferenceProvider(base_url=host, timeout_s=2).health().models
    entries = [(tag, None) for tag in local]
    try:
        result = neon.status(models=neon.status()["connected"])
        print(summary(result))
        if not result["connected"]:
            print(neon.LOGIN)
        entries.extend((m["id"], m) for m in result.get("models", []) if m["free"] or result["cap"])
    except neon.GatewayError as exc:
        print(exc, file=sys.stderr)
    if not entries:
        raise neon.GatewayError("No eligible models. Check Ollama or run horus gateway models.")
    for i, (tag, model) in enumerate(entries, 1):
        print(f"{i:2}. " + ("Neon · " + label(model) if model else "Local · " + sanitize_terminal_output(tag)))
    raw = input("Choose a model by number, Enter to cancel: ").strip()
    if not raw:
        return
    if not raw.isdigit() or not 1 <= int(raw) <= len(entries):
        raise neon.GatewayError("Invalid selection.")
    tag, model = entries[int(raw) - 1]
    print(NOTICE if model else "Local Ollama")
    print("One message per turn. Enter an empty line to leave.")
    while text := input("> ").strip():
        if model:
            reply = neon.ask(text, tag, quote=model["quote"])
            print(reply["text"], summary(reply), sep="\n")
        else:
            answer = OllamaInferenceProvider(base_url=host).infer(InferenceRequest(prompt=text, model=tag))
            print(sanitize_terminal_output(answer.text))


def bridge(request):
    """No login, arbitrary origin, file paths or budget mutation through this channel."""
    if request == {"op": "status"}:
        return neon.status()
    if request == {"op": "models"}:
        return neon.status(models=True)
    if isinstance(request, dict) and set(request) == {"op", "model", "quote", "message"} and request["op"] == "ask":
        if all(isinstance(v, str) for v in request.values()):
            return neon.ask(request["message"], request["model"], quote=request["quote"])
    raise neon.GatewayError("Invalid gateway request.")


def slash(arg):
    """A single explicit free-only request. No changes to the engineering controller."""
    if not arg or arg == "models":
        return describe(neon.status(models=True))
    if arg == "status":
        return describe(neon.status())
    parts = arg.split(None, 1)
    if len(parts) != 2:
        raise neon.GatewayError("Use /gateway free <message> or /gateway <free-model-id> <message>.")
    result = neon.ask(parts[1], parts[0])
    return f"[ASSERTED · Neon · {result['model']}]\n{result['text']}\n{summary(result)}"


def run(args: argparse.Namespace) -> int:
    machine = args.action == "bridge" or getattr(args, "json", False)
    try:
        if terminal.enabled():
            raise neon.GatewayError("Neon is disabled in the hosted terminal.")
        if args.action == "login":
            _login()
        elif args.action == "budget":
            _budget()
        elif args.action == "logout":
            neon.logout()
            print("Device login removed. Paid chat disabled.")
        elif args.action == "bridge":
            raw = sys.stdin.readline(100_001)
            if len(raw) > 100_000:
                raise neon.GatewayError("Request too large.")
            print(json.dumps(bridge(json.loads(raw)), ensure_ascii=False))
        elif args.action in ("models", "status"):
            print(describe(neon.status(models=args.action == "models")))
        elif args.action == "ask":
            message = args.message if args.message is not None else sys.stdin.read(24_001)
            result = neon.ask(message, args.model, limit=args.max_tokens)
            if machine:
                print(json.dumps(result, ensure_ascii=False))
            else:
                print(f"Neon · {result['model']} · unverified\n{result['text']}\n{summary(result)}")
        else:
            _pick()
        return 0
    except (ProviderUnavailableError, sqlite3.Error, ValueError, OSError, EOFError, getpass.GetPassWarning,
            RecursionError, KeyboardInterrupt) as exc:
        error = str(exc) if isinstance(exc, neon.GatewayError) else ERROR
        if machine:
            print(json.dumps({"error": error}))
        else:
            print(error, file=sys.stderr)
        return 2
