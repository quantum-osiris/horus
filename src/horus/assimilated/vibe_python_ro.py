# Copyright 2025-2026 Mistral AI
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Closed-world AST verifier proving inline Python snippets are strictly read-only.

Directly incorporated from ``mistralai/mistral-vibe`` ``v3.2.3`` (commit
``35af0100f57d``, ``Apache-2.0``),
``vibe/core/tools/builtins/_python_read_only.py``.
Modifications for HORUS: added ``is_read_only_python`` alias alongside
``python_only_reads``.
"""

from __future__ import annotations

import ast
import builtins

_MODULES = frozenset({
    "collections",
    "datetime",
    "fnmatch",
    "glob",
    "itertools",
    "json",
    "os",
    "os.path",
    "pathlib",
    "re",
    "sys",
    "textwrap",
    "tomllib",
})

_MODULE_MEMBERS = frozenset({
    "collections.Counter",
    "collections.OrderedDict",
    "collections.defaultdict",
    "collections.deque",
    "datetime.date",
    "datetime.datetime",
    "datetime.timedelta",
    "datetime.timezone",
    "fnmatch.filter",
    "fnmatch.fnmatch",
    "fnmatch.fnmatchcase",
    "glob.glob",
    "glob.iglob",
    "itertools.chain",
    "itertools.count",
    "itertools.groupby",
    "itertools.islice",
    "itertools.product",
    "json.dumps",
    "json.load",
    "json.loads",
    "os.environ",
    "os.getcwd",
    "os.getenv",
    "os.linesep",
    "os.listdir",
    "os.lstat",
    "os.path",
    "os.pathsep",
    "os.readlink",
    "os.scandir",
    "os.sep",
    "os.stat",
    "os.walk",
    "pathlib.Path",
    "pathlib.PurePath",
    "pathlib.PurePosixPath",
    "re.IGNORECASE",
    "re.MULTILINE",
    "re.compile",
    "re.escape",
    "re.findall",
    "re.finditer",
    "re.fullmatch",
    "re.match",
    "re.search",
    "re.split",
    "re.sub",
    "re.subn",
    "textwrap.dedent",
    "textwrap.fill",
    "textwrap.indent",
    "textwrap.shorten",
    "textwrap.wrap",
    "tomllib.load",
    "tomllib.loads",
}) | {
    f"os.path.{name}"
    for name in (
        "abspath",
        "basename",
        "dirname",
        "exists",
        "expanduser",
        "expandvars",
        "getmtime",
        "getsize",
        "isabs",
        "isdir",
        "isfile",
        "islink",
        "join",
        "normpath",
        "realpath",
        "relpath",
        "split",
        "splitext",
    )
}

_BUILTINS = frozenset({
    "abs",
    "all",
    "any",
    "bool",
    "dict",
    "enumerate",
    "filter",
    "float",
    "frozenset",
    "hasattr",
    "int",
    "isinstance",
    "len",
    "list",
    "map",
    "max",
    "min",
    "print",
    "range",
    "repr",
    "reversed",
    "round",
    "set",
    "sorted",
    "str",
    "sum",
    "tuple",
    "zip",
    "Exception",
    "OSError",
    "KeyError",
    "ValueError",
    "FileNotFoundError",
    "PermissionError",
    "UnicodeDecodeError",
})

_READ_METHODS = frozenset({
    "absolute",
    "as_posix",
    "casefold",
    "count",
    "decode",
    "endswith",
    "exists",
    "expanduser",
    "find",
    "findall",
    "finditer",
    "format",
    "fullmatch",
    "get",
    "glob",
    "group",
    "groupdict",
    "groups",
    "home",
    "cwd",
    "index",
    "is_absolute",
    "is_dir",
    "is_file",
    "is_symlink",
    "isalnum",
    "isalpha",
    "isdigit",
    "items",
    "iterdir",
    "join",
    "joinpath",
    "keys",
    "ljust",
    "lower",
    "lstat",
    "lstrip",
    "match",
    "most_common",
    "partition",
    "read",
    "read_bytes",
    "read_text",
    "readline",
    "readlines",
    "relative_to",
    "removeprefix",
    "removesuffix",
    "resolve",
    "rfind",
    "rglob",
    "rjust",
    "rpartition",
    "rsplit",
    "rstrip",
    "samefile",
    "search",
    "span",
    "split",
    "splitlines",
    "start",
    "end",
    "startswith",
    "stat",
    "strip",
    "sub",
    "title",
    "upper",
    "values",
    "with_name",
    "with_suffix",
    "zfill",
})

_LOCAL_MUTATORS = frozenset({
    "add",
    "append",
    "clear",
    "extend",
    "insert",
    "pop",
    "remove",
    "setdefault",
    "sort",
    "update",
})

_DATA_ATTRIBUTES = frozenset({
    "anchor",
    "drive",
    "lastindex",
    "name",
    "parent",
    "parents",
    "parts",
    "path",
    "pattern",
    "root",
    "st_atime",
    "st_ctime",
    "st_gid",
    "st_ino",
    "st_mode",
    "st_mtime",
    "st_nlink",
    "st_size",
    "st_uid",
    "stem",
    "string",
    "suffix",
    "suffixes",
})

_MODULE_CONSTANTS = frozenset({
    "os.linesep",
    "os.pathsep",
    "os.sep",
    "re.IGNORECASE",
    "re.MULTILINE",
})

_TEXT_READS = frozenset({"read", "read_text", "readline"})
_TEXT_METHODS = frozenset({
    "casefold",
    "format",
    "join",
    "lower",
    "lstrip",
    "removeprefix",
    "removesuffix",
    "replace",
    "rstrip",
    "strip",
    "title",
    "upper",
    "zfill",
})
_SYS_READS = frozenset({"read", "readline", "readlines"})
_KEYED = frozenset({"sorted", "min", "max"})
_READ_MODES = frozenset({"r", "rb", "rt"})
_OPEN_KEYWORDS = frozenset({"mode", "encoding", "errors", "newline", "buffering"})

_STATEMENTS = (
    ast.Module,
    ast.Expr,
    ast.Assign,
    ast.AugAssign,
    ast.AnnAssign,
    ast.For,
    ast.While,
    ast.If,
    ast.With,
    ast.Try,
    ast.ExceptHandler,
    ast.Pass,
    ast.Break,
    ast.Continue,
    ast.Raise,
    ast.Assert,
    ast.Import,
    ast.ImportFrom,
)

_EXPRESSIONS = (
    ast.BoolOp,
    ast.BinOp,
    ast.UnaryOp,
    ast.Lambda,
    ast.IfExp,
    ast.Dict,
    ast.Set,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
    ast.Compare,
    ast.Call,
    ast.FormattedValue,
    ast.JoinedStr,
    ast.Constant,
    ast.Attribute,
    ast.Subscript,
    ast.Starred,
    ast.Name,
    ast.List,
    ast.Tuple,
    ast.Slice,
    ast.comprehension,
    ast.keyword,
    ast.arguments,
    ast.arg,
    ast.withitem,
    ast.alias,
    ast.expr_context,
    ast.boolop,
    ast.operator,
    ast.unaryop,
    ast.cmpop,
)


def python_only_reads(code: str) -> bool:
    """Return True iff ``code`` provably only reads using allowlisted AST nodes/imports."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError):
        return False
    return _Reader(tree).only_reads()


