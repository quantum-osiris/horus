# SPDX-License-Identifier: Apache-2.0
"""An operator-activated restrictions profile, applied to HORUS's own tools (HORUS-CFG-004, #35).

Turning a profile on is one deliberate operator step::

    horus config set security.restrictions_profile ~/.horus/horus-vibe.toml

Nothing else activates one: an existing ``horus-vibe.toml`` stays inactive until the operator
does this. The setting is user-level only, so a repository's ``.horus/config.toml`` can neither
set nor clear it.

A profile only ever takes permissions away. Every check here is deny-only
(:class:`horus.configuration.policy.ConfigurationPolicy`): ``allow``, ``ask``,
``bypass_tool_permissions`` and model approval (``utility_models.smart_approve``) grant nothing.
When a mission is active, its boundary (``authorize_action``) still decides every mutating step
after these checks pass.

Fail closed: when the setting names a file that is missing or fails strict validation, every file
and command tool is refused with the reason, instead of running without the restrictions the
operator asked for.

A session keeps the restrictions it started with (HORUS-CFG-006, #37): :func:`set_session_floor`
makes them a floor that later settings can add to but not remove until a new session starts.
"""

from __future__ import annotations

import hashlib
import stat
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from horus.configuration.models import ToolPermissionDef
from horus.configuration.policy import ConfigurationPolicy

SETTING_KEY = "security.restrictions_profile"

# What a profile asks for that HORUS never does, whatever the value (shown with the restrictions).
NEVER_HONORED = (
    "'allow' and 'ask' add no restriction and grant nothing: the request you send (or an active "
    "mission) is the approval, and the mission checks still run",
    "bypass_tool_permissions = true is rejected when the profile is read",
    "outside_workdir: HORUS's tools never read or write outside the repository, whatever the value",
    "web_search / web_fetch: HORUS's tools have no network access and commands run with the network off",
    "utility_models.smart_approve: a model never approves an action",
)


@dataclass(frozen=True)
class Restrictions:
    """Deny-only checks from zero or more sources. ``Restrictions()`` restricts nothing."""

    sources: tuple[str, ...] = ()
    policies: tuple[ConfigurationPolicy, ...] = ()
    error: str | None = None  # a profile was named but cannot be used: refuse every tool
    snapshot: dict[str, Any] | None = None  # the newest source's tool permissions (no secrets)
    profile: str | None = None
    digest: str | None = None  # sha256 of the profile file's bytes

    @property
    def active(self) -> bool:
        return bool(self.policies) or self.error is not None

    def refusal(self, *, tool: str, path: str | None = None, command: str | None = None,
                containment: bool | None = None) -> str | None:
        """Why the profile forbids this, or None when it does not.

        ``tool`` is the profile's tool name: ``read_file``, ``write_file``, ``edit`` or ``bash``.
        ``containment`` (bash only) says whether an OS sandbox will contain the command.
        """
        if self.error is not None:
            return f"refused [CONFIG_RESTRICTED]: {self.error}"
        for source, policy in zip(self.sources, self.policies):
            denied = policy.tool_restriction(tool)
            if denied is None and command is not None:
                denied = policy.command_restriction(command)
            if denied is None and path is not None:
                denied = policy.path_restriction(path, tool=tool)
            if denied is None and containment is not None:
                denied = policy.containment_restriction(tool, containment=containment)
            if denied is not None:
                return f"refused by the restrictions profile ({source}) [{denied.code}]: {denied.reason}"
        return None


NO_RESTRICTIONS = Restrictions()


def snapshot_digest(snapshot: dict[str, Any] | None) -> str | None:
    if not snapshot:
        return None
    from horus.engine.bridge_receipts import jcs_dumps

    return hashlib.sha256(jcs_dumps(snapshot)).hexdigest()


