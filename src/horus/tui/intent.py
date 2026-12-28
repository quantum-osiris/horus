# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Deterministic split between "change my code" and "talk to me" for console chat.

A change request runs through the engineering procedure (edit, check, repair). Anything
unclear stays ordinary chat, which keeps the conversation history. A leading ``?`` forces chat.
"""

from __future__ import annotations

import re

_VERBS = (
    "add|apply|build|bump|change|clean up|convert|correct|create|debug|delete|drop|extract|fix|"
    "handle|implement|improve|make|migrate|move|optimi[sz]e|patch|port|refactor|remove|rename|"
    "repair|replace|rewrite|simplify|split|support|update|upgrade|wire|write"
)
_LEAD = r"(?:(?:ok(?:ay)?|now|also|then|and|so)[,\s]+)*(?:(?:please|pls|can you|could you|would you|will you|go ahead and|let's|lets|i need you to|i want you to)[,\s]+)*"
_IMPERATIVE = re.compile(rf"^{_LEAD}(?:{_VERBS})\b", re.I)
_QUESTION = re.compile(r"^(?:what|why|how|when|where|who|which|is|are|was|were|does|do|did|should|explain|show|list|tell|describe|summari[sz]e)\b", re.I)
_POLITE = re.compile(rf"^(?:can|could|would|will) you[,\s]+(?:please\s+)?(?:{_VERBS})\b", re.I)
# "load_config should ...", "`parse()` should ...", "cli.py must ..."
_SPEC = re.compile(r"(?:\b\w+_\w+|\w+\(\)|`[^`]+`|\b[\w/]+\.\w{1,4})\s+(?:should|must|needs to)\b")
# Talking about prose, not the repository.
_NOT_CODE = re.compile(r"^\W*(?:\w+\s+){0,3}?(?:make|write)\s+(?:me\s+)?(?:a\s+|an\s+)?(?:summary|list|plan|joke|poem|story|email|explanation|recommendation)\b", re.I)


def is_coding_request(text: str) -> bool:
    body = str(text or "").strip()
    if not body or body.startswith("?"):
        return False
    if _POLITE.match(body):
        return True
    if _QUESTION.match(body) or _NOT_CODE.match(body):
        return False
    sentences = [s.strip() for s in re.split(r"(?<=[.!?:;])\s+|\n+", body) if s.strip()]
    if len(body.split()) < 3:
        return False  # "fix it" needs the conversation, which only chat has
    if any(_IMPERATIVE.match(s) and not s.endswith("?") for s in sentences):
        return True
    return bool(_SPEC.search(body)) and not body.endswith("?")


# "Do not change any files", "don't modify anything", "without editing the code", "make no changes".
# Only a whole-request prohibition counts: "except stock.py", "any other files", "in tests/",
# "anything else" or "to the API" limit part of a change, and leave the request able to edit.
_NEG = r"(?:do\s+not|don['\u2019]?t|never|without)"
_PARTIAL = r"(?!\s*,?\s*(?:other|outside|except|besides|beyond|unrelated|else|in|under|within|but|apart|to|from|of|that|which)\b)"
_NO_CHANGES = (
    re.compile(
        rf"\b{_NEG}\s+(?:chang|modif|edit|touch|writ|alter|updat|delet)\w*\s+"
        r"(?:(?:any|the|a|my|your|these|those|this)\s+)?"
        rf"(?:files?|code(?:base)?|anything|repo(?:sitory)?|source(?:\s+code)?|workspace|working\s+tree)\b{_PARTIAL}",
        re.I,
    ),
    re.compile(rf"\b{_NEG}\s+mak(?:e|ing)\s+any\s+(?:file\s+)?(?:changes|edits|modifications)\b{_PARTIAL}", re.I),
    re.compile(rf"\bmak(?:e|ing)\s+no\s+(?:file\s+)?(?:changes|edits|modifications)\b{_PARTIAL}", re.I),
)


def forbids_changes(text: str) -> bool:
    """True when the operator says this request must not change any files.

    Restriction only: a match makes the request read-only; nothing here can allow more."""
    body = str(text or "")
    return any(p.search(body) for p in _NO_CHANGES)


# "Why did this build fail?", "Find where this function is called.", "Show me what changed since the
# last verified build." A question or a request for information cannot need an edit, so it runs
# read-only; "can you fix it?", "explain it and then rename it" or "show the diff and apply it" ask for
# a change and keep the request able to edit. Restriction only, like `forbids_changes`.
_INFO_START = re.compile(
    r"^(?:what|why|how|when|where|who|whose|which|explain|show|list|tell|describe|summari[sz]e|find|search|"
    r"look|answer|reply|respond|keep\s+it|be\s+(?:brief|concise|short))\b",
    re.I,
)
_ASKS_FOR_CHANGE = re.compile(
    rf"\b(?:(?:can|could|would|will)\s+you|please|and(?:\s+then)?|then|go\s+ahead\s+and)\s+(?:please\s+)?(?:{_VERBS})\b",
    re.I,
)


# "Why does test_parse fail?", "Do the tests pass?", "What broke CI?": running tests can answer these.
# "What does this repository contain?" cannot (seen live: a local model ran the whole suite twice).
_ABOUT_TESTS = re.compile(
    r"\b(?:tests?|testing|pytest|unittest|fail(?:s|ed|ing|ure|ures)?|pass(?:es|ed|ing)?|errors?|"
    r"exceptions?|tracebacks?|crash(?:es|ed|ing)?|broke|broken|breaks?|regressions?|ci|build)\b|test_\w+",
    re.I,
)


def asks_about_tests(text: str) -> bool:
    """True when running tests can help answer the request (a question about tests or a failure)."""
    return bool(_ABOUT_TESTS.search(str(text or "")))


def only_asks(text: str) -> bool:
    """True when every sentence asks a question or for information and none asks for a change."""
    body = str(text or "").strip()
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", body) if s.strip()]
    if not sentences:
        return False
    for sentence in sentences:
        if _ASKS_FOR_CHANGE.search(sentence) or _IMPERATIVE.match(sentence):
            return False
        if not (sentence.endswith("?") or _INFO_START.match(sentence)):
            return False
    return True


_MUTATING_CODE_VERBS = (
    "apply|bump|change|clean up|convert|correct|debug|delete|drop|edit|extract|fix|"
    "handle|implement|install|migrate|modify|move|optimi[sz]e|patch|port|refactor|remove|rename|"
    "repair|replace|rewrite|simplify|split|touch|update|upgrade|wire"
)
_EXPLICIT_MUTATION = re.compile(
    rf"\b(?:{_MUTATING_CODE_VERBS})\b"
    r"|\b(?:write|create|add)\s+(?:a\s+|an\s+|the\s+|new\s+)?(?:`[^`]+\.\w+`|[\w./-]+\.[A-Za-z0-9]{1,6})\b",
    re.I,
)
_PLANNING_PHRASE = re.compile(
    r"\b(?:develop|build|gain|get)\s+(?:a\s+|an\s+|the\s+)?(?:deep\s+|thorough\s+)?understanding\b"
    r"|\b(?:develop|generate|create|draft|write|make|produce|propose|prepare|outline|formulate)\s+"
    r"(?:a\s+|an\s+|the\s+)?(?:[\w-]+\s+){0,2}?"
    r"(?:sprint\s+plan|roadmap|implementation\s+plan|architecture\s+plan|engineering\s+plan|project\s+plan|backlog|plan|audit|assessment)\b"
    r"|^(?:plan|audit|inspect|survey|review|analy[sz]e|assess|understand|explore)\s+"
    r"(?:the\s+|this\s+|tracked\s+|current\s+)?(?:code(?:base)?|repo(?:sitory)?|workspace|project|source(?:\s+files?)?|architecture|files?)\b",
    re.I,
)


def is_planning_request(text: str) -> bool:
    """True when the request asks for codebase understanding, audit, or a plan without code mutations."""
    body = str(text or "").strip()
    if not body:
        return False
    cleaned = body
    for pat in _NO_CHANGES:
        cleaned = pat.sub("", cleaned)
    if _EXPLICIT_MUTATION.search(cleaned):
        return False
    return bool(_PLANNING_PHRASE.search(body))


# Only complete console questions qualify. A filename, a second instruction or
# a project-specific question must still follow normal authorization and routing.
_INTRO = r"(?:(?:ok|okay|alright|hey|hi|hello|please|horus)\b[\s,.!?:-]+){0,3}"
_CAPABILITIES = re.compile(
    _INTRO + r"(?:what can (?:you|horus) do(?: for me)?|how can you help(?: me)?|"
    r"what are your capabilities|who are you)(?:[, ]+horus)?[\s.!?]*", re.I,
)
_BANNER = re.compile(
    _INTRO + r"(?:(?:can you |could you )?(?:create|make|draw|generate|show|print|design) (?:me )?)?"
    r"(?:(?:a|an|the) )?(?:(?:enhanced|new|better) )?"
    r"(?:horus (?:ascii(?: art)? )?banner|(?:ascii(?: art)? )?banner for horus|ascii art for horus)[\s.!?]*",
    re.I,
)


def console_intent(text: str) -> str:
    """Recognize built-in help, printable branding or a pasted HORUS startup card."""
    body = text.strip()
    if len(body) <= 256:
        line = " ".join(body.removeprefix("?").split())
        if _CAPABILITIES.fullmatch(line):
            return "capabilities"
        if _BANNER.fullmatch(line):
            return "banner"
    # A copied status card is evidence about another session. Never expand
    # its @files hint, replay shortcuts or assume its model is installed here.
    if len(body) <= 8192 and body.lstrip("❯ ").startswith("╭─") and "H O R U S" in body.split("\n", 1)[0]:
        frame, bottom, tail = body.partition("╯")
        if (bottom and "Independent Agentic Workforce" in frame and "│ repo" in frame
                and "│ model" in frame and "│ engine" in frame
                and all(s.strip() in ("", "❯") or s.strip().startswith(
                    ("ℹ ", "─ ", "/ commands ·", "[Stopped without a final answer:", "✖ ERROR  [NO_ANSWER]")
                ) for s in tail.splitlines())):
            return "startup"
    return ""
