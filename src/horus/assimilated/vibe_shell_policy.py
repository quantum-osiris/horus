# Copyright 2025-2026 Mistral AI
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Shell command option security policy & git config analyzer.

Directly adapted from ``mistralai/mistral-vibe`` ``v3.2.3`` (commit
``35af0100f57d``, ``Apache-2.0``),
``vibe/core/tools/builtins/_shell_command_policy.py``.
Modifications for HORUS: added ``is_read_only_command`` convenience alias
and preserved ``v2.25.5`` public exports (``ShellCommandPolicy``,
``analyze_shell_command_policy``, ``has_option_guardrails``, ``path_candidates``).
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import posixpath
import re
from typing import NamedTuple
import unicodedata

ONLY_READING_COMMANDS_POSIX: frozenset[str] = frozenset({
    "basename",
    "cat",
    "comm",
    "cut",
    "date",
    "diff",
    "dirname",
    "du",
    "file",
    "find",
    "fmt",
    "fold",
    "grep",
    "head",
    "join",
    "jq",
    "less",
    "ls",
    "md5sum",
    "more",
    "nl",
    "od",
    "paste",
    "pwd",
    "readlink",
    "rg",
    "sed",
    "sha1sum",
    "sha256sum",
    "shasum",
    "sort",
    "stat",
    "sum",
    "tac",
    "tail",
    "tr",
    "tree",
    "uname",
    "uniq",
    "wc",
    "which",
    "whoami",
})
_READERS_THAT_ASK = frozenset({"rg", "sed", "tree", "whoami"})
READ_ONLY_COMMANDS_POSIX: tuple[str, ...] = tuple(
    sorted(ONLY_READING_COMMANDS_POSIX - _READERS_THAT_ASK)
)
READ_ONLY_COMMANDS_WINDOWS: tuple[str, ...] = (
    "dir",
    "findstr",
    "more",
    "type",
    "ver",
    "where",
)

_SED_VALUE_OPTIONS = frozenset("efl")
_SED_AMBIGUOUS = -2
_SED_SCRIPT_OPTIONS = frozenset("ef")
_SED_IN_PLACE_SHORT = frozenset("iI")
_SED_FILE_COMMANDS = frozenset("ewWrR")
_SED_FILE_FLAGS = frozenset("ew")
_SED_LINE_COMMANDS = frozenset("aic")
_SED_LABEL_COMMANDS = frozenset(":btTv")
_SED_NUMBER_COMMANDS = frozenset("lqQL")
_SED_PLAIN_COMMANDS = frozenset("{=dDgGhHnNpPxFz")


@dataclass(frozen=True)
class ShellCommandPolicy:
    requires_approval: bool = False
    inspect_positional_paths: bool = False
    inspect_git_repository: bool = False
    option_path_values: tuple[str, ...] = ()
    reads_recursively: bool = False


def _matches_long_option(token: str, option: str) -> bool:
    option_token = token.partition("=")[0]
    return option_token == option or (
        option_token.startswith("--")
        and option_token != "--"
        and option.startswith(option_token)
    )


def _contains_short_option(
    token: str, options: frozenset[str], *, preceding_value_options: frozenset[str]
) -> bool:
    if not token.startswith("-") or token.startswith("--"):
        return False
    for option in token[1:]:
        if option in options:
            return True
        if option in preceding_value_options:
            return False
    return False


def _long_option_values(args: list[str], options: frozenset[str]) -> tuple[str, ...]:
    option_tokens = _option_tokens(args)
    values: list[str] = []
    for index, token in enumerate(option_tokens):
        _, separator, attached_value = token.partition("=")
        if not any(_matches_long_option(token, option) for option in options):
            continue
        if separator and attached_value:
            values.append(attached_value)
        elif not separator and index + 1 < len(option_tokens):
            values.append(option_tokens[index + 1])
    return tuple(values)


def _short_option_values(
    args: list[str], options: frozenset[str], *, preceding_value_options: frozenset[str]
) -> tuple[str, ...]:
    option_tokens = _option_tokens(args)
    values: list[str] = []
    for token_index, token in enumerate(option_tokens):
        if not token.startswith("-") or token.startswith("--"):
            continue
        for option_index, option in enumerate(token[1:]):
            if option in options:
                attached_value = token[option_index + 2 :]
                if attached_value:
                    values.append(attached_value)
                elif token_index + 1 < len(option_tokens):
                    values.append(option_tokens[token_index + 1])
                break
            if option in preceding_value_options:
                break
    return tuple(values)


def _option_tokens(args: list[str]) -> tuple[str, ...]:
    try:
        end = args.index("--")
    except ValueError:
        return tuple(args)
    return tuple(args[:end])


def _sort_policy(args: list[str]) -> ShellCommandPolicy:
    options = _option_tokens(args)
    side_effecting_long = {
        "--compress-program",
        "--files0-from",
        "--output",
        "--temporary-directory",
    }
    requires_approval = any(
        any(_matches_long_option(token, option) for option in side_effecting_long)
        or _contains_short_option(
            token,
            frozenset({"o", "T"}),
            preceding_value_options=frozenset({"k", "S", "t"}),
        )
        for token in options
    )
    return ShellCommandPolicy(
        requires_approval=requires_approval,
        option_path_values=_long_option_values(args, frozenset({"--random-source"})),
    )


def _grep_policy(args: list[str]) -> ShellCommandPolicy:
    directory_actions = (
        *_long_option_values(args, frozenset({"--directories"})),
        *_short_option_values(
            args,
            frozenset({"d"}),
            preceding_value_options=frozenset({"A", "B", "C", "D", "e", "f", "m"}),
        ),
    )
    recursive = any(
        [action for action in ("read", "recurse", "skip") if action.startswith(value)]
        == ["recurse"]
        for value in directory_actions
    ) or any(
        _matches_long_option(option, "--recursive")
        or _matches_long_option(option, "--dereference-recursive")
        or _contains_short_option(
            option,
            frozenset({"r", "R"}),
            preceding_value_options=frozenset({"A", "B", "C", "D", "d", "e", "f", "m"}),
        )
        for option in _option_tokens(args)
    )
    return ShellCommandPolicy(
        reads_recursively=recursive,
        option_path_values=(
            *_long_option_values(args, frozenset({"--exclude-from", "--file"})),
            *_short_option_values(
                args,
                frozenset({"f"}),
                preceding_value_options=frozenset({"A", "B", "C", "D", "d", "e", "m"}),
            ),
        ),
    )