def tool_permissions_snapshot(tools: dict[str, ToolPermissionDef]) -> dict[str, Any]:
    """The profile's tool permissions as plain data: names, permissions and patterns only."""
    return {
        name: {
            "permission": t.permission,
            "allowlist": list(t.allowlist),
            "allowlist_extra": list(t.allowlist_extra),
            "sensitive_patterns": list(t.sensitive_patterns),
            "sensitive_file_patterns": list(t.sensitive_file_patterns),
        }
        for name, t in sorted(tools.items())
    }


def restrictions_from_snapshot(snapshot: dict[str, Any], source: str) -> Restrictions:
    tools = {
        str(name): ToolPermissionDef(
            tool=str(name),
            permission=str(spec.get("permission") or "ask"),
            allowlist=tuple(str(x) for x in spec.get("allowlist") or ()),
            allowlist_extra=tuple(str(x) for x in spec.get("allowlist_extra") or ()),
            sensitive_patterns=tuple(str(x) for x in spec.get("sensitive_patterns") or ()),
            sensitive_file_patterns=tuple(str(x) for x in spec.get("sensitive_file_patterns") or ()),
        )
        for name, spec in snapshot.items()
        if isinstance(spec, dict)
    }
    return Restrictions(
        sources=(source,),
        policies=(ConfigurationPolicy.from_tool_permissions(tools),),
        snapshot=snapshot,
    )


def load_profile(path: str | Path) -> Restrictions:
    """Read and strictly validate a profile; a problem becomes a fail-closed ``error``."""
    from horus.configuration.loader import parse_toml_bytes
    from horus.configuration.schema import ConfigError
    from horus.configuration.validator import validate_semantics

    p = Path(path).expanduser()
    off = f"`horus config reset {SETTING_KEY}` turns the profile off"
    try:
        data = p.read_bytes()
    except OSError as exc:
        return Restrictions(sources=(str(p),), profile=str(p), error=(
            f"the restrictions profile {p} cannot be read ({exc.strerror or exc}), so HORUS refuses file "
            f"and command tools until it can; {off}"))
    digest = hashlib.sha256(data).hexdigest()
    try:
        config = validate_semantics(parse_toml_bytes(data, source=str(p)))
    except ConfigError as exc:
        return Restrictions(sources=(str(p),), profile=str(p), digest=digest, error=(
            f"the restrictions profile {p} is not valid ({exc}), so HORUS refuses file and command "
            f"tools until it is fixed; {off}"))
    snapshot = tool_permissions_snapshot(config.tool_permissions)
    return Restrictions(
        sources=(str(p),),
        policies=(ConfigurationPolicy(config),),
        snapshot=snapshot,
        profile=str(p),
        digest=digest,
    )


_CACHE: dict[str, tuple[tuple[int, ...] | None, Restrictions]] = {}
_FLOORS: dict[object | None, Restrictions] = {}
_LOCK = threading.Lock()


def _stat_key(path: Path) -> tuple[int, ...] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    # Atomic replacement may preserve mtime and length. Include file identity
    # and the metadata change time so a newly tightened profile takes effect.
    return (st.st_dev, st.st_ino, st.st_ctime_ns, st.st_mtime_ns, st.st_size)


def current_restrictions(settings: Any = None) -> Restrictions:
    """The restrictions the settings name right now (ignores the session floor)."""
    if settings is None:
        from horus.configuration.settings import load_settings

        settings = load_settings()
    if getattr(settings, "security_invalid", False):
        return Restrictions(error="User security settings cannot be validated. Run horus config validate.")
    raw = str(settings.values.get(SETTING_KEY) or "").strip()
    if not raw:
        return NO_RESTRICTIONS
    path = Path(raw).expanduser()
    key = _stat_key(path)
    with _LOCK:
        cached = _CACHE.get(str(path))
        if cached is not None and key is not None and cached[0] == key:
            return cached[1]
    loaded = load_profile(path)
    with _LOCK:
        _CACHE[str(path)] = (key, loaded)
    return loaded