def is_read_only_python(source: str) -> bool:
    """Alias for :func:`python_only_reads`."""
    return python_only_reads(source)


class _Reader:
    def __init__(self, tree: ast.Module) -> None:
        self._tree = tree
        self._imported: dict[str, str] = {}
        self._locals: set[str] = set()
        self._containers: set[str] = set()
        self._texts: set[str] = set()
        self._callees = {
            id(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)
        }
        self._parents = {
            id(child): node
            for node in ast.walk(tree)
            for child in ast.iter_child_nodes(node)
        }

    def only_reads(self) -> bool:
        nodes = list(ast.walk(self._tree))
        if not all(isinstance(node, _STATEMENTS + _EXPRESSIONS) for node in nodes):
            return False
        if not all(self._import_ok(node) for node in nodes):
            return False
        if self._rebinds_a_fixed_name(nodes):
            return False
        self._bind(nodes)
        return all(self._node_ok(node) for node in nodes)

    def _import_ok(self, node: ast.AST) -> bool:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in _MODULES or alias.asname:
                    return False
                root = alias.name.partition(".")[0]
                self._imported[root] = root
            return True
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level or module not in _MODULES:
                return False
            for alias in node.names:
                member = f"{module}.{alias.name}"
                if member not in _MODULE_MEMBERS or alias.asname:
                    return False
                self._imported[alias.name] = member
        return True

    def _rebinds_a_fixed_name(self, nodes: list[ast.AST]) -> bool:
        fixed = (
            set(dir(builtins))
            | {module.partition(".")[0] for module in _MODULES}
            | set(self._imported)
        )
        for node in nodes:
            if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
                bound = node.id
            elif isinstance(node, ast.arg):
                bound = node.arg
            elif isinstance(node, ast.ExceptHandler) and node.name:
                bound = node.name
            else:
                continue
            if bound in fixed:
                return True
        return False

    def _bind(self, nodes: list[ast.AST]) -> None:
        values: dict[str, list[ast.expr | None]] = {}
        for node in nodes:
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                values.setdefault(node.id, []).append(self._bound_value(node))
            elif isinstance(node, ast.arg):
                values.setdefault(node.arg, []).append(None)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                values.setdefault(node.name, []).append(None)
        self._locals = set(values)
        self._containers = {
            name
            for name, bound in values.items()
            if all(value is not None and _builds_container(value) for value in bound)
        }
        for _ in range(3):
            self._texts = {
                name
                for name, bound in values.items()
                if all(value is not None and self._is_text(value) for value in bound)
            }

    def _bound_value(self, name: ast.Name) -> ast.expr | None:
        parent = self._parents.get(id(name))
        if isinstance(parent, ast.Assign) and any(
            target is name for target in parent.targets
        ):
            return parent.value
        if isinstance(parent, ast.AnnAssign) and parent.target is name:
            return parent.value
        return None

    def _escapes(self, node: ast.expr) -> bool:
        parent = self._parents.get(id(node))
        if id(node) in self._callees:
            return False
        if isinstance(parent, ast.Attribute) and parent.value is node:
            return False
        return not (
            isinstance(parent, ast.Subscript)
            and parent.value is node
            and isinstance(parent.ctx, ast.Load)
        )

    def _node_ok(self, node: ast.AST) -> bool:
        if isinstance(node, ast.Name):
            return self._name_ok(node)
        if isinstance(node, ast.Attribute):
            return self._attribute_ok(node)
        if isinstance(node, ast.Call):
            return self._call_ok(node)
        if isinstance(node, ast.Lambda):
            return self._is_sort_key(node)
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            return all(self._target_ok(target) for target in targets)
        if isinstance(node, ast.With):
            return all(
                isinstance(item.context_expr, ast.Call)
                and _is_name(item.context_expr.func, "open")
                for item in node.items
            )
        if isinstance(node, ast.For):
            return self._target_ok(node.target)
        return True

    def _is_sort_key(self, node: ast.Lambda) -> bool:
        keyword = self._parents.get(id(node))
        call = self._parents.get(id(keyword))
        return (
            isinstance(keyword, ast.keyword)
            and keyword.arg == "key"
            and isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name)
            and call.func.id in _KEYED
        )

    def _name_ok(self, node: ast.Name) -> bool:
        if node.id.startswith("_"):
            return False
        if not isinstance(node.ctx, ast.Load):
            return True
        if node.id in self._imported:
            return not self._escapes(node)
        if node.id in self._locals:
            return True
        return node.id in _BUILTINS or (node.id == "open" and id(node) in self._callees)

    def _attribute_ok(self, node: ast.Attribute) -> bool:
        if node.attr.startswith("_") or not isinstance(node.ctx, ast.Load):
            return False
        member = self._member(node)
        if member is not None:
            if member.partition(".")[0] == "sys":
                return self._sys_ok(node, member)
            if member in _MODULE_CONSTANTS:
                return True
            return (
                member in _MODULE_MEMBERS
                or member in _MODULES
                or self._module_method_ok(member)
            ) and not self._escapes(node)
        if id(node) in self._callees:
            return True
        return node.attr in _DATA_ATTRIBUTES or node.attr in _READ_METHODS

    def _sys_ok(self, node: ast.Attribute, member: str) -> bool:
        parent = self._parents.get(id(node))
        match member:
            case "sys.argv":
                return True
            case "sys.stdin":
                return (
                    (isinstance(parent, ast.Attribute) and parent.attr in _SYS_READS)
                    or (
                        isinstance(parent, (ast.For, ast.comprehension))
                        and parent.iter is node
                    )
                    or (
                        isinstance(parent, ast.Call)
                        and parent.args == [node]
                        and isinstance(parent.func, ast.Attribute)
                        and self._member(parent.func) == "json.load"
                    )
                )
            case _:
                return (
                    member.removeprefix("sys.stdin.") in _SYS_READS
                    and id(node) in self._callees
                )

    def _call_ok(self, node: ast.Call) -> bool:
        func = node.func
        if isinstance(func, ast.Name):
            return self._name_call_ok(func, node)
        if isinstance(func, ast.Attribute):
            member = self._member(func)
            if member is not None:
                return (
                    member in _MODULE_MEMBERS
                    or self._module_method_ok(member)
                    or (
                        member.startswith("sys.stdin.")
                        and member.removeprefix("sys.stdin.") in _SYS_READS
                    )
                )
            if func.attr in _LOCAL_MUTATORS:
                return (
                    isinstance(func.value, ast.Name)
                    and func.value.id in self._containers
                )
            if func.attr == "replace":
                return self._is_text(func.value)
            return func.attr in _READ_METHODS
        return False

    def _name_call_ok(self, func: ast.Name, node: ast.Call) -> bool:
        if func.id == "open":
            return _opens_for_reading(node)
        if func.id in self._locals:
            return False
        return func.id in _BUILTINS or self._imported.get(func.id) in _MODULE_MEMBERS

    def _module_method_ok(self, member: str) -> bool:
        owner, _, method = member.rpartition(".")
        return owner in _MODULE_MEMBERS and method in _READ_METHODS

    def _member(self, node: ast.Attribute) -> str | None:
        parts = [node.attr]
        value: ast.expr = node.value
        while isinstance(value, ast.Attribute):
            parts.append(value.attr)
            value = value.value
        if not isinstance(value, ast.Name) or value.id not in self._imported:
            return None
        return ".".join([self._imported[value.id], *reversed(parts)])

    def _target_ok(self, target: ast.expr) -> bool:
        if isinstance(target, ast.Name):
            return True
        if isinstance(target, (ast.Tuple, ast.List)):
            return all(self._target_ok(element) for element in target.elts)
        if isinstance(target, ast.Subscript):
            return (
                isinstance(target.value, ast.Name)
                and target.value.id in self._containers
            )
        return False

    def _is_text(self, node: ast.expr) -> bool:
        if isinstance(node, (ast.Constant, ast.JoinedStr)):
            return isinstance(node, ast.JoinedStr) or isinstance(node.value, str)
        if isinstance(node, ast.Name):
            return node.id in self._texts
        if isinstance(node, ast.Subscript):
            return isinstance(node.slice, ast.Slice) and self._is_text(node.value)
        func = node.func if isinstance(node, ast.Call) else None
        if isinstance(func, ast.Name):
            return func.id in {"str", "repr"}
        if not isinstance(func, ast.Attribute):
            return False
        if self._member(func) == "json.dumps":
            return True
        return func.attr in _TEXT_READS or (
            func.attr in _TEXT_METHODS and self._is_text(func.value)
        )


def _builds_container(value: ast.expr) -> bool:
    if isinstance(
        value, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)
    ):
        return True
    return (
        isinstance(value, ast.Call)
        and isinstance(value.func, ast.Name)
        and value.func.id in {"list", "dict", "set"}
    )


def _is_name(node: ast.expr, name: str) -> bool:
    return isinstance(node, ast.Name) and node.id == name


def _opens_for_reading(call: ast.Call) -> bool:
    if len(call.args) > 2 or any(isinstance(arg, ast.Starred) for arg in call.args):
        return False
    modes = [*call.args[1:2]]
    for keyword in call.keywords:
        if keyword.arg not in _OPEN_KEYWORDS:
            return False
        if keyword.arg == "mode":
            modes.append(keyword.value)
    return all(
        isinstance(mode, ast.Constant) and mode.value in _READ_MODES for mode in modes
    )


__all__ = ["is_read_only_python", "python_only_reads"]