def _grep_positional_paths(
    args: list[str], *, pattern_may_be_omitted: bool
) -> tuple[str, ...]:
    value_options = frozenset({"A", "B", "C", "D", "d", "e", "f", "m"})
    long_value_options = frozenset({
        "--after-context",
        "--before-context",
        "--binary-files",
        "--context",
        "--devices",
        "--directories",
        "--exclude",
        "--exclude-dir",
        "--exclude-from",
        "--file",
        "--group-separator",
        "--include",
        "--include-dir",
        "--label",
        "--max-count",
        "--regexp",
    })
    long_options = long_value_options | frozenset({
        "--basic-regexp",
        "--binary",
        "--byte-offset",
        "--color",
        "--colour",
        "--count",
        "--dereference-recursive",
        "--extended-regexp",
        "--files-with-matches",
        "--files-without-match",
        "--fixed-strings",
        "--help",
        "--ignore-case",
        "--initial-tab",
        "--invert-match",
        "--line-buffered",
        "--line-number",
        "--line-regexp",
        "--mmap",
        "--no-filename",
        "--no-group-separator",
        "--no-ignore-case",
        "--no-messages",
        "--null",
        "--null-data",
        "--only-matching",
        "--perl-regexp",
        "--quiet",
        "--recursive",
        "--silent",
        "--text",
        "--unix-byte-offsets",
        "--version",
        "--with-filename",
        "--word-regexp",
    })
    explicit_pattern = False
    pattern_is_uncertain = False
    positional: list[str] = []
    index = 0
    options_ended = False

    while index < len(args):
        token = args[index]
        if not options_ended and token == "--":
            options_ended = True
            index += 1
            continue
        if not options_ended and token.startswith("--"):
            option_name, separator, _ = token.partition("=")
            matching_options = (
                (option_name,)
                if option_name in long_options
                else tuple(
                    option
                    for option in long_options
                    if _matches_long_option(token, option)
                )
            )
            if any(option in {"--regexp", "--file"} for option in matching_options):
                explicit_pattern = True
            if len(matching_options) > 1:
                pattern_is_uncertain = True
            if (
                not separator
                and len(matching_options) == 1
                and matching_options[0] in long_value_options
                and matching_options[0] != "--context"
            ):
                index += 1
            index += 1
            continue
        if not options_ended and token.startswith("-") and token != "-":
            for option_index, option in enumerate(token[1:]):
                if option not in value_options:
                    continue
                if option in {"e", "f"}:
                    explicit_pattern = True
                if not token[option_index + 2 :]:
                    index += 1
                break
            index += 1
            continue
        positional.append(token)
        index += 1

    if (
        not explicit_pattern
        and not pattern_is_uncertain
        and positional
        and not (pattern_may_be_omitted and len(positional) == 1)
    ):
        positional.pop(0)
    return tuple(positional)


def _file_policy(args: list[str]) -> ShellCommandPolicy:
    options = _option_tokens(args)
    files_from = (
        *_long_option_values(args, frozenset({"--files-from"})),
        *_short_option_values(
            args, frozenset({"f"}), preceding_value_options=frozenset({"e", "F", "P"})
        ),
    )
    magic_files = (
        *_long_option_values(args, frozenset({"--magic-file"})),
        *_short_option_values(
            args, frozenset({"m"}), preceding_value_options=frozenset({"e", "F", "P"})
        ),
    )
    return ShellCommandPolicy(
        requires_approval=any(
            any(
                _matches_long_option(token, option)
                for option in {
                    "--compile",
                    "--files-from",
                    "--uncompress",
                    "--uncompress-noreport",
                }
            )
            or _contains_short_option(
                token,
                frozenset({"C", "f", "z", "Z"}),
                preceding_value_options=frozenset({"e", "F", "m", "P"}),
            )
            for token in options
        ),
        option_path_values=files_from
        + tuple(path for value in magic_files for path in value.split(":")),
    )


def _files0_from_policy(args: list[str]) -> ShellCommandPolicy:
    values = _long_option_values(args, frozenset({"--files0-from"}))
    return ShellCommandPolicy(
        requires_approval=any(
            _matches_long_option(token, "--files0-from")
            for token in _option_tokens(args)
        ),
        option_path_values=values,
    )


def _du_policy(args: list[str]) -> ShellCommandPolicy:
    files0_from = _long_option_values(args, frozenset({"--files0-from"}))
    exclude_from = (
        *_long_option_values(args, frozenset({"--exclude-from"})),
        *_short_option_values(
            args, frozenset({"X"}), preceding_value_options=frozenset({"B", "d", "t"})
        ),
    )
    return ShellCommandPolicy(
        requires_approval=any(
            _matches_long_option(token, "--files0-from")
            for token in _option_tokens(args)
        ),
        option_path_values=files0_from + exclude_from,
    )


_BSD_DATE_COMPONENT_LENGTHS = frozenset({2, 4, 6, 8, 10, 12})
_BSD_DATE_SECONDS_LENGTH = 2


def _date_short_option_state(token: str) -> tuple[bool, bool, bool]:
    has_no_set = False
    has_input_format = False
    value_options = frozenset({"d", "f", "r", "v", "z"})
    for index, option in enumerate(token[1:]):
        has_no_set = has_no_set or option == "j"
        has_input_format = has_input_format or option == "f"
        if option == "I":
            break
        if option in value_options:
            return has_no_set, has_input_format, index + 2 == len(token)
    return has_no_set, has_input_format, False


def _matches_bsd_date_setting_operand(value: str) -> bool:
    date_part, separator, seconds = value.partition(".")
    return (
        date_part.isdigit()
        and len(date_part) in _BSD_DATE_COMPONENT_LENGTHS
        and (
            not separator
            or (len(seconds) == _BSD_DATE_SECONDS_LENGTH and seconds.isdigit())
        )
    )