def combine(*parts: Restrictions) -> Restrictions:
    """Every check of every part: the result denies whatever any part denies."""
    live = [p for p in parts if p.active]
    if not live:
        return NO_RESTRICTIONS
    first = live[0]
    return Restrictions(
        sources=tuple(s for p in live for s in p.sources[: len(p.policies)]),
        policies=tuple(pol for p in live for pol in p.policies),
        error=next((p.error for p in live if p.error), None),
        snapshot=first.snapshot,
        profile=first.profile,
        digest=first.digest,
    )


def set_session_floor(floor: Restrictions | None, *, owner: object | None = None) -> None:
    """Opening or closing a second controller cannot remove another live session's floor."""
    with _LOCK:
        if floor is not None and floor.active:
            _FLOORS[owner] = floor
        else:
            _FLOORS.pop(owner, None)


def session_floor() -> Restrictions | None:
    with _LOCK:
        return combine(*_FLOORS.values()) if _FLOORS else None


def active_restrictions(settings: Any = None) -> Restrictions:
    """Workers may cross threads. Enforce every live floor in this worker process."""
    current = current_restrictions(settings)
    with _LOCK:
        floors = tuple(f for f in _FLOORS.values()
                       if f.error or not current.active or f.snapshot != current.snapshot)
    return combine(current, *floors) if floors else current


# -- what the profile hides, beyond the tool that opens a file by its own name

WITHHELD = "[withheld: the restrictions profile protects this file]"


def _other_names_refusal(root: Path, info: Any, restrictions: Restrictions, tool: str) -> str | None:
    """Why a file is protected under another of its names (a hard link), or None."""
    from horus.workspace_scan import ScanError, WorkspaceScan

    scan = WorkspaceScan(root)
    try:
        for path in scan.files(skip_dirs={".git"}):
            other = scan.info[path]
            if (other.st_dev, other.st_ino) == (info.st_dev, info.st_ino):
                refusal = restrictions.refusal(tool=tool, path=path.relative_to(root).as_posix())
                if refusal:
                    return refusal
    except ScanError as exc:
        return f"refused [CONFIG_RESTRICTED]: the other names of this linked file cannot be checked ({exc})"
    return None


def linked_file_refusal(root: str | Path, path: Path, restrictions: Restrictions, *, tool: str) -> str | None:
    """A hard link is the same bytes under a second name: judge it by every name in the repository."""
    if not restrictions.active:
        return None
    try:
        info = path.stat()
    except OSError:
        return None  # nothing to read; the caller reports the missing file
    if info.st_nlink < 2 or not stat.S_ISREG(info.st_mode):
        return None
    return _other_names_refusal(Path(root).expanduser().resolve(), info, restrictions, tool)


def read_gate(root: str | Path, restrictions: Restrictions | None = None) -> Callable[[str | Path], str | None]:
    """A check for text HORUS itself puts in a model's prompt: why a file may not be read, or None.

    The settings are read once, so one gate serves a whole scan. Without a profile it allows all.
    """
    active = active_restrictions() if restrictions is None else restrictions
    if not active.active:
        return lambda rel: None
    base = Path(root).expanduser().resolve()
    known: dict[tuple[int, int], str | None] = {}

    def check(rel: str | Path) -> str | None:
        path = base / rel
        try:
            reached = path.resolve()
            names = {path.relative_to(base).as_posix(), reached.relative_to(base).as_posix()}
        except (OSError, RuntimeError, ValueError):
            return "refused [CONFIG_RESTRICTED]: the path leaves the repository"
        for name in sorted(names):
            refusal = active.refusal(tool="read_file", path=name)
            if refusal:
                return refusal
        try:
            info = reached.stat()
        except OSError:
            return None
        if info.st_nlink < 2 or not stat.S_ISREG(info.st_mode):
            return None
        key = (info.st_dev, info.st_ino)
        if key not in known:
            known[key] = _other_names_refusal(base, info, active, "read_file")
        return known[key]

    return check


