#!/usr/bin/env python3
"""check-skill.py - validate this skill before it is synced or published.

Applies the OSIRIS bootstrap rules (verify_skill_schema, verify_reference_doc
and the UTF-8/LF checks of verify_installation in
osiris-cli/scripts/bootstrap_osiris_agents.py), YAML-safety checks for strict
skill loaders, this skill's knowledge-base rules (references/INDEX.md registry,
note metadata, tags, links) and a credential scan.

Read-only: it opens files under the skill folder and nothing else. No network,
no subprocess, no writes.

  python3 -I scripts/check-skill.py         check the folder above this script
  python3 -I scripts/check-skill.py DIR     check another skill folder

Exit 0 when there are no errors (warnings are allowed), 1 on any error,
2 on a usage error.
"""
from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path

# Copied from bootstrap_osiris_agents.py so both validators agree.
SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n(.+)$", re.DOTALL)
REF_LINK_RE = re.compile(r"references/[a-zA-Z0-9_.-]+\.md")
DASHES = ("\u2014", "\u2013")

# Credential shapes. Placeholders such as sb_secret_* do not match.
SECRET_RE = re.compile(
    r"sbp_[A-Za-z0-9]{20,}|sb_(?:secret|publishable)_[A-Za-z0-9_-]{16,}"
    r"|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"
    r"|\bsk-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{30,}|tskey-[a-z]+-[A-Za-z0-9-]{10,}"
    r"|vcp_[A-Za-z0-9]{20,}|hf_[A-Za-z0-9]{30,}|eyJ[A-Za-z0-9_-]{15,}\.eyJ"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY"
)

# Knowledge-base rules (see references/INDEX.md).
META_KEYS = ("id", "updated", "volatility", "tags", "related", "sources", "summary")
VOLATILITY = ("high", "medium", "low")
ID_RE = re.compile(r"^(\d{8})-([a-z0-9]+(?:-[a-z0-9]+)*)$")
REGISTRY_RE = re.compile(r"^- `([^`]+)` -- \[([^\]]+)\]\(([A-Za-z0-9_.-]+\.md)\) -- (.+)$")
NOTE_LINK_RE = re.compile(r"\]\(([A-Za-z0-9_.-]+\.md)(?:#[^)]*)?\)")
BACKTICKED_RE = re.compile(r"`([^`]+)`")
STALE_DAYS = 14
SKILL_LINE_TARGET = 300
YAML_LEADING = tuple(">|[]{}&*!%@`'\"#,?-:")


class Report:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []

    def error(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)


def skill_files(root: Path, rep: Report) -> list[str]:
    """SKILL.md, references/*.md and scripts/*.sh|*.ps1|*.py; note anything else."""
    wanted: list[str] = []
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = path.relative_to(root).as_posix()
        parts = rel.split("/")
        if rel == "SKILL.md":
            wanted.append(rel)
        elif len(parts) == 2 and parts[0] == "references" and rel.endswith(".md"):
            wanted.append(rel)
        elif len(parts) == 2 and parts[0] == "scripts" and path.suffix in (".sh", ".ps1", ".py"):
            wanted.append(rel)
        elif parts[0] in (".git", "__pycache__") or "__pycache__" in parts:
            continue
        else:
            rep.warn(f"{rel}: outside the allowlist; it is not synced")
    return wanted


def read_text(root: Path, rel: str, rep: Report) -> str | None:
    raw = (root / rel).read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        rep.error(f"{rel}: starts with a UTF-8 BOM")
    if b"\r" in raw:
        rep.error(f"{rel}: CR byte (0x0D) found; use LF line endings")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        rep.error(f"{rel}: invalid UTF-8 ({exc})")
        return None
    if not text.endswith("\n"):
        rep.error(f"{rel}: missing trailing LF")
    if any(d in text for d in DASHES):
        rep.error(f"{rel}: contains an em or en dash (U+2014/U+2013)")
    if not text.isascii():
        line = next(i for i, ln in enumerate(text.splitlines(), 1) if not ln.isascii())
        if rel.endswith(".ps1"):
            rep.error(f"{rel}:{line}: non-ASCII text; Windows PowerShell 5.1 reads a BOM-less script as ANSI")
        else:
            rep.warn(f"{rel}:{line}: non-ASCII text")
    match = SECRET_RE.search(text)
    if match:
        line = text.count("\n", 0, match.start()) + 1
        rep.error(f"{rel}:{line}: looks like a credential; remove it (value not shown)")
    # Errors above are already recorded; keep the text so later checks still run.
    return text