def _date_has_setting_operand(args: list[str]) -> bool:
    has_no_set = False
    has_input_format = False
    positional: list[str] = []
    skip_next = False
    options_ended = False
    long_value_options = frozenset({"--date", "--file", "--reference", "--rfc-3339"})

    for token in args:
        if skip_next:
            skip_next = False
            continue
        if options_ended:
            if not token.startswith("+"):
                positional.append(token)
            continue
        if token == "--":
            options_ended = True
            continue
        if token.startswith("+"):
            continue
        if token.startswith("--"):
            option, separator, _value = token.partition("=")
            if not separator and option in long_value_options:
                skip_next = True
            continue
        if token.startswith("-") and token != "-":
            token_no_set, token_input_format, skip_next = _date_short_option_state(token)
            has_no_set = has_no_set or token_no_set
            has_input_format = has_input_format or token_input_format
            continue
        positional.append(token)

    if has_no_set or not positional:
        return False
    if has_input_format:
        return True
    return any(_matches_bsd_date_setting_operand(value) for value in positional)


def _date_policy(args: list[str]) -> ShellCommandPolicy:
    requires_approval = _date_has_setting_operand(args) or any(
        _matches_long_option(token, "--set")
        or _contains_short_option(
            token,
            frozenset({"s"}),
            preceding_value_options=frozenset({"d", "f", "I", "r"}),
        )
        for token in _option_tokens(args)
    )
    return ShellCommandPolicy(
        requires_approval=requires_approval,
        option_path_values=(
            *_long_option_values(args, frozenset({"--file"})),
            *_short_option_values(
                args, frozenset({"f"}), preceding_value_options=frozenset({"d", "s"})
            ),
        ),
    )


def _diff_policy(args: list[str]) -> ShellCommandPolicy:
    recursive = any(
        _matches_long_option(option, "--recursive")
        or _contains_short_option(
            option,
            frozenset({"r"}),
            preceding_value_options=frozenset({"C", "D", "F", "I", "L", "S", "U", "W", "X", "x"}),
        )
        for option in _option_tokens(args)
    )
    return ShellCommandPolicy(
        reads_recursively=recursive,
        option_path_values=(
            *_long_option_values(
                args, frozenset({"--exclude-from", "--from-file", "--to-file"})
            ),
            *_short_option_values(
                args,
                frozenset({"X"}),
                preceding_value_options=frozenset({"C", "D", "F", "I", "L", "S", "U", "W", "x"}),
            ),
        ),
    )


def _find_policy(args: list[str]) -> ShellCommandPolicy:
    side_effecting_predicates = {
        "-delete",
        "-exec",
        "-execdir",
        "-fls",
        "-fprint",
        "-fprintf",
        "-fprint0",
        "-ok",
        "-okdir",
    }
    return ShellCommandPolicy(
        requires_approval=any(
            token in side_effecting_predicates or token == "-files0-from"
            for token in _option_tokens(args)
        )
    )


def _checksum_policy(args: list[str]) -> ShellCommandPolicy:
    return ShellCommandPolicy(
        requires_approval=any(
            _matches_long_option(token, "--check")
            or _contains_short_option(
                token, frozenset({"c"}), preceding_value_options=frozenset({"a"})
            )
            for token in _option_tokens(args)
        )
    )


_LESS_LONG_VALUE_OPTIONS = frozenset({
    "--autosave",
    "--buffers",
    "--cmd",
    "--color",
    "--emouse",
    "--end-prompt",
    "--jump-target",
    "--lesskey-content",
    "--lesskey-context",
    "--lesskey-file",
    "--lesskey-src",
    "--log-file",
    "--max-back-scroll",
    "--max-forw-scroll",
    "--pattern",
    "--prompt",
    "--quotes",
    "--rscroll",
    "--shift",
    "--tabs",
    "--tag",
    "--tag-file",
    "--window",
})
_LESS_APPROVAL_LONG_OPTIONS = frozenset({
    "--autosave",
    "--cmd",
    "--lesskey-content",
    "--lesskey-context",
    "--lesskey-file",
    "--lesskey-src",
    "--log-file",
    "--tag",
    "--tag-file",
})
_LESS_SHORT_VALUE_OPTIONS = frozenset('"#DbhjkopPtTxyz')
_LESS_SHORT_NUMERIC_VALUE_OPTIONS = frozenset("#bhjxyz")
_LESS_LONG_NUMERIC_VALUE_OPTIONS = frozenset({
    "--buffers",
    "--header",
    "--jump-target",
    "--line-num-width",
    "--match-shift",
    "--max-back-scroll",
    "--max-forw-scroll",
    "--modelines",
    "--shift",
    "--status-col-width",
    "--tabs",
    "--wheel-lines",
    "--window",
})
_LESS_LONG_STRING_VALUE_OPTIONS = _LESS_LONG_VALUE_OPTIONS | frozenset({
    "--intr",
    "--search-options",
})
_LESS_APPROVAL_SHORT_OPTIONS = frozenset({"k", "o", "O", "t", "T"})


def _normalize_less_long_option(token: str) -> str:
    if token.startswith("--+"):
        token = "--" + token[3:]
    option, separator, value = token.partition("=")
    return option.lower() + separator + value


def _less_startup_requires_approval(token: str) -> bool:
    command = token[2:] if token.startswith("++") else token[1:]
    if command in {"g", "G"} or (
        command and all("0" <= character <= "9" for character in command)
    ):
        return False
    if not (command.startswith(("/", "?")) and command.isprintable()):
        return True
    return _less_string_value_requires_approval(command[1:])


def _less_numeric_value_requires_approval(value: str) -> bool:
    index = 0
    if len(value) > 1 and value[0] == "-" and ("0" <= value[1] <= "9" or value[1] == "."):
        index = 1
    while index < len(value) and ("0" <= value[index] <= "9" or value[index] in {".", ","}):
        index += 1
    suffix = value[index:]
    if not suffix:
        return False
    if not suffix.startswith(("-", "+")):
        suffix = "-" + suffix
    return _less_policy([suffix]).requires_approval


def _less_string_value_requires_approval(value: str) -> bool:
    _, separator, suffix = value.partition("$")
    if not separator or not suffix:
        return False
    if not suffix.startswith(("-", "+")):
        suffix = "-" + suffix
    return _less_policy([suffix]).requires_approval


def _less_long_option_requires_approval(token: str) -> bool:
    if any(_matches_long_option(token, option) for option in _LESS_APPROVAL_LONG_OPTIONS):
        return True
    option, separator, attached_value = token.partition("=")
    if not separator:
        return False
    if any(_matches_long_option(option, n) for n in _LESS_LONG_NUMERIC_VALUE_OPTIONS):
        return _less_numeric_value_requires_approval(attached_value)
    if any(_matches_long_option(option, s) for s in _LESS_LONG_STRING_VALUE_OPTIONS):
        return _less_string_value_requires_approval(attached_value)
    if "$" in attached_value:
        return _less_string_value_requires_approval(attached_value)
    return False


