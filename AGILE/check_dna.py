"""Compile the advisory policy against pinned pure modules. No package install or network."""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
from pathlib import Path
import sys
from types import ModuleType

BASE = Path(__file__).resolve().parent
CORE = "4069d445e5bba91ec151fe01ef5b80dfc776fd72"
PINS = {
    "ast": "2c3dc1b5e967d3be4036487dcdc44da9e39213446d6845cf829336b2e89cf8ab",
    "timing": "be9c4c55e0fe3116d1f2b14759f2c47e64db5746d092e8f4752f46ae8938fe38",
    "lexer": "e24a28bbee112a46c0c4e9e95dc8827164d46db2fa4c6a2413a245ff2dcde4a4",
    "parser": "beff1598c08c34a0d43fa26e50159bb9185a0ce7b6cf02874cb42febc6bd2f14",
    "action_dsl": "946804fe7cc770033b765bbfd88fae9a51b62d32b0e1a0e57ba5c8da8e574308",
    "regulation": "6087bc61e191c16a47dd2ccb17eb239fde2962d930b0f6fe2c1ff161c6b4bab1",
    "rules_ir": "93579c2899b4772c4c6d2da10a895b547531f4a9cb02f0ab0f6f11f2693d0b25",
    "sema": "1dbcff1b4990c851a7be777b88b98106a8f376ea482672854e03719aebc52a26",
    "semantics": "5f01aa1b0cb4fb57229e70fc000ea715d69dcf133615b8fc3903af908428e476"
}
FIELDS = ["conflict","unobserved","active","hold","waiting","failed","review_due","evidence"]
ACTIONS = ["RECONCILE","INSPECT","RESUME","HOLD","WAIT","REPAIR","REVIEW","RECORDED"]
SOURCE = BASE / "triage.dna"


def compile_table(core):
    # Load only the reviewed bytes in this short-lived process. Avoid importing
    # package-level optional ledger, simulator and provider dependencies.
    inputs = {}
    for name, expected in PINS.items():
        path = core / "dnalang" / (name + ".py")
        src = path.read_bytes()
        if hashlib.sha256(src).hexdigest() != expected:
            raise ValueError(f"{name}.py differs from reviewed core {CORE}. Inspect the revision.")
        inputs[name] = src
    package = ModuleType("dnalang")
    package.__path__ = []
    sys.modules["dnalang"] = package
    for name, src in inputs.items():
        full = "dnalang." + name
        mod = ModuleType(full)
        mod.__package__ = "dnalang"
        sys.modules[full] = mod
        setattr(package, name, mod)
        exec(compile(src, full, "exec"), mod.__dict__)
    raw = SOURCE.read_bytes()
    org = package.parser.parse(raw.decode("utf-8"))
    report = package.sema.check(org)
    if report.errors or report.warnings:
        raise ValueError(str(report))
    graph = package.rules_ir.lower_regulation(org)
    if not graph.case_sensitive_names or graph.order != ["G0"]:
        raise ValueError("Expected one strict 0.5 advisory gene")
    rows = [dict(zip(FIELDS, b)) for b in itertools.product([0, 1], repeat=len(FIELDS))]
    trace = package.semantics.run_regulation(graph, rows)
    signals = []
    for row, tick in zip(rows, trace.ticks, strict=True):
        effects = tick.effects["G0"]
        # Independent specification of the priority order. No implicit truthy inputs.
        want = next((a for k, a in zip(FIELDS, ACTIONS) if row[k]), "PROPOSE")
        if tick.errors or effects["emits"] != [want] or any(v for k, v in effects.items() if k != "emits"):
            raise ValueError(f"Unexpected effects for {row}")
        signals.append(want)
    return dict(schema="horus.agile.triage.v1", core_revision=CORE,
                source_sha256=hashlib.sha256(raw).hexdigest(), graph_sha256=graph.sha256(),
                trace_sha256=trace.sha256(), fields=FIELDS, signals=signals)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("core", type=Path, help="Reviewed dnalang-core checkout")
    cli.add_argument("--emit", action="store_true", help="Print a proposed lock to stdout only")
    args = cli.parse_args()
    try:
        generated = json.dumps(compile_table(args.core), indent=2) + "\n"
        if args.emit:
            print(generated, end="")
        elif generated.encode() != (BASE / "triage.lock.json").read_bytes():
            raise ValueError("Compiled policy differs from lock")
        else:
            print("PASS 256/256 reference evaluations, including competing signals")
    except (ValueError, OSError) as exc:
        sys.exit(f"BLOCKED {exc}")
