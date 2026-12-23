#!/usr/bin/env python3
"""Does the mirror survive into the Clifford frame?

Gate-level fingerprints die because each half of the mirror is re-synthesised
into u/cz independently. Pauli rotations are different: exp(-i theta P / 2) is a
canonical object, so re-synthesis cannot move the angle. If a block really is
U . Pi_tau . U^dag, the rotation list must contain partner rotations with equal
|angle|, arranged symmetrically about the block centre.

This probe measures only that: how many rotation angles pair up, and whether the
implied centres pile up anywhere. It extracts no tau; it decides whether a
detector is worth building at all.

Run from a directory holding circuits/P<id>_*.qasm (pauli.compile_ globs that).

Usage: python3 rotation_pair_probe.py <id> [<id> ...]
"""
from __future__ import annotations

import sys
from collections import Counter, defaultdict

sys.path.insert(0, "/home/osiris/OSIRIS/peaked-portal")
import pauli  # noqa: E402  (the operator's Clifford-frame compiler)

ROUND = 9


def probe(pid: int, tol: float = 0.02) -> None:
    frame = pauli.compile_(pid, tol)
    rots = [tuple(r) for r in frame.rots]
    print(f"\n=== P{pid}: {len(rots)} rotations, lost {frame.lost:.4f}")

    buckets: dict[float, list[int]] = defaultdict(list)
    for i, (_x, _z, ang) in enumerate(rots):
        buckets[round(abs(ang), ROUND)].append(i)

    sizes = Counter(len(v) for v in buckets.values())
    print(f"bucket size -> count: {dict(sorted(sizes.items())[:8])}")
    paired = sum(n * c for n, c in sizes.items() if n >= 2)
    print(f"rotations in a bucket of size >= 2: {paired} / {len(rots)} "
          f"({100 * paired / max(1, len(rots)):.1f}%)")

    # Exact-pair buckets are the high-information ones: one unambiguous partner.
    exact = [v for v in buckets.values() if len(v) == 2]
    print(f"unambiguous pairs (bucket size == 2): {len(exact)}")
    if not exact:
        return

    # Do those pairs agree on a centre, and are they sign-opposite as a dagger
    # would force?
    centres = Counter()
    opposite = 0
    for i, j in exact:
        centres[(i + j) // 2] += 1
        if rots[i][2] * rots[j][2] < 0:
            opposite += 1
    print(f"sign-opposite pairs: {opposite} / {len(exact)}")
    binned = Counter((c // 50) * 50 for c in centres.elements())
    print(f"top centre bins (width 50): {binned.most_common(6)}")
    sep = [abs(j - i) for i, j in exact]
    sep.sort()
    print(f"pair separation: min {sep[0]}, median {sep[len(sep) // 2]}, max {sep[-1]}")


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        probe(int(arg))