def _less_short_option_action(token: str) -> tuple[bool, bool]:
    index = 1
    while index < len(token):
        remainder = token[index:]
        if remainder.startswith("--"):
            normalized = _normalize_less_long_option(remainder)
            return _less_long_option_requires_approval(normalized), False
        option = token[index]
        if option == "$":
            index += 1
            continue
        if option == "+":
            return _less_startup_requires_approval(remainder), False
        if "0" <= option <= "9":
            return _less_numeric_value_requires_approval(remainder), False
        if option in _LESS_APPROVAL_SHORT_OPTIONS:
            return True, False
        if option not in _LESS_SHORT_VALUE_OPTIONS:
            index += 1
            continue
        attached_value = token[index + 1 :]
        if option in _LESS_SHORT_NUMERIC_VALUE_OPTIONS:
            requires_approval = bool(
                attached_value and _less_numeric_value_requires_approval(attached_value)
            )
        else:
            requires_approval = bool(
                attached_value and _less_string_value_requires_approval(attached_value)
            )
        return requires_approval, not attached_value
    return False, False


def _less_policy(args: list[str]) -> ShellCommandPolicy:
    if any(not argument.isprintable() for argument in args):
        return ShellCommandPolicy(requires_approval=True)
    for argument in args:
        _, separator, resumed = argument.partition("$")
        if not separator or not (resumed := resumed.lstrip()):
            continue
        if not resumed.startswith(("-", "+")):
            resumed = "-" + resumed
        if _less_policy([resumed]).requires_approval:
            return ShellCommandPolicy(requires_approval=True)
    skip_next = False
    option_tokens = [(token, argument == "--") for argument in args for token in argument.split()]
    for token, ends_options in option_tokens:
        if skip_next:
            skip_next = False
            continue
        if token == "--" and ends_options:
            break
        if token.startswith("+") and _less_startup_requires_approval(token):
            return ShellCommandPolicy(requires_approval=True)
        if token.startswith("--"):
            normalized = _normalize_less_long_option(token)
            if _less_long_option_requires_approval(normalized):
                return ShellCommandPolicy(requires_approval=True)
            if "=" not in normalized and normalized in _LESS_LONG_VALUE_OPTIONS:
                skip_next = True
            continue
        if not token.startswith("-"):
            continue
        requires_approval, skip_next = _less_short_option_action(token)
        if requires_approval:
            return ShellCommandPolicy(requires_approval=True)
    return ShellCommandPolicy()


def _tree_policy(args: list[str]) -> ShellCommandPolicy:
    requires_approval = any(
        _matches_long_option(token, "--output")
        or (
            token.startswith("-")
            and not token.startswith("--")
            and bool({"o", "R"} & set(token[1:]))
        )
        for token in _option_tokens(args)
    )
    return ShellCommandPolicy(
        requires_approval=requires_approval,
        inspect_positional_paths=True,
        option_path_values=_long_option_values(args, frozenset({"--gitfile"})),
    )


_RG_VALUE_SHORT = frozenset("ABCEMTdefgjmrt")
_RG_VALUE_LONG = frozenset({
    "--after-context", "--before-context", "--color", "--colors", "--context",
    "--context-separator", "--dfa-size-limit", "--encoding", "--engine",
    "--field-context-separator", "--field-match-separator", "--file", "--glob",
    "--hostname-bin", "--hyperlink-format", "--iglob", "--ignore-file",
    "--max-columns", "--max-count", "--max-depth", "--max-filesize",
    "--path-separator", "--pre", "--pre-glob", "--regex-size-limit", "--regexp",
    "--replace", "--sort", "--sortr", "--threads", "--type", "--type-add",
    "--type-clear", "--type-not",
})
_RG_REACHES_HIDDEN_LONG = frozenset({"--hidden", "--follow", "--glob", "--iglob", "--unrestricted"})
_RG_REACHES_HIDDEN_SHORT = frozenset("u.Lg")
_RG_FILE_LONG = frozenset({"--file", "--ignore-file"})
_RG_NO_PATTERN_LONG = frozenset({"--files", "--type-list"})


class _RgArguments(NamedTuple):
    files: list[str]
    reaches_hidden: bool


def _rg_arguments(args: list[str]) -> _RgArguments:
    positionals: list[str] = []
    read_files: list[str] = []
    pattern_given = False
    reaches_hidden = False
    pending: str | None = None
    options_ended = False
    for token in args:
        if pending is not None:
            if pending == "file":
                read_files.append(token)
            pending = None
        elif options_ended or not token.startswith("-") or token == "-":
            positionals.append(token)
        elif token == "--":
            options_ended = True
        elif token.startswith("--"):
            name, has_value, value = token.partition("=")
            reaches_hidden |= name in _RG_REACHES_HIDDEN_LONG or name.startswith("--no-ignore")
            pattern_given |= name in {"--regexp", "--file"} | _RG_NO_PATTERN_LONG
            if name in _RG_FILE_LONG and has_value:
                read_files.append(value)
            elif name in _RG_VALUE_LONG and not has_value:
                pending = "file" if name in _RG_FILE_LONG else "value"
        else:
            for offset, letter in enumerate(token[1:], start=1):
                reaches_hidden |= letter in _RG_REACHES_HIDDEN_SHORT
                pattern_given |= letter in "ef"
                if letter in _RG_VALUE_SHORT:
                    attached = token[offset + 1 :].removeprefix("=")
                    if letter == "f" and attached:
                        read_files.append(attached)
                    elif not attached:
                        pending = "file" if letter == "f" else "value"
                    break
    files = positionals if pattern_given else positionals[1:]
    return _RgArguments(files=[*read_files, *files], reaches_hidden=reaches_hidden)


def _rg_policy(args: list[str]) -> ShellCommandPolicy:
    return ShellCommandPolicy(
        requires_approval=any(
            _matches_long_option(token, option)
            for token in _option_tokens(args)
            for option in ("--pre", "--hostname-bin")
        ),
        reads_recursively=_rg_arguments(args).reaches_hidden,
    )


