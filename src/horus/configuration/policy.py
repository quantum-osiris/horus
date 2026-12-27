# SPDX-License-Identifier: Apache-2.0
"""Configuration restrictions composed UNDER the mission boundary (HORUS-CFG-004).

The effective permission for any operation is the intersection of:

* HORUS security policy,
* the active mission authorization (``authorize_action`` — unchanged, the
  single enforcement boundary),
* tool capability,
* configuration restrictions (this module),
* execution-substrate restrictions (containment).

A permissive configuration value can never override a stricter restriction.
Concretely:

* Configuration ``permission = "allow"`` does **not** approve anything. It
  only means "no restriction contributed by configuration"; the mission
  boundary still decides.
* Configuration ``permission = "deny"`` always denies, whatever the mission
  says.
* An allowlist narrows the shell tool: a command outside it is restricted.
* Sensitive file patterns deny reads/writes regardless of mission scope.
* Mutating shell operations require an execution substrate (containment);
  when it is missing the result is BLOCKED, not a fallback to unrestricted
  execution.

This module adds no second authorization mechanism: the only path to ALLOW
runs through the existing ``horus.missions.capabilities.authorize_action``.
"""

from __future__ import annotations

import dataclasses
import fnmatch
import re
import shlex
from collections.abc import Iterator
from pathlib import PurePosixPath
from typing import Any

from horus.configuration.models import EffectiveConfiguration, ToolPermissionDef
from horus.missions.capabilities import ActionRequest, ActionResult, authorize_action

CONFIG_RESTRICTED = "CONFIG_RESTRICTED"
CONTAINMENT_REQUIRED = "CONTAINMENT_REQUIRED"
MUTATING_OPS = frozenset({"edit", "write_file", "bash", "commit", "push", "run", "build", "test"})

# ACT-07 enriched denials exist only in newer missions trees; older
# ActionResult shapes (e.g. the horus-editor deployment copy) lack them.
_RESULT_HAS_ACT07 = {"rule", "covered_by", "remediation"} <= {
    f.name for f in dataclasses.fields(ActionResult)
}

_BASH_SENSITIVE_RE = re.compile(r"[;&|`<>$\r\n]")

# Programs that start another program named in their own arguments. Their name says nothing about
# what runs, so every later word is judged as a program too.
_LAUNCHERS = frozenset({
    "env", "command", "exec", "nohup", "nice", "ionice", "chrt", "taskset", "timeout", "time",
    "stdbuf", "setsid", "xargs", "sudo", "doas", "su", "busybox", "toybox", "parallel", "watch",
    "strace", "unshare", "proot", "sh", "bash", "dash", "zsh", "ash", "ksh",
})
_FIND_EXEC = frozenset({"-exec", "-execdir", "-ok", "-okdir"})
_ASSIGNMENT_RE = re.compile(r"[A-Za-z_]\w*\+?=")


def _started_commands(argv: list[str], depth: int = 0) -> Iterator[list[str]]:
    """The command itself, then every command it may start through an assignment or a launcher.

    This errs toward refusing: ``timeout 5 grep sudo f`` is judged as if ``sudo`` could run. It is
    not a shell parser and not the containment; the OS sandbox is what limits a command that runs.
    """
    start = 0
    while start < len(argv) and _ASSIGNMENT_RE.match(argv[start]):
        start += 1
    argv = argv[start:]
    if not argv:
        return
    yield argv
    name = PurePosixPath(argv[0]).name
    if name == "find":
        later = [i + 1 for i, word in enumerate(argv) if word in _FIND_EXEC]
    elif name in _LAUNCHERS:
        later = list(range(1, len(argv)))
    else:
        return
    for i in later:
        rest = argv[i:]
        if not rest:
            continue
        if name == "find" and depth < 4:
            yield from _started_commands(rest, depth + 1)
            continue
        yield rest
        if depth < 4 and any(c.isspace() for c in rest[0]):  # sh -c "sudo ls", env -S "sudo ls"
            try:
                yield from _started_commands(shlex.split(rest[0]), depth + 1)
            except ValueError:
                pass


def _deny_config(reason: str, code: str, rule: str, remediation: str) -> ActionResult:
    if _RESULT_HAS_ACT07:
        return ActionResult(
            False,
            reason,
            code,
            rule=rule,
            covered_by="configuration restriction",
            remediation=remediation,
        )
    return ActionResult(False, reason, code)


