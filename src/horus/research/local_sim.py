# SPDX-License-Identifier: Apache-2.0
"""Ideal state-vector simulator in plain Python, for machines without qiskit-aer (a phone in Termux).

It takes the operations ``evidence.read_operations`` checked, computes the exact outcome
distribution of the measured bits, and samples it with a seed. It models no noise, so delays and
barriers do nothing.

- Only qubits that a gate touches are simulated, and groups of qubits that never share a two-qubit
  gate are simulated separately, so a wide circuit of small groups stays cheap.
- A qubit that is used again after its measurement is copied to a spare qubit at that point
  (deferred measurement), which keeps the outcome distribution exact.
- Memory and time double with each entangled qubit, so ``plan`` refuses a circuit over the limits
  before anything is allocated.

The file runs by itself (``python -I local_sim.py request.json``) and imports only the standard library.
"""

from __future__ import annotations

import cmath
import json
import math
import random
import sys
from bisect import bisect_right
from collections import Counter
from itertools import accumulate
from pathlib import Path
from typing import Any, Iterator

NAME = "horus-statevector"
VERSION = "1"
LABEL = f"{NAME} {VERSION}"

MAX_QUBITS = 20  # entangled together, spare qubits included: about 40 MB of amplitudes
MAX_WORK = 2**27  # amplitude updates: 10 to 15 seconds on a 2026 server core, longer on a phone
MAX_DRAWS = 20_000_000  # shots x groups of qubits
_ROUNDING = 1e-14  # a smaller outcome probability is floating-point residue, not a possible outcome

_TWO = {"cx", "cz", "swap", "rzz"}
_IDLE = {"delay", "barrier"}
_R = math.sqrt(0.5)
_FIXED = {
    "x": (0, 1, 1, 0),
    "y": (0, -1j, 1j, 0),
    "z": (1, 0, 0, -1),
    "h": (_R, _R, _R, -_R),
    "s": (1, 0, 0, 1j),
    "t": (1, 0, 0, complex(_R, _R)),
    "sx": (0.5 + 0.5j, 0.5 - 0.5j, 0.5 - 0.5j, 0.5 + 0.5j),
}


class TooLarge(ValueError):
    """The circuit needs more memory or time than this simulator allows."""


def _matrix(name: str, params: list[float]) -> tuple[complex, complex, complex, complex]:
    if name in _FIXED:
        return _FIXED[name]
    half = params[0] / 2
    c, s = math.cos(half), math.sin(half)
    if name == "rx":
        return c, -1j * s, -1j * s, c
    if name == "ry":
        return c, -s, s, c
    if name == "rz":
        return cmath.exp(-1j * half), 0, 0, cmath.exp(1j * half)
    raise ValueError(f"unknown gate {name!r}")


def plan(ops: list[list[Any]], num_bits: int, shots: int) -> list[dict[str, Any]]:
    """Split the circuit into independent groups of qubits, or raise TooLarge.

    Each group is ``{"width", "steps", "bits"}``: gates on local qubit numbers, and for every
    measured classical bit the local qubit that holds its value at the end.
    """
    last_gate: dict[int, int] = {}
    for index, (name, wires, *_rest) in enumerate(ops):
        if name not in _IDLE and name != "measure":
            last_gate.update(dict.fromkeys(wires, index))

    parent: dict[int, int] = {}

    def find(q: int) -> int:
        while parent.setdefault(q, q) != q:
            q = parent[q]
        return q

    for name, wires, *_rest in ops:
        if name in _TWO:
            parent[find(wires[0])] = find(wires[1])

    groups: dict[int, dict[str, Any]] = {}
    where: dict[int, int] = {}

    def local(q: int, group: dict[str, Any]) -> int:
        if q not in where:
            where[q] = group["width"]
            group["width"] += 1
        return where[q]

    seen: set[int] = set()
    for index, (name, wires, params, _duration, cbit) in enumerate(ops):
        if name in _IDLE:
            continue
        group = groups.setdefault(find(wires[0]), {"width": 0, "steps": [], "bits": []})
        if name != "measure":
            group["steps"].append((name, [local(q, group) for q in wires], params))
            continue
        if cbit in seen or not 0 <= cbit < num_bits:
            raise ValueError("invalid or duplicate classical destination")
        seen.add(cbit)
        qubit = local(wires[0], group)
        if last_gate.get(wires[0], -1) > index:
            spare = group["width"]
            group["width"] += 1
            group["steps"].append(("cx", [qubit, spare], []))
            qubit = spare
        group["bits"].append((qubit, cbit))
    if len(seen) != num_bits:
        raise ValueError("incomplete measurement map")

    measured = [g for g in groups.values() if g["bits"]]
    widest = max((g["width"] for g in measured), default=0)
    if widest > MAX_QUBITS:
        raise TooLarge(f"{widest} qubits are entangled together (a qubit used again after its measurement "
                       f"counts twice) and the built-in simulator stops at {MAX_QUBITS}")
    work = sum((len(g["steps"]) + 1) << g["width"] for g in measured)
    if work > MAX_WORK:
        raise TooLarge(f"{sum(len(g['steps']) for g in measured)} gates on up to {widest} entangled qubits "
                       "would take the built-in simulator too long")
    if shots * len(measured) > MAX_DRAWS:
        raise TooLarge(f"{shots} shots over {len(measured)} independent groups of qubits would take the "
                       f"built-in simulator too long; use at most {MAX_DRAWS // len(measured)} shots")
    return measured