def check_skill_md(root: Path, text: str, rep: Report) -> tuple[str, list[str]]:
    """verify_skill_schema plus YAML-safety for strict loaders. Returns (body, refs)."""
    match = FRONTMATTER_RE.match(text)
    if not match:
        rep.error("SKILL.md: invalid or missing YAML frontmatter block")
        return "", []
    fm_text, body = match.group(1), match.group(2)
    meta: dict[str, str] = {}
    for line in fm_text.splitlines():
        if ":" not in line:
            rep.error(f"SKILL.md: multi-line or malformed frontmatter line: {line!r}")
            continue
        key, value = line.split(":", 1)
        meta[key.strip()] = value.strip()
    if set(meta) != {"name", "description"}:
        rep.error(f"SKILL.md: frontmatter keys {sorted(meta)} != ['description', 'name']")
        return body, []
    name, desc = meta["name"], meta["description"]
    if not SKILL_NAME_RE.match(name) or len(name) > 64:
        rep.error(f"SKILL.md: invalid skill name {name!r}")
    if name != root.name:
        rep.error(f"SKILL.md: name {name!r} != directory {root.name!r}")
    if not 20 <= len(desc) <= 1024:
        rep.error(f"SKILL.md: description length {len(desc)} outside 20..1024")
    if "use when" not in desc.lower():
        rep.error("SKILL.md: description missing explicit 'Use when' trigger")
    if desc.startswith(YAML_LEADING):
        rep.error("SKILL.md: description starts with a YAML indicator character; strict loaders reject it")
    if ": " in desc or " #" in desc or desc.endswith(":"):
        rep.error("SKILL.md: description contains ': ' or ' #'; a strict YAML loader would misread it")
    body_lines = body.splitlines()
    if not body.strip() or len(body_lines) > 500:
        rep.error(f"SKILL.md: body line count {len(body_lines)} outside 1..500")
    total = text.count("\n")
    if total >= SKILL_LINE_TARGET:
        rep.warn(f"SKILL.md: {total} lines (target is under {SKILL_LINE_TARGET}); move facts into references/")
    refs = sorted(set(REF_LINK_RE.findall(body)))
    for rel_ref in refs:
        if not (root / rel_ref).is_file():
            rep.error(f"SKILL.md: missing referenced companion file {rel_ref}")
    return body, refs


def check_reference_doc(rel: str, text: str, rep: Report) -> None:
    """verify_reference_doc."""
    lines = text.splitlines()
    if not lines or not lines[0].startswith("# "):
        rep.error(f"{rel}: must start with a top-level '# ' Markdown heading")
    if not 10 <= len(lines) <= 500:
        rep.error(f"{rel}: reference doc line count {len(lines)} outside 10..500")


def parse_index(text: str, rep: Report) -> tuple[set[str], list[tuple[str, str, str, str, str]]]:
    """Return (controlled tags, registry rows of (volatility, id, title, file, summary))."""
    tags: set[str] = set()
    rows: list[tuple[str, str, str, str, str]] = []
    section = ""
    volatility = ""
    for n, line in enumerate(text.splitlines(), 1):
        if line.startswith("## "):
            section = line[3:].strip()
            volatility = ""
            continue
        if section == "Controlled tags":
            tags.update(BACKTICKED_RE.findall(line))
        elif section == "Registry":
            if line.startswith("### "):
                words = line[4:].split()
                volatility = words[1].rstrip(":") if len(words) > 1 and words[0] == "Volatility" else ""
                if volatility not in VOLATILITY:
                    rep.error(f"references/INDEX.md:{n}: registry heading must start '### Volatility high|medium|low'")
            elif line.startswith("- "):
                m = REGISTRY_RE.match(line)
                if not m:
                    rep.error(f"references/INDEX.md:{n}: malformed registry line (want: - `id` -- [Title](file.md) -- summary)")
                    continue
                rows.append((volatility, m.group(1), m.group(2), m.group(3), m.group(4).strip()))
    if not tags:
        rep.error("references/INDEX.md: no '## Controlled tags' section with backticked tags")
    if not rows:
        rep.error("references/INDEX.md: no '## Registry' entries")
    return tags, rows