def _git_policy(args: list[str]) -> ShellCommandPolicy:
    if not args or args[0] not in {"diff", "log", "status"}:
        return ShellCommandPolicy()
    subcommand = args[0]
    subcommand_args = args[1:]
    options = _option_tokens(subcommand_args)
    risky_options = {
        "--ext-diff", "--help", "--output", "--remerge-diff", "--show-signature", "--textconv",
    }
    requires_approval = any(
        any(_matches_long_option(token, option) for option in risky_options)
        for token in options
    )
    diff_merge_values = {
        value.casefold()
        for value in _long_option_values(subcommand_args, frozenset({"--diff-merges"}))
    }
    requires_approval = requires_approval or bool(diff_merge_values & {"r", "remerge"})
    option_paths = _long_option_values(subcommand_args, frozenset({"--pathspec-from-file"}))
    if subcommand in {"diff", "log"}:
        option_paths += _short_option_values(
            subcommand_args, frozenset({"O"}), preceding_value_options=frozenset()
        )
    return ShellCommandPolicy(
        requires_approval=requires_approval,
        inspect_positional_paths=(subcommand == "diff" and "--no-index" in options),
        inspect_git_repository=True,
        option_path_values=option_paths,
    )


_FALSE_GIT_CONFIG_VALUES = frozenset({"", "0", "false", "no", "off"})
_GIT_SUBCOMMAND_INDEX = 1
_WINDOWS_EXECUTABLE_SUFFIXES = (".exe", ".cmd", ".bat", ".com")


def _command_name(token: str) -> str:
    name = token.strip("\"'").replace("\\", "/").rsplit("/", 1)[-1].casefold()
    for suffix in _WINDOWS_EXECUTABLE_SUFFIXES:
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def git_config_paths(cwd: Path) -> tuple[Path, ...]:
    return git_config_location(cwd) or ()


def git_config_location(cwd: Path) -> tuple[Path, ...] | None:
    for directory in (cwd, *cwd.parents):
        marker = directory / ".git"
        if marker.is_dir():
            return marker / "config", marker / "config.worktree"
        if (
            (directory / "HEAD").is_file()
            and (directory / "config").is_file()
            and (directory / "objects").is_dir()
            and (directory / "refs").is_dir()
        ):
            return directory / "config", directory / "config.worktree"
        if not marker.is_file():
            continue
        try:
            marker_value = marker.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            return None
        prefix, separator, value = marker_value.partition(":")
        if not separator or prefix.casefold() != "gitdir":
            return None
        git_dir = Path(value.strip()).expanduser()
        if not git_dir.is_absolute():
            git_dir = directory / git_dir
        common_dir = git_dir
        common_dir_file = git_dir / "commondir"
        try:
            common_value = common_dir_file.read_text(encoding="utf-8").strip()
        except OSError:
            pass
        else:
            common_dir = Path(common_value)
            if not common_dir.is_absolute():
                common_dir = git_dir / common_dir
        return common_dir / "config", git_dir / "config.worktree"
    return ()


class GitConfigEntry(NamedTuple):
    section: str
    subsection: str
    key: str
    value: str


GIT_INCLUDE_SECTIONS = frozenset({"include", "includeif"})
_GIT_NAME_CHARS = re.compile(r"[A-Za-z0-9.-]+")
_GIT_KEY = re.compile(r"[A-Za-z][A-Za-z0-9-]*")


def read_git_config(path: Path) -> tuple[GitConfigEntry, ...] | None:
    try:
        data = path.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return ()
    except OSError:
        return None
    text = data.decode("utf-8", errors="replace").removeprefix("\ufeff")
    return _parse_git_config(text.replace("\r\n", "\n").replace("\r", "\n"))


def _parse_git_config(text: str) -> tuple[GitConfigEntry, ...] | None:
    entries: list[GitConfigEntry] = []
    section: tuple[str, str] | None = None
    index, end = 0, len(text)
    while index < end:
        char = text[index]
        if char in " \t\n":
            index += 1
        elif char in "#;":
            newline = text.find("\n", index)
            index = end if newline < 0 else newline
        elif char == "[":
            header = _git_config_header(text, index + 1)
            if header is None:
                return None
            name, subsection, index = header
            section = (name, subsection)
            entries.append(GitConfigEntry(name, subsection, "", ""))
        elif section is not None and (key := _GIT_KEY.match(text, index)):
            index = key.end()
            while index < end and text[index] in " \t":
                index += 1
            value = "true"
            if index < end and text[index] == "=":
                value, index = _git_config_value(text, index + 1)
            elif index < end and text[index] not in "\n#;":
                return None
            entries.append(GitConfigEntry(*section, key.group().casefold(), value))
        else:
            return None
    return tuple(entries)


def _git_config_header(text: str, index: int) -> tuple[str, str, int] | None:
    name_match = _GIT_NAME_CHARS.match(text, index)
    if name_match is None or not name_match.group():
        return None
    name, index = name_match.group(), name_match.end()
    if index < len(text) and text[index] == "]":
        section, _, dotted = name.partition(".")
        return section.casefold(), dotted.casefold(), index + 1
    while index < len(text) and text[index] in " \t":
        index += 1
    if index >= len(text) or text[index] != '"' or "." in name:
        return None
    index += 1
    subsection: list[str] = []
    while index < len(text) and text[index] not in '"\n':
        if text[index] == "\\" and index + 1 < len(text):
            index += 1
        subsection.append(text[index])
        index += 1
    if text[index : index + 2] != '"]':
        return None
    return name.casefold(), "".join(subsection), index + 2


def _git_config_value(text: str, index: int) -> tuple[str, int]:
    value: list[str] = []
    quoted = False
    kept = 0
    while index < len(text):
        char = text[index]
        if char == "\n" and not quoted:
            break
        if char == "\\" and index + 1 < len(text):
            index += 1
            if text[index] != "\n":
                value.append({"n": "\n", "t": "\t", "b": "\b"}.get(text[index], text[index]))
                kept = len(value)
        elif char == '"':
            quoted = not quoted
            kept = len(value)
        elif char in "#;" and not quoted:
            index = text.find("\n", index)
            index = len(text) if index < 0 else index
            break
        elif char in " \t" and not quoted:
            if value:
                value.append(char)
        else:
            value.append(char)
            kept = len(value)
        index += 1
    return "".join(value[:kept]), index


