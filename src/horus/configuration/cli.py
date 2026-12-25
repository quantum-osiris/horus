# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""`horus config`: see, change, reset, save and import HORUS settings.

Short names work wherever they are unambiguous (`horus config set theme gruvbox`).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from horus.configuration.settings import (
    CATEGORIES,
    SettingError,
    Settings,
    apply_profile,
    export_settings,
    import_settings_file,
    is_user_file,
    list_profiles,
    load_settings,
    parse_value,
    project_config_path,
    registry,
    reset_settings,
    resolve_key,
    restore_previous,
    save_profile,
    settings_from_vibe,
    update_settings,
    user_config_path,
)


def installed_ollama_models(settings: Settings) -> list[str] | None:
    """Model tags Ollama reports, or None when it cannot be reached (never pulls)."""
    from horus.inference.ollama import OllamaInferenceProvider

    try:
        return OllamaInferenceProvider(base_url=settings.get("models.ollama_url"), timeout_s=2.0).probe_tags()
    except Exception:  # noqa: BLE001 - unreachable Ollama is a normal state here
        return None


def _short_source(source: str) -> str:
    return source.split(" (", 1)[0]


def _repo(args: argparse.Namespace) -> Path | None:
    raw = getattr(args, "repo", None)
    return Path(raw).expanduser().resolve() if raw else None


def _print_table(settings: Settings, rows: list[dict[str, Any]]) -> None:
    width = max([len(r["key"].split(".", 1)[1]) for r in rows] + [8])
    current = None
    for row in rows:
        if row["category"] != current:
            current = row["category"]
            print(("" if current == rows[0]["category"] else "\n") + current)
        name = row["key"].split(".", 1)[1]
        value = row["display"]
        if len(value) > 46:
            value = value[:43] + "..."
        print(f"  {name:<{width}}  {value:<46}  {_short_source(row['source'])}")
    if settings.problems:
        print("\nProblems (these values were ignored):")
        for problem in settings.problems:
            print(f"  - {problem}")
    print("\nChange: horus config set <name> <value>   Reset: horus config reset <name>   Details: horus config get <name>")


def _cmd_list(args: argparse.Namespace) -> int:
    settings = load_settings(_repo(args))
    category = getattr(args, "category", None)
    if category and category.lower() not in {c.lower() for c in CATEGORIES}:
        print(f"Unknown category `{category}`; categories: {', '.join(CATEGORIES)}.", file=sys.stderr)
        return 2
    rows = settings.rows(category=category, search=getattr(args, "search", None))
    if getattr(args, "json", False):
        print(json.dumps({"settings": rows, "problems": settings.problems, "digest": settings.digest()}, indent=2))
        return 0
    if not rows:
        print("No settings match.")
        return 0
    _print_table(settings, rows)
    return 0


def _cmd_get(args: argparse.Namespace) -> int:
    settings = load_settings(_repo(args))
    try:
        setting = resolve_key(args.name)
    except SettingError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    row = next(r for r in settings.rows() if r["key"] == setting.key)
    if getattr(args, "json", False):
        print(json.dumps(row, indent=2))
        return 0
    print(row["display"])
    print(f"  {setting.description}", file=sys.stderr)
    extra = f"; choices: {', '.join(setting.choices)}" if setting.choices else ""
    print(f"  from {row['source']}; default {row['default']!r}; applies {setting.applies}{extra}", file=sys.stderr)
    return 0


def _cmd_set(args: argparse.Namespace) -> int:
    scope = "project" if getattr(args, "project", False) else "user"
    repo = _repo(args) or (Path.cwd() if scope == "project" else None)
    try:
        setting = resolve_key(args.name)
        value = parse_value(setting, " ".join(args.value))
        path = update_settings({setting.key: value}, scope=scope, repo=repo)
    except SettingError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    shown = load_settings(repo)
    print(f"{setting.key} = {shown.rows(search=setting.key)[0]['display']}  ({scope} settings: {path}; applies {setting.applies})")
    if setting.key == "models.default":
        installed = installed_ollama_models(shown)
        if installed is not None and value not in installed:
            print(f"warning: {value} is not installed in Ollama. Install it yourself with `ollama pull {value}`; HORUS never downloads models.", file=sys.stderr)
    effective_source = shown.sources[setting.key]
    if not effective_source.startswith(scope):
        print(f"note: {effective_source} still decides this value on this machine.", file=sys.stderr)
    return 0