def _zeros(size: int, *bits: int) -> Iterator[slice]:
    """Slices that cover every index below `size` whose given bits (one or two) are all 0."""
    high = max(bits)
    block = 1 << high
    if len(bits) == 1:
        if block <= size // (2 * block):
            for start in range(block):
                yield slice(start, size, 2 * block)
        else:
            for start in range(0, size, 2 * block):
                yield slice(start, start + block, 1)
        return
    low = 1 << min(bits)
    if block // 2 <= size // (2 * block) * min(low, block // (2 * low)):
        for start in range(block):
            if not start & low:
                yield slice(start, size, 2 * block)
        return
    for outer in range(0, size, 2 * block):
        if low <= block // (2 * low):
            for start in range(outer, outer + low):
                yield slice(start, outer + block, 2 * low)
        else:
            for start in range(outer, outer + block, 2 * low):
                yield slice(start, start + low, 1)


def _shift(part: slice, by: int) -> slice:
    return slice(part.start + by, part.stop + by, part.step)


def _swap(state: list[complex], first: slice, second: slice) -> None:
    state[first], state[second] = state[second], state[first]


def _scale(state: list[complex], part: slice, by: complex) -> None:
    state[part] = [by * a for a in state[part]]


def _apply(state: list[complex], name: str, wires: list[int], params: list[float]) -> None:
    size = len(state)
    if name in _TWO:
        a, b = (1 << w for w in wires)
        if name == "rzz":
            same, differ = cmath.exp(-0.5j * params[0]), cmath.exp(0.5j * params[0])
        for part in _zeros(size, *wires):
            if name == "cx":
                _swap(state, _shift(part, a), _shift(part, a + b))
            elif name == "swap":
                _swap(state, _shift(part, a), _shift(part, b))
            elif name == "cz":
                _scale(state, _shift(part, a + b), -1)
            else:
                for offset, by in ((0, same), (a + b, same), (a, differ), (b, differ)):
                    _scale(state, _shift(part, offset), by)
        return
    m00, m01, m10, m11 = _matrix(name, params)
    bit = 1 << wires[0]
    for zero in _zeros(size, wires[0]):
        one = _shift(zero, bit)
        if name == "x":
            _swap(state, zero, one)
        elif m01 == 0 and m10 == 0:
            if m00 != 1:
                _scale(state, zero, m00)
            _scale(state, one, m11)
        else:
            low, high = state[zero], state[one]
            state[zero] = [m00 * u + m01 * v for u, v in zip(low, high)]
            state[one] = [m10 * u + m11 * v for u, v in zip(low, high)]


def _distribution(group: dict[str, Any]) -> dict[int, float]:
    """Exact probability of each value of the group's classical bits, as an integer with bit c = c[c]."""
    state: list[complex] = [0j] * (1 << group["width"])
    state[0] = 1 + 0j
    for name, wires, params in group["steps"]:
        _apply(state, name, wires, params)
    probs = [a.real * a.real + a.imag * a.imag for a in state]
    del state
    kept = sorted({q for q, _ in group["bits"]})
    for q in reversed(range(group["width"])):
        if q not in kept:
            merged = [0.0] * (len(probs) // 2)
            block = 1 << q
            for start in range(0, len(probs), 2 * block):
                merged[start // 2:start // 2 + block] = map(
                    float.__add__, probs[start:start + block], probs[start + block:start + 2 * block])
            probs = merged
    targets = [(kept.index(q), 1 << c) for q, c in group["bits"]]
    out = {}
    for value, p in enumerate(probs):
        if p > _ROUNDING:
            out[sum(c for position, c in targets if value >> position & 1)] = p
    return out


def probabilities(ops: list[list[Any]], num_bits: int) -> dict[str, float]:
    """The exact outcome distribution, with c[0] as the rightmost character (as Qiskit prints it)."""
    joint = {0: 1.0}
    for group in plan(ops, num_bits, 1):
        dist = _distribution(group)
        if len(joint) * len(dist) > 1 << MAX_QUBITS:
            raise TooLarge("too many different outcomes to list")
        joint = {a | b: p * q for a, p in joint.items() for b, q in dist.items()}
    return {format(k, f"0{num_bits}b"): p for k, p in sorted(joint.items())}


def run(ops: list[list[Any]], num_bits: int, shots: int, seed: int) -> dict[str, int]:
    """Seeded counts. Only ``random.Random.random`` is used: Python keeps that sequence stable for a seed."""
    draw = random.Random(seed).random
    columns = []
    for group in plan(ops, num_bits, shots):
        dist = _distribution(group)
        values, limits = list(dist), list(accumulate(dist.values()))
        total, last = limits[-1], len(limits) - 1
        columns.append([values[bisect_right(limits, draw() * total, 0, last)] for _ in range(shots)])
    counts: Counter[int] = Counter()
    for outcome, n in Counter(zip(*columns)).items():
        counts[sum(outcome)] += n  # groups own different classical bits, so adding them joins them
    return {format(k, f"0{num_bits}b"): n for k, n in sorted(counts.items())}


def main(argv: list[str]) -> int:
    request = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    try:
        counts = run(request["ops"], request["num_bits"], request["shots"], request["seed"])
    except (ValueError, MemoryError) as exc:
        print(f"error: {exc or 'out of memory'}", file=sys.stderr)
        return 1
    print(json.dumps(counts))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