def _git_config_entries(cwd: Path) -> tuple[tuple[str, str, str], ...]:
    entries: list[tuple[str, str, str]] = []
    for config_path in git_config_paths(cwd):
        read = read_git_config(config_path)
        if read is None:
            entries.append(("include", "", ""))
            continue
        entries.extend((entry.section, entry.key, entry.value or "true") for entry in read)
    return tuple(entries)


def _git_value_is_active(value: str) -> bool:
    return value.casefold() not in _FALSE_GIT_CONFIG_VALUES


def git_repository_requires_approval(tokens: list[str], *, cwd: Path) -> bool:
    """Whether an otherwise-benign Git command can execute repo-owned config helpers."""
    policy = analyze_shell_command_policy(tokens)
    if not policy.inspect_git_repository or len(tokens) <= _GIT_SUBCOMMAND_INDEX:
        return False

    subcommand = tokens[_GIT_SUBCOMMAND_INDEX].casefold()
    entries = _git_config_entries(cwd)
    if any(
        section in GIT_INCLUDE_SECTIONS
        or (section == "core" and key == "pager" and _git_value_is_active(value))
        or (section == "core" and key == "sshcommand" and _git_value_is_active(value))
        or (section == "pager" and key == subcommand and _git_value_is_active(value))
        for section, key, value in entries
    ):
        return True

    if subcommand in {"diff", "status"}:
        if any(
            (section == "core" and key == "fsmonitor" and _git_value_is_active(value))
            or (
                section == "filter"
                and key in {"clean", "process"}
                and _git_value_is_active(value)
            )
            for section, key, value in entries
        ):
            return True

    if subcommand in {"diff", "log", "status"} and any(
        section == "diff"
        and key in {"command", "external", "textconv"}
        and _git_value_is_active(value)
        for section, key, value in entries
    ):
        return True

    if subcommand == "log":
        return any(
            (section == "merge" and key == "driver" and _git_value_is_active(value))
            or (section == "gpg" and key == "program" and _git_value_is_active(value))
            for section, key, value in entries
        )

    return False


def _uniq_policy(args: list[str]) -> ShellCommandPolicy:
    operand_count_with_output = 2
    positional_count = 0
    skip_next = False
    options_ended = False
    for token in args:
        if skip_next:
            skip_next = False
            continue
        if options_ended or positional_count:
            positional_count += 1
            continue
        if token == "--":
            options_ended = True
            continue
        if token.startswith("--"):
            option, separator, _value = token.partition("=")
            if not separator and option in {"--check-chars", "--skip-chars", "--skip-fields"}:
                skip_next = True
            continue
        is_legacy_plus_option = token.startswith("+") and token[1:].isdigit()
        if (token.startswith("-") and token != "-") or is_legacy_plus_option:
            for index, option in enumerate(token[1:]):
                if option in {"f", "s", "w"}:
                    if index + 2 == len(token):
                        skip_next = True
                    break
            continue
        positional_count += 1
    return ShellCommandPolicy(requires_approval=positional_count >= operand_count_with_output)


def _sed_policy(args: list[str]) -> ShellCommandPolicy:
    scripts = _sed_scripts(args)
    return ShellCommandPolicy(
        requires_approval=scripts is None
        or not all(_sed_script_stays_in_its_input(script) for script in scripts)
    )


def _sed_script_stays_in_its_input(script: str) -> bool:
    index: int | None = 0
    while index is not None and index < len(script):
        char = script[index]
        if char in " \t\n;{}":
            index += 1
        elif char == "#":
            index = _sed_line_end(script, index)
        else:
            address = _sed_skip_address(script, index)
            if address is None:
                return False
            index = address
            comma = _sed_skip_blanks(script, index)
            if comma < len(script) and script[comma] == ",":
                address = _sed_skip_address(script, _sed_skip_blanks(script, comma + 1))
                if address is None:
                    return False
                index = address
            while index < len(script) and script[index] in " \t!":
                index += 1
            index = _sed_skip_command(script, index)
    return index is not None


def _sed_skip_command(script: str, index: int) -> int | None:
    command = script[index : index + 1]
    end: int | None = None
    if command and command in "sy":
        delimiter = script[index + 1 : index + 2]
        closed = (
            _sed_skip_delimited(script, index + 1, delimiter, parts=2, regex=command == "s")
            if delimiter and delimiter not in "\\\n"
            else -1
        )
        if closed >= 0:
            end = _sed_command_end(script, closed) if command == "s" else closed
            if _SED_FILE_FLAGS & set(script[closed:end]):
                end = None
    elif command and command in _SED_LINE_COMMANDS:
        end = _sed_line_end(script, index)
    elif command and command in _SED_LABEL_COMMANDS:
        end = _sed_skip_blanks(script, index + 1)
        while end < len(script) and script[end] not in " \t;\n}":
            end += 1
    elif command and command in _SED_NUMBER_COMMANDS:
        end = _sed_skip_blanks(script, index + 1)
        while end < len(script) and script[end].isdigit():
            end += 1
    elif command and command in _SED_PLAIN_COMMANDS:
        end = index + 1
    return end


def _sed_skip_blanks(script: str, index: int) -> int:
    while index < len(script) and script[index] in " \t":
        index += 1
    return index


def _sed_skip_address(script: str, index: int) -> int | None:
    if index >= len(script):
        return index
    char = script[index]
    if char.isdigit() or char in "+~":
        index += 1
        while index < len(script) and (script[index].isdigit() or script[index] == "~"):
            index += 1
        return index
    if char == "$":
        return index + 1
    if char == "/":
        end = _sed_skip_delimited(script, index, "/", parts=1, regex=True)
    elif char == "\\" and index + 1 < len(script):
        end = _sed_skip_delimited(script, index + 1, script[index + 1], parts=1, regex=True)
    else:
        return index
    if end < 0:
        return None if end == _SED_AMBIGUOUS else len(script)
    while end < len(script) and script[end] in "IM":
        end += 1
    return end


def _sed_skip_delimited(
    script: str, index: int, delimiter: str, *, parts: int, regex: bool = False
) -> int:
    index += 1
    for part in range(parts):
        while index < len(script) and script[index] != delimiter:
            if regex and part == 0 and script[index] == "[":
                closed = _sed_bracket_end(script, index, delimiter)
                if closed is None:
                    return _SED_AMBIGUOUS
                index = closed
                continue
            index += 2 if script[index] == "\\" else 1
        if index >= len(script):
            return -1
        index += 1
    return index