def _cmd_reset(args: argparse.Namespace) -> int:
    scope = "project" if getattr(args, "project", False) else "user"
    repo = _repo(args) or (Path.cwd() if scope == "project" else None)
    if not (args.names or args.category or args.all):
        print("Name settings to reset, or use --category <name> or --all.", file=sys.stderr)
        return 2
    try:
        done = reset_settings(args.names, category=args.category, everything=args.all, scope=scope, repo=repo)
    except SettingError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"Reset {len(done)} setting(s) in your {scope} settings: {', '.join(done) or 'none'}. `horus config undo` brings them back.")
    return 0


def _model_problem(settings: Settings, installed: list[str] | None) -> str | None:
    """Check only metadata on the same endpoint and with the same guard as the console."""
    from horus.engine.ollama_chat import OllamaChat, OllamaChatError
    from horus.engine.profiles import get_profile
    from horus.inference.ollama import resolve_model_tag

    if installed is None:
        return "Cannot verify the local Ollama inventory. Check the configured endpoint."
    tags = {name: {} for name in installed}
    model = resolve_model_tag(settings.get("models.default"), tags)
    if model not in tags:
        return f"models.default {model} is not installed in Ollama (HORUS never downloads models)."
    context = settings.get("models.context_tokens") or (get_profile(model).get("context") or {}).get("num_ctx")
    try:
        client = OllamaChat(base_url=settings.get("models.ollama_url"), timeout_s=2, guard_dispatch=True)
        client.check_dispatch(model, tags, int(context or 16384))
    except OllamaChatError as exc:
        return f"Ollama model check failed: {exc}"
    return None


def _cmd_validate(args: argparse.Namespace) -> int:
    settings = load_settings(_repo(args))
    installed = installed_ollama_models(settings)
    problems = list(settings.problems)
    if problem := _model_problem(settings, installed):
        problems.append(problem)
    from horus.configuration.enforcement import current_restrictions, describe

    restrictions = current_restrictions(settings)
    if restrictions.error:
        problems.append(restrictions.error)
    report = describe(restrictions)
    if getattr(args, "json", False):
        print(json.dumps({
            "ok": not problems, "problems": problems, "ollama_reachable": installed is not None,
            "digest": settings.digest(),
            "restrictions": {"profile": restrictions.profile, "profile_sha256": restrictions.digest,
                             "usable": restrictions.error is None, "report": report},
        }, indent=2))
        return 1 if problems else 0
    if problems:
        print("Settings have problems:")
        for problem in problems:
            print(f"  - {problem}")
    else:
        print(f"Settings are valid. Ollama is reachable. Digest {settings.digest()[:16]}.")
    if restrictions.active and not restrictions.error:
        print("\n".join(report))
    return 1 if problems else 0


def _cmd_path(args: argparse.Namespace) -> int:
    print(f"user:    {user_config_path()}")
    repo = _repo(args) or Path.cwd()
    project = project_config_path(repo)
    same = " (this is your user file, so this folder has no separate project settings)" if is_user_file(project) else ""
    print(f"project: {project}{same}")
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    sys.stdout.write(export_settings(load_settings(_repo(args)), effective=bool(getattr(args, "effective", False))))
    return 0


def _cmd_import(args: argparse.Namespace) -> int:
    try:
        path = import_settings_file(args.file)
    except SettingError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"Imported into {path}. `horus config undo` restores the previous settings.")
    return 0


def _cmd_import_vibe(args: argparse.Namespace) -> int:
    try:
        result = settings_from_vibe(args.file)
    except (SettingError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"From {args.file}:")
    for key, value in result.changes.items():
        print(f"  {key} = {value}")
    for note in result.notes:
        print(f"  note: {note}")
    if result.unsupported:
        print("Not applied (no HORUS setting does this):")
        for item in result.unsupported:
            print(f"  - {item}")
    if not getattr(args, "apply", False):
        print("\nNothing changed. Add --apply to store these settings.")
        return 0
    try:
        # Validate the exact candidate before touching either config.toml or its rollback copy.
        settings = load_settings()
        candidate = load_settings(flags=result.changes)
        if (settings.source("models.ollama_url").startswith("environment")
                and settings.get("models.ollama_url") != candidate.get("models.ollama_url")):
            raise SettingError("HORUS_OLLAMA_HOST overrides the profile endpoint. Align it before applying.")
        if problem := _model_problem(candidate, installed_ollama_models(candidate)):
            raise SettingError(problem)
        path = update_settings(result.changes)
    except (SettingError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"\nStored in {path}. `horus config undo` restores the previous settings.")
    return 0