def prompt_source(root: str | Path, rel: str | Path, limit: int | None = None,
                  *, gate: Callable[[str | Path], str | None] | None = None) -> str:
    """A repository file's text for a model prompt, or a plain note when the profile protects it."""
    from horus.assimilated.vibe_io import read_safe

    if (gate or read_gate(root))(rel):
        return WITHHELD
    return read_safe(Path(root) / rel).text[:limit]


def prompt_diff(root: str | Path, *, gate: Callable[[str | Path], str | None] | None = None) -> str:
    """``git diff HEAD`` for a model prompt, without the files the profile protects."""
    from horus.workspace_scan import git_read

    ws = Path(root)
    if gate is None:
        restrictions = active_restrictions()
        if not restrictions.active:
            return git_read(ws, "diff", "HEAD").stdout or ""
        gate = read_gate(ws, restrictions)
    names = (git_read(ws, "diff", "HEAD", "--name-only", "--no-renames", "--relative", "-z").stdout or "").split("\0")
    shown = [name for name in names if name and not gate(name)]
    if not shown:
        return ""
    return git_read(ws, "--literal-pathspecs", "diff", "HEAD", "--no-renames", "--relative", "--", *shown).stdout or ""


# -- HORUS's own files, and effects outside the Toolbox


def governed(restrictions: Restrictions | None = None) -> bool:
    """True while a restrictions profile is on or a mission is bound."""
    from horus.missions.enforcement import mission_binding

    return any(mission_binding()) or (restrictions or active_restrictions()).active


def control_file_refusal(root: str | Path, path: Path, restrictions: Restrictions | None = None) -> str | None:
    """Why a governed tool may not write ``path``: it is where the governing rules are kept.

    A repository can hold them (HORUS started in the home folder, or a profile kept in a project).
    Without this a model could edit the profile, the settings that name it or the mission record and
    remove its own restrictions. Changing them stays the operator's own step (``horus config``).
    """
    from horus.config import get_horus_home
    from horus.configuration.settings import profiles_dir, user_config_path
    from horus.missions.enforcement import mission_binding

    from horus.devlog import protected_log

    if protected_log(path.resolve()):
        return "saved conversation is read-only evidence"
    active = active_restrictions() if restrictions is None else restrictions
    _, mission_db = mission_binding()
    if not active.active and not any(mission_binding()):
        return None
    base, target, home = Path(root).expanduser().resolve(), path.resolve(), get_horus_home()
    settings_file = user_config_path()
    named = [settings_file, settings_file.with_name(settings_file.name + ".bak")]
    named += [Path(p).expanduser() for p in (*active.sources, active.profile) if p]
    if mission_db:
        db = Path(mission_db).expanduser()
        named += [db, *(db.with_name(db.name + end) for end in ("-wal", "-shm", "-journal"))]
    # HORUS keeps candidate copies of a repository under its home; those stay editable.
    private = target.is_relative_to(home) and home not in base.parents
    if not private and not target.is_relative_to(profiles_dir().resolve()):
        try:
            info = target.stat()
        except OSError:
            info = None
        for control in named:
            try:
                same = control.resolve() == target or (
                    info is not None and info.st_nlink > 1 and control.exists() and control.samefile(target))
            except (OSError, RuntimeError):
                same = False
            if same:
                break
        else:
            return None
    return ("refused [CONFIG_RESTRICTED]: this file holds HORUS's own settings, restrictions or mission "
            "record, and a tool cannot change the rules it runs under; the operator changes them with "
            "`horus config` or `horus mission`")


class EffectRefused(RuntimeError):
    """A restrictions profile or a mission does not allow this effect. Nothing was done."""