def parse_note_meta(rel: str, text: str, rep: Report) -> dict[str, str]:
    lines = text.splitlines()
    meta: dict[str, str] = {}
    if len(lines) < 2 + len(META_KEYS) or lines[1] != "":
        rep.error(f"{rel}: expected the H1, one blank line, then the metadata block")
        return meta
    for offset, key in enumerate(META_KEYS):
        line = lines[2 + offset]
        prefix = f"- {key}: "
        if not line.startswith(prefix) or not line[len(prefix):].strip():
            rep.error(f"{rel}:{3 + offset}: expected '{prefix}<value>' (metadata order: {', '.join(META_KEYS)})")
            return {}
        meta[key] = line[len(prefix):].strip()
    after = 2 + len(META_KEYS)
    if after < len(lines) and lines[after] != "":
        rep.error(f"{rel}:{after + 1}: metadata block must end with a blank line")
    return meta


def check_knowledge_base(root: Path, texts: dict[str, str], skill_refs: list[str], rep: Report) -> int:
    index_rel = "references/INDEX.md"
    notes = sorted(r for r in texts if r.startswith("references/") and r != index_rel)
    if not notes:
        return 0
    if index_rel not in texts:
        rep.error(f"{index_rel}: missing; every knowledge-base note must be registered there")
        return 0
    if index_rel not in skill_refs:
        rep.error(f"SKILL.md: does not mention {index_rel}, so agents cannot find the knowledge base")
    tags, rows = parse_index(texts[index_rel], rep)

    registry: dict[str, tuple[str, str, str, str]] = {}
    files_seen: dict[str, str] = {}
    for volatility, note_id, title, fname, summary in rows:
        rel = f"references/{fname}"
        if note_id in registry:
            rep.error(f"{index_rel}: id {note_id} registered twice")
        if rel in files_seen:
            rep.error(f"{index_rel}: {fname} registered twice")
        if rel not in texts:
            rep.error(f"{index_rel}: {note_id} points to {fname}, which does not exist")
        registry[note_id] = (volatility, title, rel, summary)
        files_seen[rel] = note_id
    for rel in notes:
        if rel not in files_seen:
            rep.error(f"{rel}: not registered in {index_rel}")
    for rel_ref in skill_refs:
        if rel_ref != index_rel and rel_ref in texts and rel_ref not in files_seen:
            rep.error(f"SKILL.md: routes to {rel_ref}, which is not registered in {index_rel}")

    ids = set(registry)
    today = dt.date.today()
    for rel in notes:
        text = texts[rel]
        meta = parse_note_meta(rel, text, rep)
        if not meta:
            continue
        note_id = meta["id"].strip("`")
        m = ID_RE.match(note_id)
        stem = Path(rel).stem
        if not m:
            rep.error(f"{rel}: id {note_id!r} is not YYYYMMDD-slug")
        else:
            try:
                dt.datetime.strptime(m.group(1), "%Y%m%d")
            except ValueError:
                rep.error(f"{rel}: id {note_id!r} does not start with a real date")
            if m.group(2) != stem:
                rep.error(f"{rel}: id slug {m.group(2)!r} != file name {stem!r}")
        if files_seen.get(rel) not in (None, note_id):
            rep.error(f"{rel}: id {note_id} != registry id {files_seen[rel]}")
        reg = registry.get(note_id)
        title = text.splitlines()[0][2:].strip()
        if reg:
            if reg[1] != title:
                rep.error(f"{rel}: H1 {title!r} != registry title {reg[1]!r}")
            if reg[3] != meta["summary"]:
                rep.error(f"{rel}: summary differs from its registry line")
            if reg[0] != meta["volatility"]:
                rep.error(f"{rel}: volatility {meta['volatility']} but registered under {reg[0] or 'no heading'}")
        try:
            updated = dt.date.fromisoformat(meta["updated"])
        except ValueError:
            rep.error(f"{rel}: updated {meta['updated']!r} is not YYYY-MM-DD")
            updated = None
        if updated and updated > today + dt.timedelta(days=1):
            rep.warn(f"{rel}: updated {updated} is in the future")
        if meta["volatility"] not in VOLATILITY:
            rep.error(f"{rel}: volatility must be one of {', '.join(VOLATILITY)}")
        elif meta["volatility"] == "high" and updated and (today - updated).days > STALE_DAYS:
            rep.warn(f"{rel}: high-volatility note last updated {updated}; capture the state again and update it")
        note_tags = BACKTICKED_RE.findall(meta["tags"])
        if not note_tags:
            rep.error(f"{rel}: tags must be a backticked list")
        for tag in note_tags:
            if tag not in tags:
                rep.error(f"{rel}: tag {tag!r} is not in the controlled list in {index_rel}")
        related = [] if meta["related"] == "none" else BACKTICKED_RE.findall(meta["related"])
        if meta["related"] != "none" and not related:
            rep.error(f"{rel}: related must be backticked ids or 'none'")
        for rid in related:
            if rid == note_id:
                rep.error(f"{rel}: related lists the note itself")
            elif rid not in ids:
                rep.error(f"{rel}: related id {rid} is not registered")
        if not meta["summary"].endswith("."):
            rep.error(f"{rel}: summary must be one sentence ending with '.'")
        for target in sorted(set(NOTE_LINK_RE.findall(text))):
            target_rel = f"references/{target}"
            if target_rel not in texts:
                rep.error(f"{rel}: links to {target}, which does not exist")
            elif target_rel != index_rel and target_rel != rel:
                target_id = files_seen.get(target_rel)
                if target_id and target_id not in related:
                    rep.error(f"{rel}: links to {target} but {target_id} is not in related")
    return len(notes)