def _sed_bracket_end(script: str, index: int, delimiter: str) -> int | None:
    index += 1
    if script[index : index + 1] == "^":
        index += 1
    if script[index : index + 1] == "]":
        index += 1
    while index < len(script):
        char = script[index]
        if char == delimiter:
            return None
        if char == "[" and script[index + 1 : index + 2] in {":", ".", "="}:
            close = script.find(script[index + 1] + "]", index + 2)
            if close < 0:
                return None
            index = close + 2
            continue
        if char == "]":
            return index + 1
        index += 1
    return None


def _sed_command_end(script: str, index: int) -> int:
    while index < len(script) and script[index] not in ";\n}":
        index += 1
    return index


def _sed_line_end(script: str, index: int) -> int:
    end = script.find("\n", index)
    return len(script) if end < 0 else end


def _sed_scripts(tokens: list[str]) -> list[str] | None:
    parsed = _sed_arguments(tokens)
    return None if parsed is None else parsed[0]


def _sed_arguments(tokens: list[str]) -> tuple[list[str], list[str]] | None:
    scripts: list[str] = []
    operands: list[str] = []
    pending: _SedOption | None = None
    options_ended = False
    for token in tokens:
        if pending is not None:
            if pending.takes_script:
                scripts.append(token)
            pending = None
        elif options_ended or not token.startswith("-") or token == "-":
            operands.append(token)
        elif token == "--":
            options_ended = True
        else:
            option = _sed_option(token)
            if option.in_place or option.from_file:
                return None
            if option.takes_script and option.attached is not None:
                scripts.append(option.attached)
            elif option.takes_value and option.attached is None:
                pending = option
    if scripts:
        return scripts, operands
    return operands[:1], operands[1:]


class _SedOption(NamedTuple):
    in_place: bool = False
    from_file: bool = False
    takes_script: bool = False
    takes_value: bool = False
    attached: str | None = None


def _sed_option(token: str) -> _SedOption:
    if token.startswith("--"):
        return _sed_long_option(token)
    for offset, letter in enumerate(token[1:], start=1):
        if letter in _SED_IN_PLACE_SHORT or letter == "l":
            return _SedOption(in_place=True)
        if letter in _SED_VALUE_OPTIONS:
            return _SedOption(
                from_file=letter == "f",
                takes_script=letter in _SED_SCRIPT_OPTIONS,
                takes_value=True,
                attached=token[offset + 1 :] or None,
            )
    return _SedOption()


def _sed_long_option(token: str) -> _SedOption:
    name, separator, value = token.partition("=")
    if name == "--":
        return _SedOption()
    if "--in-place".startswith(name):
        return _SedOption(in_place=True)
    from_file = "--file".startswith(name)
    script = from_file or "--expression".startswith(name)
    if script or "--line-length".startswith(name):
        return _SedOption(
            from_file=from_file,
            takes_script=script,
            takes_value=True,
            attached=value if separator else None,
        )
    return _SedOption()


_JQ_TWO_VALUE_OPTIONS = frozenset({"--arg", "--argjson", "--slurpfile", "--rawfile"})
_JQ_FILE_OPTIONS = frozenset({"--slurpfile", "--rawfile"})
_JQ_POSITIONAL_ARGS = frozenset({"--args", "--jsonargs"})
_JQ_REACHES = re.compile(r"\b(?:env|import|include)\b|\$ENV\b")
_JQ_PROGRAM_FILE_OPTIONS = frozenset({"--from-file", "--run-tests"})
_JQ_LONG_OPTIONS = (
    _JQ_TWO_VALUE_OPTIONS
    | _JQ_POSITIONAL_ARGS
    | _JQ_PROGRAM_FILE_OPTIONS
    | frozenset({
        "--indent", "--null-input", "--raw-input", "--slurp", "--compact-output",
        "--tab", "--color-output", "--monochrome-output", "--ascii-output",
        "--unbuffered", "--sort-keys", "--raw-output", "--raw-output0",
        "--join-output", "--exit-status", "--seq", "--stream", "--stream-errors",
    })
)
_JQ_SHORT_OPTIONS = frozenset("nRscCMaSrjef")


class _JqOperands(NamedTuple):
    option_paths: tuple[str, ...]
    files: tuple[str, ...]
    program: str | None


def _jq_policy(args: list[str]) -> ShellCommandPolicy:
    operands = _jq_operands(args)
    program = operands.program
    return ShellCommandPolicy(
        requires_approval=program is None
        or bool(_JQ_REACHES.search(program))
        or _jq_has_an_unknown_option(args),
        option_path_values=operands.option_paths,
    )


def _jq_has_an_unknown_option(args: list[str]) -> bool:
    for token in args:
        if token == "--":
            return False
        if token.startswith("--"):
            option, has_value, _ = token.partition("=")
            if option not in _JQ_LONG_OPTIONS or (has_value and option in _JQ_TWO_VALUE_OPTIONS):
                return True
        elif token.startswith("-") and token != "-":
            if not set(token[1:].partition("L")[0]) <= _JQ_SHORT_OPTIONS:
                return True
    return False


def _jq_operands(args: list[str]) -> _JqOperands:
    option_paths: list[str] = []
    files: list[str] = []
    program: str | None = None
    program_from_file = positional_args = options_ended = False
    index = 0
    while index < len(args):
        token = args[index]
        option, has_value, attached = token.partition("=")
        if options_ended or not token.startswith("-") or token == "-":
            if program is None and not program_from_file:
                program = token
            elif not positional_args:
                files.append(token)
        elif token == "--":
            options_ended = True
        elif option in _JQ_TWO_VALUE_OPTIONS and not has_value:
            if option in _JQ_FILE_OPTIONS and index + 2 < len(args):
                option_paths.append(args[index + 2])
            index += 2
        elif option in _JQ_PROGRAM_FILE_OPTIONS or option == "--indent":
            value = attached if has_value else (args[index + 1] if index + 1 < len(args) else None)
            index += 0 if has_value else 1
            if option in _JQ_PROGRAM_FILE_OPTIONS:
                program_from_file = True
                if value is not None:
                    option_paths.append(value)
        elif option in _JQ_POSITIONAL_ARGS:
            positional_args = True
        elif not token.startswith("--"):
            index = _jq_short_options(args, index, option_paths)
            program_from_file = program_from_file or "f" in token.partition("L")[0]
        index += 1
    return _JqOperands(tuple(option_paths), tuple(files), None if program_from_file else program)