def _command_in_allowlist(command: str, allowlist: tuple[str, ...]) -> bool:
    """Match a command against allowlist entries.

    An entry matches when it equals the command, or when it is a
    ``<program> <args...>`` prefix and the command starts with it followed by
    a boundary. ``vibe-path:exact:<path>`` entries are path grants and are
    ignored for command matching.
    """
    cmd = " ".join(command.strip().split())
    for entry in allowlist:
        if entry.startswith("vibe-path:"):
            continue
        e = " ".join(entry.strip().split())
        if not e:
            continue
        if cmd == e:
            return True
        if cmd.startswith(e + " ") or cmd.startswith(e + "\t"):
            return True
    return False


def _path_matches_pattern(path: str, pattern: str) -> bool:
    """fnmatch a path against a glob pattern from any reasonable base.

    ``**/.env`` must match ``.env`` at the root and ``a/b/.env`` alike, so
    the pattern is matched against the full path, the basename, and every
    trailing suffix of the path segments. Letter case is ignored: on a case-insensitive disk
    ``VAULT/key`` is the file that ``vault/**`` protects.
    """
    path, pattern = path.casefold(), pattern.casefold()
    p = PurePosixPath(path)
    candidates = {path, p.name}
    parts = p.parts
    for i in range(len(parts)):
        candidates.add("/".join(parts[i:]))
    # A leading "**/" means "in any folder, including the top one": fnmatch's "*" needs the "/".
    patterns = {pattern}
    bare = pattern
    while bare.startswith("**/"):
        bare = bare[3:]
        patterns.add(bare)
    return any(fnmatch.fnmatchcase(c, pat) for c in candidates for pat in patterns if pat)