def main(argv: list[str]) -> int:
    if len(argv) > 2 or (len(argv) == 2 and argv[1] in ("-h", "--help")):
        print(__doc__.strip())
        return 0 if len(argv) == 2 else 2
    root = Path(argv[1]) if len(argv) == 2 else Path(__file__).resolve().parent.parent
    root = root.resolve()
    if not (root / "SKILL.md").is_file():
        print(f"usage error: no SKILL.md in {root}", file=sys.stderr)
        return 2
    rep = Report()
    if not SKILL_NAME_RE.match(root.name) or len(root.name) > 64:
        rep.error(f"folder name {root.name!r} is not a valid skill name")

    texts: dict[str, str] = {}
    for rel in skill_files(root, rep):
        text = read_text(root, rel, rep)
        if text is not None:
            texts[rel] = text
    body, refs = ("", [])
    if "SKILL.md" in texts:
        body, refs = check_skill_md(root, texts["SKILL.md"], rep)
    for rel in sorted(texts):
        if rel.startswith("references/"):
            check_reference_doc(rel, texts[rel], rep)
    note_count = check_knowledge_base(root, texts, refs, rep)

    for msg in rep.warnings:
        print(f"warning: {msg}")
    for msg in rep.errors:
        print(f"ERROR: {msg}", file=sys.stderr)
    skill_lines = texts.get("SKILL.md", "").count("\n")
    desc_len = 0
    fm = FRONTMATTER_RE.match(texts.get("SKILL.md", ""))
    if fm:
        for line in fm.group(1).splitlines():
            if line.startswith("description:"):
                desc_len = len(line.split(":", 1)[1].strip())
    status = "FAIL" if rep.errors else "ok"
    print(
        f"{status}: {root.name}: {len(texts)} files, SKILL.md {skill_lines} lines, "
        f"description {desc_len} chars, {note_count} notes, "
        f"{len(rep.errors)} errors, {len(rep.warnings)} warnings"
    )
    return 1 if rep.errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