@contextmanager
def governed_effect(op: str, detail: dict[str, Any], *, tool: str | None = None, command: str | None = None,
                    paths: tuple[str, ...] = ()) -> Iterator[None]:
    """Gate one effect that does not go through the Toolbox (a push, a commit, an integration).

    The profile is asked first, then the mission boundary; the mission records the effect only when
    the body finishes. Without a profile and without a mission this does nothing.
    """
    from horus.missions.capabilities import ActionResult
    from horus.missions.enforcement import MissionBoundary, MissionDenied

    restrictions = active_restrictions()
    if restrictions.active and tool is not None:
        for path in paths or (None,):
            refusal = restrictions.refusal(tool=tool, path=path, command=command)
            if refusal:
                raise EffectRefused(f"{refusal}. Nothing was done.")
    try:
        boundary = MissionBoundary.from_env()
    except MissionDenied as exc:
        raise EffectRefused(f"mission boundary denied {op!r}: {exc}. Nothing was done.") from exc
    if boundary is None:
        yield
        return
    try:
        try:
            request = boundary.enforce(op, detail)
        except MissionDenied as exc:
            raise EffectRefused(f"mission boundary denied {op!r}: {exc}. Nothing was done.") from exc
        if isinstance(request, ActionResult):
            raise EffectRefused(f"this exact {op!r} was already done under this mission. Nothing was repeated.")
        yield
        boundary.record_authorized(request)
    finally:
        boundary.close()


def expansions(old: dict[str, Any] | None, new: dict[str, Any] | None) -> list[str]:
    """Every way the ``new`` tool permissions allow more than the ``old`` ones."""
    if not old:
        return []
    if not new:
        return ["the restrictions profile was turned off"]
    rank = {"deny": 0, "ask": 1, "allow": 2}
    found: list[str] = []
    for tool in sorted(set(old) | set(new)):
        o, n = old.get(tool) or {}, new.get(tool) or {}
        if rank.get(str(n.get("permission", "ask")), 1) > rank.get(str(o.get("permission", "ask")), 1):
            found.append(f"tools.{tool}.permission: {o.get('permission', 'ask')} -> {n.get('permission', 'ask')}")
        old_allow = set(o.get("allowlist") or ()) | set(o.get("allowlist_extra") or ())
        new_allow = set(n.get("allowlist") or ()) | set(n.get("allowlist_extra") or ())
        if old_allow and (not new_allow or new_allow - old_allow):
            added = sorted(new_allow - old_allow) if new_allow else ["(no allowlist: any command)"]
            found.append(f"tools.{tool}.allowlist gained {added}")
        for field in ("sensitive_patterns", "sensitive_file_patterns"):
            removed = set(o.get(field) or ()) - set(n.get(field) or ())
            if removed:
                found.append(f"tools.{tool}.{field} lost {sorted(removed)}")
    return found


def describe(restrictions: Restrictions) -> list[str]:
    """Plain lines for /context and `horus config validate`."""
    if not restrictions.active:
        return ["Restrictions profile: none (HORUS's built-in protections apply)."]
    if restrictions.error:
        return [f"Restrictions profile: NOT USABLE. {restrictions.error}."]
    lines = []
    for source, policy in zip(restrictions.sources, restrictions.policies):
        lines.append(f"Restrictions from {source}:")
        for name, t in sorted(policy.tool_permissions().items()):
            parts = []
            if t.permission == "deny":
                parts.append("denied")
            allow = t.allowlist + t.allowlist_extra
            if allow:
                parts.append("only " + ", ".join(allow))
            if t.sensitive_patterns:
                parts.append("never " + ", ".join(t.sensitive_patterns))
            if t.sensitive_file_patterns:
                parts.append("files never touched: " + ", ".join(t.sensitive_file_patterns))
            if name == "bash" and t.permission != "deny":
                parts.append("no chaining or substitution; only inside the OS sandbox")
            lines.append(f"  {name}: " + ("; ".join(parts) if parts else "no restriction"))
    lines.append("Never honored, whatever the profile says:")
    lines.extend(f"  - {item}" for item in NEVER_HONORED)
    return lines