class ConfigurationPolicy:
    """Restriction-only view of an ``EffectiveConfiguration``.

    The policy object holds no mission state and no authority: its
    ``authorize`` first applies configuration restrictions (deny-only), then
    delegates to the unchanged ``authorize_action`` boundary.
    """

    def __init__(self, config: EffectiveConfiguration, *,
                 containment_required_for: frozenset[str] = MUTATING_OPS) -> None:
        self._config = config
        self._tools = config.tool_permissions
        self._containment_ops = frozenset(containment_required_for)

    @classmethod
    def from_tool_permissions(cls, tools: dict[str, ToolPermissionDef]) -> "ConfigurationPolicy":
        """A policy from tool permissions alone (a session's recorded restrictions, CFG-006)."""
        policy = cls.__new__(cls)
        policy._config = None
        policy._tools = dict(tools)
        policy._containment_ops = MUTATING_OPS
        return policy

    def tool_permissions(self) -> dict[str, ToolPermissionDef]:
        return dict(self._tools)

    # -- pure restriction checks (never grant) ------------------------------
    def tool_restriction(self, tool: str) -> ActionResult | None:
        tdef = self._tools.get(tool)
        if tdef is not None and tdef.permission == "deny":
            return _deny_config(
                f"tool {tool!r} is denied by configuration",
                CONFIG_RESTRICTED,
                "tools.<tool>.permission = 'deny' always loses against every other source",
                "remove or change the deny in the profile, then re-validate",
            )
        return None

    def command_restriction(self, command: str) -> ActionResult | None:
        bash = self._tools.get("bash")
        if bash is not None and bash.permission == "deny":
            return self.tool_restriction("bash")
        if _BASH_SENSITIVE_RE.search(command):
            return _deny_config(
                f"command {command!r} contains shell metacharacters",
                CONFIG_RESTRICTED,
                "configuration forbids shell chaining/substitution",
                "run the command as a single simple command",
            )
        if bash is None:
            return None
        try:
            argv = shlex.split(command)
        except ValueError:
            argv = []
        if not argv:
            return _deny_config("invalid command", CONFIG_RESTRICTED,
                                "the command must parse", "supply one complete command")
        started = [argv, *_started_commands(argv)]
        for pat in bash.sensitive_patterns:
            if any(fnmatch.fnmatchcase(value, pat) for cmd in started
                   for value in (PurePosixPath(cmd[0]).name, cmd[0], " ".join(cmd))):
                return _deny_config(
                    f"command {command!r} matches configured sensitive pattern {pat!r}",
                    CONFIG_RESTRICTED,
                    "tools.bash.sensitive_patterns deny matching commands",
                    "request explicit operator escalation for this command",
                )
        allowlist = bash.allowlist + bash.allowlist_extra
        if allowlist and not _command_in_allowlist(command, allowlist):
            return _deny_config(
                f"command {command!r} is not in the configured bash allowlist",
                CONFIG_RESTRICTED,
                "tools.bash.allowlist is a restriction: commands outside it are denied",
                "add the command to the profile allowlist and re-validate, or escalate",
            )
        return None

    def path_restriction(self, path: str, *, tool: str | None = None) -> ActionResult | None:
        tdef: ToolPermissionDef | None = None
        if tool is not None:
            tdef = self._tools.get(tool)
        # A tool-specific list must never shadow another tool's protected files.
        patterns = [p for spec in self._tools.values() for p in spec.sensitive_file_patterns]
        if tdef is not None and tool != "bash":
            patterns.extend(tdef.sensitive_patterns)
        for pat in patterns:
            if _path_matches_pattern(path, pat):
                return _deny_config(
                    f"path {path!r} matches configured sensitive pattern {pat!r}",
                    CONFIG_RESTRICTED,
                    "sensitive file patterns deny access without explicit authority",
                    "request explicit operator authority for this path",
                )
        return None

    def containment_restriction(self, op: str, *, containment: Any) -> ActionResult | None:
        if op in self._containment_ops and not containment:
            return _deny_config(
                f"op {op!r} requires execution containment and none is available",
                CONTAINMENT_REQUIRED,
                "mutating operations execute only inside a verified substrate",
                "provide a sandbox (horus.sandbox_os) or restrict the op to non-mutating tools",
            )
        return None

    # -- the composed boundary ----------------------------------------------
    def authorize(
        self,
        store: Any,
        req: ActionRequest,
        *,
        tool: str | None = None,
        command: str | None = None,
        target_path: str | None = None,
        containment: Any = None,
    ) -> ActionResult:
        """Configuration restrictions AND the existing mission boundary.

        Order matters for honesty of the denial reason, not for security:
        every check is deny-only, so no ordering can produce an allow that
        either source would deny.
        """
        if tool is not None:
            r = self.tool_restriction(tool)
            if r is not None:
                return r
        if command is not None:
            r = self.command_restriction(command)
            if r is not None:
                return r
        if target_path is not None:
            r = self.path_restriction(target_path, tool=tool)
            if r is not None:
                return r
        r = self.containment_restriction(req.op, containment=containment)
        if r is not None:
            return r
        # The single, unchanged enforcement boundary decides allow/deny.
        # Configuration contributes nothing here except having failed to
        # restrict: 'allow' in the profile is not consulted.
        return authorize_action(store, req)


def permission_expands(old: str, new: str) -> bool:
    """True when a permission change would *widen* authority (deny < ask < allow)."""
    order = {"deny": 0, "ask": 1, "allow": 2}
    return order.get(new, 1) > order.get(old, 1)


def configuration_change_expands_permissions(
    old: EffectiveConfiguration, new: EffectiveConfiguration
) -> list[str]:
    """List every way ``new`` is more permissive than ``old`` (CFG-006 gate)."""
    expansions: list[str] = []
    for tool in set(old.tool_permissions) | set(new.tool_permissions):
        old_perm = old.tool_permissions.get(tool).permission if tool in old.tool_permissions else "ask"
        new_perm = new.tool_permissions.get(tool).permission if tool in new.tool_permissions else "ask"
        if permission_expands(old_perm, new_perm):
            expansions.append(f"tools.{tool}.permission: {old_perm} -> {new_perm}")
        old_al = set(old.tool_permissions.get(tool).allowlist if tool in old.tool_permissions else ())
        new_al = set(new.tool_permissions.get(tool).allowlist if tool in new.tool_permissions else ())
        added = new_al - old_al
        if added:
            expansions.append(f"tools.{tool}.allowlist: +{sorted(added)}")
        old_sp = set(old.tool_permissions.get(tool).sensitive_patterns if tool in old.tool_permissions else ())
        new_sp = set(new.tool_permissions.get(tool).sensitive_patterns if tool in new.tool_permissions else ())
        removed = old_sp - new_sp
        if removed:
            expansions.append(f"tools.{tool}.sensitive_patterns: -{sorted(removed)}")
    return expansions