def _cmd_undo(_args: argparse.Namespace) -> int:
    try:
        path = restore_previous()
    except SettingError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"Restored the previous version of {path}.")
    return 0


def _cmd_profile(args: argparse.Namespace) -> int:
    try:
        if args.action == "list":
            names = list_profiles()
            print("\n".join(names) if names else "No saved profiles. Save one with: horus config profile save <name>")
            return 0
        if not args.profile_name:
            print("Name the profile.", file=sys.stderr)
            return 2
        if args.action == "save":
            print(f"Saved {save_profile(args.profile_name)}")
            return 0
        print(f"Applied profile {args.profile_name} to {apply_profile(args.profile_name)}. `horus config undo` reverts it.")
        return 0
    except SettingError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


def register_cli(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = subparsers.add_parser("config", help="See and change HORUS settings (one file, with provenance)")
    p.add_argument("--repo", default=None, help="Repository whose project settings to include (default: none)")
    p.add_argument("--json", action="store_true", help="JSON output (list, get, validate)")
    p.set_defaults(func=_cmd_list, category=None, search=None)
    sub = p.add_subparsers(dest="config_cmd")

    s = sub.add_parser("list", help="All settings with their values and sources")
    s.add_argument("--category", default=None, help=f"One of: {', '.join(CATEGORIES)}")
    s.add_argument("--search", default=None, help="Only settings whose name or description contains this")
    s.add_argument("--json", action="store_true")
    s.add_argument("--repo", default=None)
    s.set_defaults(func=_cmd_list)

    s = sub.add_parser("get", help="One setting's value (details on stderr)")
    s.add_argument("name")
    s.add_argument("--json", action="store_true")
    s.add_argument("--repo", default=None)
    s.set_defaults(func=_cmd_get)

    s = sub.add_parser("set", help="Change a setting (validated before it is stored)")
    s.add_argument("name")
    s.add_argument("value", nargs="+")
    s.add_argument("--project", action="store_true", help="Store in <repo>/.horus/config.toml (project-safe settings only)")
    s.add_argument("--repo", default=None)
    s.set_defaults(func=_cmd_set)

    s = sub.add_parser("reset", help="Return settings to their defaults")
    s.add_argument("names", nargs="*")
    s.add_argument("--category", default=None)
    s.add_argument("--all", action="store_true")
    s.add_argument("--project", action="store_true")
    s.add_argument("--repo", default=None)
    s.set_defaults(func=_cmd_reset)

    s = sub.add_parser("validate", help="Check the settings files and the selected model")
    s.add_argument("--json", action="store_true")
    s.add_argument("--repo", default=None)
    s.set_defaults(func=_cmd_validate)

    s = sub.add_parser("path", help="Where the settings files are")
    s.add_argument("--repo", default=None)
    s.set_defaults(func=_cmd_path)

    s = sub.add_parser("export", help="Print settings as TOML")
    s.add_argument("--effective", action="store_true", help="Every effective value, not just your changes")
    s.add_argument("--repo", default=None)
    s.set_defaults(func=_cmd_export)

    s = sub.add_parser("import", help="Replace your settings with a HORUS settings file")
    s.add_argument("file")
    s.set_defaults(func=_cmd_import)

    s = sub.add_parser("import-vibe", help="Map a Mistral Vibe profile onto HORUS settings (dry run unless --apply)")
    s.add_argument("file")
    s.add_argument("--apply", action="store_true")
    s.set_defaults(func=_cmd_import_vibe)

    s = sub.add_parser("undo", help="Restore the settings as they were before the last change")
    s.set_defaults(func=_cmd_undo)

    s = sub.add_parser("profile", help="Named settings profiles: list, save <name>, apply <name>")
    s.add_argument("action", choices=("list", "save", "apply"))
    s.add_argument("profile_name", nargs="?")
    s.set_defaults(func=_cmd_profile)

    assert all(st.consumer for st in registry())
