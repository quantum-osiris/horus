# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Local, portable HORUS Studio projects. Imported artifacts are always data."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

SCHEMA = "horus.studio/1"
SOURCE_LIMIT = 300_000
PROJECT_LIMIT = 2 * 1024 * 1024
PDF_LIMIT = 16 * 1024 * 1024
NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,119}\.(py|dna|md|txt|json|qasm)")
NATIVE_FILES = {".dna": "circuit", ".qasm": "circuit", ".py": "code", ".md": "research"}
Project = dict[str, Any]


def _read(path: str, limit: int) -> bytes:
    if path == "-":
        raw = sys.stdin.buffer.read(limit + 1)
    else:
        with Path(path).open("rb") as stream:
            raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f"Input exceeds {limit} bytes")
    return raw


def _encode(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _text(value: Any, label: str, units: int | None = None) -> str:
    if not isinstance(value, str) or "\x00" in value:
        raise ValueError(f"Invalid {label}")
    if units and (not value.strip() or len(value.encode("utf-16-le")) > 2 * units):
        raise ValueError(f"Invalid {label} length")
    return value


def _filename(name: str) -> str:
    if not NAME.fullmatch(name) or ".." in name or name.lower() == "source.txt":
        raise ValueError("Invalid artifact name or reserved source.txt")
    return name


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("Duplicate object key")
        obj[key] = value
    return obj


def _metadata(value: Any, depth: int = 0) -> None:
    """Match the hosted project's JSON safety checks, including extension keys."""
    if depth > 32:
        raise ValueError("Project exceeds metadata nesting limit")
    if isinstance(value, dict):
        for key, child in value.items():
            if key in {"constructor", "prototype", "__proto__"}:
                raise ValueError("Reserved metadata key")
            _text(key, "metadata key")
            _metadata(child, depth + 1)
    elif isinstance(value, list):
        for child in value:
            _metadata(child, depth + 1)
    elif isinstance(value, str):
        _text(value, "metadata")
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Non-finite metadata value")
    # The IDE parses 1e25 as an integer-valued JavaScript Number too.
    elif isinstance(value, (int, float)) and abs(value) > 2**53 - 1:
        raise ValueError("Metadata integer exceeds the portable range")


def _validate(project: Project) -> Project:
    if not isinstance(project, dict) or project.get("schema") != SCHEMA:
        raise ValueError(f"Expected {SCHEMA} project")
    if str(uuid.UUID(_text(project.get("id"), "id"))) != project["id"]:
        raise ValueError("Invalid lowercase UUID")
    _text(project.get("title"), "title", 240)
    _text(project.get("origin"), "origin", 1024)
    source = _text(project.get("source"), "source")
    if not source.strip() or len(source.encode()) > SOURCE_LIMIT:
        raise ValueError("Source must contain text within 300000 UTF-8 bytes")
    files = project.get("files")
    if not isinstance(files, dict) or len(files) > 128:
        raise ValueError("Invalid project files")
    for name, value in files.items():
        _filename(name)
        _text(value, "artifact")
    active = project.setdefault("active", next(iter(files), "source.txt"))
    if not isinstance(active, str) or (active != "source.txt" and active not in files):
        raise ValueError("Active file is missing")
    if "reference" in project:
        # Validate the IDE's portable shape only. A reference is never run evidence.
        ref = project["reference"]
        if not isinstance(ref, dict) or not isinstance(ref.get("distribution"), (dict, list)):
            raise ValueError("Invalid Studio reference")
        for field in ("original", "forSource"):
            if not re.fullmatch(r"[0-9a-f]{64}", _text(ref.get(field), field)):
                raise ValueError(f"Invalid Studio reference digest: {field}")
    messages = project.get("messages")
    if not isinstance(messages, list):
        raise ValueError("Invalid conversation")
    for msg in messages:
        if not isinstance(msg, dict) or msg.get("role") not in ("assistant", "user"):
            raise ValueError("Invalid message role")
        _text(msg.get("text"), "message")
    _metadata(project)
    if len(_encode(project)) > PROJECT_LIMIT:
        raise ValueError("Project exceeds 2 MiB")
    return project


def _pdf_text(raw: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError("PDF import needs the HORUS capture-pdf extra") from exc
    try:
        pdf = PdfReader(io.BytesIO(raw), strict=True)
        if pdf.is_encrypted or not 0 < len(pdf.pages) <= 128:
            raise ValueError("Provide an unencrypted PDF with 1–128 pages")
        pages = []
        total = 0
        for i, page in enumerate(pdf.pages, 1):
            body = page.extract_text()
            if not body or not body.strip():
                raise ValueError(f"No text layer on page {i}. Use local OCR or share a passage")
            block = f"[Page {i}]\n{body}"
            total += len(block.encode()) + (2 if pages else 0)
            if total > SOURCE_LIMIT:
                raise ValueError("Extracted PDF exceeds 300000 UTF-8 bytes. Share a passage")
            pages.append(block)
        return "\n\n".join(pages)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("PDF extraction failed. Try a text export") from exc


def _pdf_child() -> int:
    """A parser timeout or oversized compressed stream must not kill the host CLI."""
    if sys.platform.startswith("linux"):
        import resource

        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        ceiling = min(x for x in (soft, hard, 768 * 1024**2) if x != resource.RLIM_INFINITY)
        resource.setrlimit(resource.RLIMIT_AS, (ceiling, hard))
    try:
        text = _pdf_text(_read("-", PDF_LIMIT))
        result = {"text": text}
    except ValueError as exc:
        result = {"error": str(exc)[:256]}
    sys.stdout.buffer.write(_encode(result))
    return 0


def _pdf(raw: bytes) -> str:
    proc = subprocess.run(
        [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--_pdf_text"],
        input=raw, capture_output=True, check=False, timeout=30,
    )
    if proc.returncode:
        raise ValueError("PDF reader failed or exceeded its resource budget. Share a passage")
    result = json.loads(proc.stdout)
    if "error" in result:
        raise ValueError(result["error"])
    return result["text"]


# Node only loads the module shipped alongside this file. Input stays on stdin.
_NODE = """
const {studioDraft} = require(process.argv[1]);
const {text, target} = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
process.stdout.write(JSON.stringify(studioDraft(text, target)));
"""


def _invalidate_derived(project: Project) -> None:
    """An imported reference or result cannot attest a different active artifact."""
    for key in project.keys() - {"schema", "id", "title", "source", "origin", "files", "messages", "active"}:
        del project[key]


def _draft(project: Project, target: str) -> None:
    node = shutil.which("node")
    script = Path(__file__).resolve().with_name("studio_core.js")
    if not node or not script.is_file():
        raise ValueError("Text conversion needs Node and installed horus/studio_core.js")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("NODE_")}
    proc = subprocess.run(
        [node, "--input-type=commonjs", "-e", _NODE, str(script)],
        input=_encode({"text": project["source"], "target": target}),
        capture_output=True, env=env, timeout=15, check=False,
    )
    if proc.returncode:
        raise ValueError("Offline conversion failed. Check Node and the installed Studio module")
    draft = json.loads(proc.stdout)
    if not isinstance(draft, dict):
        raise ValueError("Missing Studio draft")
    name = _filename(_text(draft.get("name"), "draft name"))
    content = _text(draft.get("content"), "draft content")
    files = project["files"]
    if not files:
        project["title"] = _text(draft.get("title"), "draft title", 240)
    stem, ext = name.rsplit(".", 1)
    version = 1
    while name in files and files[name] != content:
        version += 1
        name = _filename(f"{stem[:115]}-{version}.{ext}")
    if name not in files:
        files[name] = content
        explanation = _text(draft.get("explanation"), "explanation")
        project["messages"].append({
            "role": "assistant", "text": f"{explanation}\n\nCreated {name} from source.txt.",
        })
    if project["active"] != name:
        _invalidate_derived(project)
        project["active"] = name


def _load(path: str, target: str | None) -> Project:
    origin = "stdin" if path == "-" else Path(path).name
    is_pdf = path.lower().endswith(".pdf")
    raw = _read(path, PDF_LIMIT if is_pdf else PROJECT_LIMIT)
    if path.lower().endswith(".horus.json"):
        project = _validate(json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique))
        if target is not None:
            _draft(project, target)
        return project
    text = _pdf(raw) if is_pdf else raw.decode("utf-8")
    project = _validate({
        "schema": SCHEMA, "id": str(uuid.uuid4()), "origin": origin, "title": "New capture",
        "source": text, "files": {}, "messages": [], "active": "source.txt",
    })
    # Match Studio's Open File path. Only an explicit conversion to a different
    # target should send an existing artifact through the drafting engine.
    suffix = Path(origin).suffix.lower()
    if suffix in NATIVE_FILES and target in (None, "auto", NATIVE_FILES[suffix]):
        name = origin if NAME.fullmatch(origin) and ".." not in origin else NATIVE_FILES[suffix] + suffix
        project.update(title=name, active=name, files={name: text})
    else:
        _draft(project, target or "auto")
    return project


def _artifact(project: Project, name: str) -> str:
    if name == "source.txt":
        return project["source"]
    if name not in project["files"]:
        raise ValueError("Unknown artifact. Use --inspect to list available names")
    return project["files"][name]


def _compile(project: Project, name: str) -> tuple[dict, str]:
    """Compile locally using dnalang-core only. Never run the result."""
    if not name.endswith(".dna"):
        raise ValueError("Select a quantum .dna artifact")
    src = _artifact(project, name)
    if len(src.encode()) > SOURCE_LIMIT:
        raise ValueError("Circuit exceeds 300000 bytes")
    try:
        from dnalang import lexer, parser, qc_ir, sema, timing
        from dnalang.lower import lower
    except ImportError as exc:
        raise ValueError("Checking requires the local dnalang-core package and its dependencies") from exc
    try:
        org = parser.parse(src)
        if not org.genome or org.kv_genes:
            raise ValueError("Expected a circuit genome with no declarative rule genes")
        weights = {g.name: sum(max(1, len(getattr(s, "qubits", ()))) for s in g.body)
                   for g in org.genes}
        if sum(1 + weights.get(i.gene, 0) for i in org.genome) > 100_000:
            raise ValueError("Expanded circuit exceeds the CLI operation budget")
        diagnostics = sema.check(org)
        if not diagnostics.ok():
            raise ValueError("; ".join(diagnostics.errors[:8]))
        ir = lower(org)
        qasm = ir.to_qasm3()
    except Exception as exc:
        raise ValueError(f"dnalang-core rejected the circuit. {str(exc)[:1024]}") from exc
    modules = (lexer, parser, sema, qc_ir, timing, sys.modules[lower.__module__])
    return {
        "status": "lowered", "compiler": "dnalang-core", "dialect": org.lang_version,
        "module_sha256": {m.__name__: hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest()
                          for m in modules},
        "file": name, "source_sha256": _hash(src), "qasm_sha256": _hash(qasm),
        "qubits": ir.n_qubits, "classical_bits": ir.n_cbits, "warnings": diagnostics.warnings,
        "measurement_map": [{"qubit": op.qubits[0], "bit": op.cbit}
                            for op in ir.ops if op.name == "measure"],
        "hardware": False, "simulated": False,
    }, qasm


def _result(args: argparse.Namespace) -> bytes:
    if args.file == "-" and (args.note == "-" or (args.replace and args.replace[1] == "-")):
        raise ValueError("Provide stdin for one input only")
    project = _load(args.file, args.target)
    if args.replace:
        name, path = args.replace
        _filename(name)
        _artifact(project, name)
        new = _read(path, PROJECT_LIMIT).decode("utf-8")
        if new != project["files"][name]:
            _invalidate_derived(project)
            project["files"][name] = new
            project["active"] = name
            project["messages"].append({"role": "assistant", "text":
                f"Replaced {name} locally. Check derived artifacts again. SHA-256 {_hash(new)}"})
    if args.note is not None:
        note = _read("-", SOURCE_LIMIT).decode("utf-8") if args.note == "-" else args.note
        if not note.strip():
            raise ValueError("Empty note")
        project["messages"].append({"role": "user", "text": note})
    _validate(project)
    if args.inspect:
        return _encode({
            "id": project["id"], "title": project["title"], "origin": project["origin"],
            "source_sha256": _hash(project["source"]), "active": project["active"],
            "files": {k: _hash(v) for k, v in project["files"].items()},
            "message_count": len(project["messages"]),
        })
    if args.show is not None:
        return _artifact(project, args.show or project["active"]).encode()
    if args.check is not None or args.qasm is not None:
        report, qasm = _compile(project, args.check or args.qasm or project["active"])
        return qasm.encode() if args.qasm is not None else _encode(report)
    return _encode(project)


def _run(args: argparse.Namespace) -> int:
    try:
        data = _result(args)
        if args.out:
            with open(args.out, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as out:
                out.write(data)
        elif sys.stdout.isatty():
            # Keep terminal escape sequences from activating when viewing third-party text.
            print("".join(c if c.isprintable() or c in "\n\t" else ascii(c)[1:-1]
                          for c in data.decode()))
        else:
            sys.stdout.buffer.write(data)
        return 0
    except (OSError, ValueError, RecursionError, subprocess.TimeoutExpired) as exc:
        print("horus capture:", ascii(str(exc)[:1200])[1:-1], file=sys.stderr)
        return 1


def _configure(p: argparse.ArgumentParser) -> None:
    p.add_argument("file", help="Text, PDF, .dna, .qasm, .py, .md, .horus.json or - for UTF-8 stdin")
    p.add_argument("--target", choices=("auto", "research", "code", "circuit"),
                   help="Draft from original source, preserving edited versions")
    p.add_argument("--out", help="New output file. Without this flag, writes to stdout")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--inspect", action="store_true", help="List files, digests and message count")
    group.add_argument("--show", nargs="?", const="", metavar="NAME",
                       help="Print a named artifact, source.txt, or the active file")
    group.add_argument("--check", nargs="?", const="", metavar="NAME",
                       help="Parse, check and lower a circuit through local dnalang-core")
    group.add_argument("--qasm", nargs="?", const="", metavar="NAME",
                       help="Emit OpenQASM 3 using local dnalang-core")
    group.add_argument("--replace", nargs=2, metavar=("NAME", "PATH"),
                       help="Replace an artifact using a file or - for stdin")
    group.add_argument("--note", metavar="TEXT", help="Append a user message or read - from stdin")
    p.set_defaults(func=_run)


def register_cli(subparsers: Any) -> None:
    _configure(subparsers.add_parser("capture", help="Create or inspect a HORUS Studio project offline"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="horus capture")
    _configure(parser)
    return _run(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(_pdf_child() if sys.argv[1:] == ["--_pdf_text"] else main())