def _jq_short_options(args: list[str], index: int, option_paths: list[str]) -> int:
    token = args[index]
    library = token.find("L")
    program = token.find("f")
    if library > 0 and library + 1 < len(token):
        option_paths.append(token[library + 1 :])
        return index
    if 0 < program < len(token) - 1 and (library < 0 or program < library):
        option_paths.append(token[program + 1 :])
        return index
    if program > 0 or library > 0:
        if index + 1 < len(args):
            option_paths.append(args[index + 1])
        return index + 1
    return index


_COMMAND_POLICIES = {
    "date": _date_policy,
    "diff": _diff_policy,
    "du": _du_policy,
    "file": _file_policy,
    "find": _find_policy,
    "git": _git_policy,
    "grep": _grep_policy,
    "jq": _jq_policy,
    "less": _less_policy,
    "md5sum": _checksum_policy,
    "more": _less_policy,
    "rg": _rg_policy,
    "sed": _sed_policy,
    "sha1sum": _checksum_policy,
    "sha256sum": _checksum_policy,
    "shasum": _checksum_policy,
    "sort": _sort_policy,
    "tree": _tree_policy,
    "uniq": _uniq_policy,
    "wc": _files0_from_policy,
}


def analyze_shell_command_policy(tokens: list[str]) -> ShellCommandPolicy:
    """Describe option semantics that are unsafe to infer from token shape alone."""
    if not tokens:
        return ShellCommandPolicy()
    command = _command_name(tokens[0])
    policy = _COMMAND_POLICIES.get(command)
    return policy(tokens[1:]) if policy else ShellCommandPolicy()


_OPTION_GATED_COMMANDS = frozenset({
    "date", "du", "file", "find", "git", "jq", "less", "md5sum", "more",
    "rg", "sed", "sha1sum", "sha256sum", "shasum", "sort", "tree", "uniq", "wc",
})

_GIT_GREP_RUNNING = re.compile(r"-[^-]*O.*")
_GIT_GREP_SAFE_LONG = (
    "--cached", "--no-index", "--untracked", "--no-exclude-standard",
    "--exclude-standard", "--recurse-submodules", "--text", "--ignore-case",
    "--max-depth", "--recursive", "--no-recursive", "--word-regexp",
    "--invert-match", "--full-name", "--extended-regexp", "--basic-regexp",
    "--perl-regexp", "--fixed-strings", "--line-number", "--column",
    "--files-with-matches", "--name-only", "--files-without-match", "--null",
    "--only-matching", "--count", "--color", "--no-color", "--break",
    "--heading", "--show-function", "--context", "--after-context",
    "--before-context", "--function-context", "--threads", "--and", "--or",
    "--not", "--all-match", "--quiet", "--max-count", "--regexp",
)
_GIT_GREP_RUNNING_LONG = ("--open-files-in-pager", "--textconv")


def _git_directories(tokens: list[str]) -> tuple[list[str], list[str]] | None:
    directories: list[str] = []
    index = 1
    while tokens[index : index + 1] == ["-C"]:
        if index + 1 >= len(tokens) or tokens[index + 1].startswith("-"):
            return None
        directories.append(tokens[index + 1])
        index += 2
    return directories, tokens[index:]


def _git_grep_runs_program(arg: str) -> bool:
    if _GIT_GREP_RUNNING.fullmatch(arg):
        return True
    if not arg.startswith("--") or arg == "--":
        return False
    return any(_matches_long_option(arg, o) for o in _GIT_GREP_RUNNING_LONG) or not any(
        _matches_long_option(arg, o) for o in _GIT_GREP_SAFE_LONG
    )


def _git_reads_only(args: list[str]) -> bool:
    if not args:
        return False
    subcommand, rest = args[0], args[1:]
    match subcommand:
        case "status" | "diff" | "log":
            return not _git_policy([subcommand, *rest]).requires_approval
        case "show":
            return not _git_policy(["log", *rest]).requires_approval
        case "grep":
            return not any(map(_git_grep_runs_program, rest))
    return False


def git_reads_only(tokens: list[str]) -> bool:
    split = _git_directories(tokens)
    return split is not None and _git_reads_only(split[1])


def reads_only(tokens: list[str]) -> bool:
    """Return True iff the command only reads files without side-effecting options."""
    if tokens and _command_name(tokens[0]) == "git":
        return git_reads_only(tokens)
    return (
        bool(tokens)
        and _command_name(tokens[0]) in ONLY_READING_COMMANDS_POSIX
        and not analyze_shell_command_policy(tokens).requires_approval
    )


def is_read_only_command(tokens: list[str]) -> bool:
    """Convenience alias for :func:`reads_only`."""
    return reads_only(tokens)


def has_option_guardrails(tokens: list[str]) -> bool:
    return bool(tokens) and _command_name(tokens[0]) in _OPTION_GATED_COMMANDS


def _parsed_file_operands(command: str, args: list[str]) -> list[str] | None:
    match command:
        case "jq":
            return list(_jq_operands(args).files)
        case "rg":
            return _rg_arguments(args).files
        case "sed":
            parsed = _sed_arguments(args)
            return None if parsed is None else parsed[1]
    return None


def path_candidates(
    tokens: list[str],
    *,
    inspect_positional_paths: bool,
    grep_pattern_may_be_omitted: bool = False,
) -> tuple[str, ...]:
    """Return operands and known option values that may name filesystem paths."""
    if not tokens:
        return ()

    policy = analyze_shell_command_policy(tokens)
    candidates = list(policy.option_path_values)
    if not (inspect_positional_paths or policy.inspect_positional_paths):
        return tuple(candidates)

    command = _command_name(tokens[0])
    parsed = _parsed_file_operands(command, tokens[1:])
    if parsed is not None:
        return (*candidates, *parsed)
    if command == "grep":
        return (
            *candidates,
            *_grep_positional_paths(
                tokens[1:], pattern_may_be_omitted=grep_pattern_may_be_omitted
            ),
        )

    options_ended = False
    for token in tokens[1:]:
        if token == "--":
            options_ended = True
            continue
        if not options_ended and token.startswith("-"):
            continue
        if command == "chmod" and token.startswith("+"):
            continue
        candidates.append(token)
    return tuple(candidates)
