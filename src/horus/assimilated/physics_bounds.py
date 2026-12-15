# SPDX-FileCopyrightText: Copyright 2026 Devin Phillip Davis (Agile Defense Systems LLC)
# SPDX-License-Identifier: Apache-2.0
#
# Selective Apache-2.0 incorporation from osiris-qec/qec_math.py
#   (HEAD d180eed4a3222043011de58d3ebbbb73d057ab7e):
#   - 4x4 Wen-plaquette [[16,2,4]] lattice stabilizers, binary symplectic Pauli
#     arithmetic, GF(2) rank & membership solver, and distance-4 verification.
# Modifications for HORUS:
#   - Pure-Python stdlib GF(2) elimination (removed numpy runtime dependency).
#   - Explicitly classified as capability_class="deterministic_verification" and
#     execution_mode="CLASSICAL_SIMULATION" (never PHYSICAL_QPU).
#   - Clean-room CODATA 2018 deterministic bound checkers (`CONSISTENT` / `RULED_OUT`)
#     and strict guard excluding all refuted OSIRIS historical constants.

"""Classical GF(2) stabilizer verification and clean-room CODATA physical bound checks."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any

# CODATA 2018 exact / recommended SI constants
C_LIGHT = 299_792_458.0          # m / s (exact)
G_NEWTON = 6.67430e-11           # m^3 kg^-1 s^-2
HBAR = 1.054571817e-34           # J s
K_BOLTZMANN = 1.380649e-23       # J / K (exact)
G0_GRAVITY = 9.80665             # m / s^2 (standard gravity)
TSIRELSON_BOUND = 2.0 * math.sqrt(2.0)

# Strictly excluded refuted historical OSIRIS constants (must never be emitted as verified).
REFUTED_OSIRIS_CONSTANTS: tuple[tuple[str, float, float], ...] = (
    ("theta_lock_deg", 51.843, 1e-3),
    ("F_max", 0.97871, 1e-5),
    ("Phi", 0.7734, 1e-4),
    ("tau0_s", 46e-6, 1e-7),
    ("tau0_us", 46.0, 1e-3),
)


@dataclass(frozen=True)
class PhysicsCheck:
    """Deterministic physical or mathematical bound check result."""

    name: str
    verdict: str  # "CONSISTENT" or "RULED_OUT"
    why: str
    quantities: dict[str, str] = field(default_factory=dict)
    capability_class: str = "deterministic_verification"
    execution_mode: str = "CLASSICAL_SIMULATION"


def is_refuted_osiris_constant(value: float) -> str | None:
    """Return the refuted constant label if `value` matches a refuted OSIRIS artifact."""
    if not math.isfinite(value):
        return None
    for label, ref_val, tol in REFUTED_OSIRIS_CONSTANTS:
        if math.isclose(value, ref_val, rel_tol=0.0, abs_tol=tol):
            return label
    return None


def check_not_refuted_constant(value: float, *, label: str = "claim") -> PhysicsCheck:
    """Fail closed (`RULED_OUT`) if a claimed constant matches any refuted OSIRIS artifact."""
    matched = is_refuted_osiris_constant(value)
    if matched is not None:
        return PhysicsCheck(
            name=f"refuted-constant-guard ({label})",
            verdict="RULED_OUT",
            why=f"Value {value} matches refuted OSIRIS artifact '{matched}' and is strictly excluded.",
            quantities={"value": repr(value), "refuted_artifact": matched},
        )
    return PhysicsCheck(
        name=f"refuted-constant-guard ({label})",
        verdict="CONSISTENT",
        why="Value does not match any refuted OSIRIS historical constant.",
        quantities={"value": repr(value)},
    )


def check_radiation_thrust(power_w: float, mass_kg: float | None = None) -> PhysicsCheck:
    """Upper bound on photon/radiation thrust F_max = P / c."""
    if not math.isfinite(power_w) or power_w < 0.0:
        return PhysicsCheck(
            name="radiation thrust",
            verdict="RULED_OUT",
            why="Power must be finite and non-negative.",
            quantities={"power_w": repr(power_w)},
        )
    f_max = power_w / C_LIGHT
    q: dict[str, str] = {"power_w": f"{power_w:.4g} W", "max_thrust_n": f"{f_max:.4e} N"}
    if mass_kg is None:
        return PhysicsCheck(
            name="radiation thrust",
            verdict="CONSISTENT",
            why="No mass supplied; F <= P/c is the directional radiation ceiling.",
            quantities=q,
        )
    if not math.isfinite(mass_kg) or mass_kg <= 0.0:
        return PhysicsCheck(
            name="radiation thrust",
            verdict="RULED_OUT",
            why="Mass must be finite and positive.",
            quantities={**q, "mass_kg": repr(mass_kg)},
        )
    needed = mass_kg * G0_GRAVITY
    q["hover_thrust_n"] = f"{needed:.4e} N"
    if f_max >= needed:
        return PhysicsCheck(
            name="radiation thrust",
            verdict="CONSISTENT",
            why="Radiated momentum flux P/c meets or exceeds m*g0.",
            quantities=q,
        )
    return PhysicsCheck(
        name="radiation thrust",
        verdict="RULED_OUT",
        why=f"Max radiation thrust {f_max:.3e} N cannot support weight {needed:.3e} N.",
        quantities=q,
    )


def check_rim_speed(omega_rad_s: float, radius_m: float) -> PhysicsCheck:
    """Relativistic ceiling v = omega * r < c for material rotation."""
    if not (math.isfinite(omega_rad_s) and math.isfinite(radius_m)) or radius_m < 0.0:
        return PhysicsCheck(
            name="rim speed",
            verdict="RULED_OUT",
            why="Angular velocity and non-negative radius must be finite.",
            quantities={"omega_rad_s": repr(omega_rad_s), "radius_m": repr(radius_m)},
        )
    v = abs(omega_rad_s) * radius_m
    q = {"v_m_s": f"{v:.4e} m/s", "v_over_c": f"{v / C_LIGHT:.4g}"}
    if v >= C_LIGHT:
        return PhysicsCheck(
            name="rim speed",
            verdict="RULED_OUT",
            why="Material rim speed v >= c violates special relativity.",
            quantities=q,
        )
    return PhysicsCheck(
        name="rim speed",
        verdict="CONSISTENT",
        why="Rim speed is strictly below c.",
        quantities=q,
    )


def check_chsh(s_value: float) -> PhysicsCheck:
    """Compare CHSH parameter |S| against local (2) and Tsirelson (2*sqrt(2)) bounds."""
    if not math.isfinite(s_value):
        return PhysicsCheck(
            name="CHSH",
            verdict="RULED_OUT",
            why="CHSH correlator |S| must be finite.",
            quantities={"S": repr(s_value)},
        )
    abs_s = abs(s_value)
    q = {"abs_S": f"{abs_s:.6g}", "local_bound": "2", "tsirelson_bound": f"{TSIRELSON_BOUND:.6f}"}
    if abs_s > TSIRELSON_BOUND + 1e-9:
        return PhysicsCheck(
            name="CHSH",
            verdict="RULED_OUT",
            why="Exceeds Tsirelson's quantum bound 2*sqrt(2); no quantum state achieves this.",
            quantities=q,
        )
    return PhysicsCheck(
        name="CHSH",
        verdict="CONSISTENT",
        why="Within Tsirelson's bound 2*sqrt(2)."
        + (" Violates local classical bound 2." if abs_s > 2.0 else " Consistent with local hidden variables."),
        quantities=q,
    )


def check_efficiency(eta: float) -> PhysicsCheck:
    """First-law thermodynamic efficiency bound 0 <= eta <= 1."""
    if not math.isfinite(eta):
        return PhysicsCheck(
            name="energy efficiency",
            verdict="RULED_OUT",
            why="Efficiency must be finite.",
            quantities={"eta": repr(eta)},
        )
    q = {"eta": f"{eta:.6g}"}
    if eta < 0.0 or eta > 1.0:
        return PhysicsCheck(
            name="energy efficiency",
            verdict="RULED_OUT",
            why="Efficiency outside [0, 1] violates energy conservation or positivity.",
            quantities=q,
        )
    return PhysicsCheck(
        name="energy efficiency",
        verdict="CONSISTENT",
        why="Within thermodynamic energy-conservation bounds [0, 1].",
        quantities=q,
    )


def check_entropy_ceiling(shots: int, reported_bits: float | None = None) -> PhysicsCheck:
    """Empirical plug-in Shannon entropy from N shots cannot exceed log2(N)."""
    if shots <= 0:
        return PhysicsCheck(
            name="entropy ceiling",
            verdict="RULED_OUT",
            why="Shot count must be positive.",
            quantities={"shots": str(shots)},
        )
    cap = math.log2(shots)
    q: dict[str, str] = {"shots": str(shots), "log2_shots_bits": f"{cap:.6f}"}
    if reported_bits is None:
        return PhysicsCheck(
            name="entropy ceiling",
            verdict="CONSISTENT",
            why="Sampling ceiling log2(shots) computed.",
            quantities=q,
        )
    if not math.isfinite(reported_bits) or reported_bits < -1e-9:
        return PhysicsCheck(
            name="entropy ceiling",
            verdict="RULED_OUT",
            why="Reported entropy must be finite and non-negative.",
            quantities={**q, "reported_bits": repr(reported_bits)},
        )
    q["reported_bits"] = f"{reported_bits:.6f}"
    if reported_bits > cap + 1e-9:
        return PhysicsCheck(
            name="entropy ceiling",
            verdict="RULED_OUT",
            why="Reported entropy exceeds empirical sampling ceiling log2(shots).",
            quantities=q,
        )
    return PhysicsCheck(
        name="entropy ceiling",
        verdict="CONSISTENT",
        why="Reported entropy does not exceed log2(shots).",
        quantities=q,
    )


# ---------------------------------------------------------------------------
# Classical GF(2) Wen-plaquette [[16,2,4]] stabilizer verifier (from osiris-qec)
# ---------------------------------------------------------------------------

WEN_L = 4
WEN_N = WEN_L * WEN_L  # 16 data qubits


def qidx(r: int, c: int, lattice_l: int = WEN_L) -> int:
    """Map periodic torus lattice coordinate (r, c) -> linear qubit index."""
    return (r % lattice_l) * lattice_l + (c % lattice_l)


def plaquette_support(r: int, c: int, lattice_l: int = WEN_L) -> tuple[int, ...]:
    """Return sorted 4-qubit support of plaquette (r, c) on the periodic torus."""
    return tuple(
        sorted(
            {
                qidx(r, c, lattice_l),
                qidx(r, c + 1, lattice_l),
                qidx(r + 1, c, lattice_l),
                qidx(r + 1, c + 1, lattice_l),
            }
        )
    )


def derive_wen_stabilizers(lattice_l: int = WEN_L) -> list[tuple[str, tuple[int, ...]]]:
    """Checkerboard plaquettes on the L x L torus: Z on (r+c) even, X on (r+c) odd."""
    stabs: list[tuple[str, tuple[int, ...]]] = []
    for r in range(lattice_l):
        for c in range(lattice_l):
            ptype = "Z" if (r + c) % 2 == 0 else "X"
            stabs.append((ptype, plaquette_support(r, c, lattice_l)))
    return stabs


@dataclass(frozen=True)
class Pauli:
    """Binary symplectic representation: x[i]=1 -> X on qubit i, z[i]=1 -> Z on qubit i."""

    x: tuple[int, ...]
    z: tuple[int, ...]

    @property
    def n_qubits(self) -> int:
        return len(self.x)

    @property
    def weight(self) -> int:
        return sum(1 for xi, zi in zip(self.x, self.z) if xi or zi)

    def commutes_with(self, other: "Pauli") -> bool:
        if len(self.x) != len(other.x):
            raise ValueError("Pauli operators must act on the same qubit count")
        symplectic = sum(
            (self.x[i] & other.z[i]) ^ (self.z[i] & other.x[i])
            for i in range(len(self.x))
        )
        return (symplectic % 2) == 0

    def multiply(self, other: "Pauli") -> "Pauli":
        if len(self.x) != len(other.x):
            raise ValueError("Pauli operators must act on the same qubit count")
        return Pauli(
            x=tuple(a ^ b for a, b in zip(self.x, other.x)),
            z=tuple(a ^ b for a, b in zip(self.z, other.z)),
        )


def pauli_from_support(ptype: str, support: tuple[int, ...], n_qubits: int = WEN_N) -> Pauli:
    """Construct pure-X or pure-Z Pauli operator on given qubit indices."""
    pt = ptype.upper()
    if pt not in ("X", "Z"):
        raise ValueError(f"Unsupported Pauli type: {ptype!r}")
    sup_set = set(support)
    x = tuple(1 if pt == "X" and i in sup_set else 0 for i in range(n_qubits))
    z = tuple(1 if pt == "Z" and i in sup_set else 0 for i in range(n_qubits))
    return Pauli(x=x, z=z)


def gf2_rank(rows: list[tuple[int, ...]] | list[list[int]]) -> int:
    """Compute exact rank of a binary matrix over GF(2) using pure Python."""
    if not rows:
        return 0
    ncols = len(rows[0])
    if ncols == 0:
        return 0
    mat = [list(int(bit) & 1 for bit in row) for row in rows]
    nrows = len(mat)
    rank = 0
    for col in range(ncols):
        piv = None
        for r in range(rank, nrows):
            if mat[r][col]:
                piv = r
                break
        if piv is None:
            continue
        mat[rank], mat[piv] = mat[piv], mat[rank]
        piv_row = mat[rank]
        for r in range(nrows):
            if r != rank and mat[r][col]:
                target = mat[r]
                for c in range(col, ncols):
                    target[c] ^= piv_row[c]
        rank += 1
    return rank


def stabilizer_group_rank(stabs: list[Pauli]) -> int:
    """Return GF(2) rank of stabilizer generators in symplectic 2N representation."""
    return gf2_rank([list(s.x + s.z) for s in stabs])


def all_pairs_commute(stabs: list[Pauli]) -> bool:
    """Return True iff every pair of stabilizers mutually commutes."""
    return all(
        stabs[i].commutes_with(stabs[j])
        for i in range(len(stabs))
        for j in range(i + 1, len(stabs))
    )


def stabilizer_membership(p: Pauli, stabs: list[Pauli]) -> bool:
    """Return True iff Pauli `p` lies in the group generated by `stabs` over GF(2)."""
    target = [int(b) & 1 for b in (p.x + p.z)]
    if not stabs:
        return not any(target)
    n_gen = len(stabs)
    gen_vecs = [list(int(b) & 1 for b in (s.x + s.z)) for s in stabs]
    nrows = len(target)
    # Augmented matrix [A^T | b] of size (2N) x (n_gen + 1)
    aug = [[gen_vecs[g][r] for g in range(n_gen)] + [target[r]] for r in range(nrows)]
    rank = 0
    for col in range(n_gen):
        piv = None
        for r in range(rank, nrows):
            if aug[r][col]:
                piv = r
                break
        if piv is None:
            continue
        aug[rank], aug[piv] = aug[piv], aug[rank]
        piv_row = aug[rank]
        for r in range(nrows):
            if r != rank and aug[r][col]:
                row_r = aug[r]
                for c in range(col, n_gen + 1):
                    row_r[c] ^= piv_row[c]
        rank += 1
    for r in range(nrows):
        if not any(aug[r][:n_gen]) and aug[r][n_gen]:
            return False
    return True


def verify_stabilizer_parity(pauli: Pauli, stabs: list[Pauli]) -> dict[str, Any]:
    """Compute deterministic GF(2) stabilizer syndrome for a Pauli error/operator."""
    syndrome = [0 if pauli.commutes_with(s) else 1 for s in stabs]
    return {
        "syndrome": syndrome,
        "trivial_syndrome": not any(syndrome),
        "in_stabilizer_group": stabilizer_membership(pauli, stabs),
        "capability_class": "deterministic_verification",
        "execution_mode": "CLASSICAL_SIMULATION",
    }


def verify_wen_plaquette_code(*, check_distance: bool = True) -> dict[str, Any]:
    """Verify [[16, 2, 4]] Wen-plaquette stabilizer algebra classically over GF(2)."""
    stabs_raw = derive_wen_stabilizers(WEN_L)
    paulis = [pauli_from_support(ptype, sup, WEN_N) for ptype, sup in stabs_raw]
    rank = stabilizer_group_rank(paulis)
    n_logical = WEN_N - rank
    commuting = all_pairs_commute(paulis)

    min_weight_le3: int | None = None
    if check_distance:
        for w in range(1, 4):
            for qubits in combinations(range(WEN_N), w):
                for mask in range(1, 1 << (2 * w)):
                    x = [0] * WEN_N
                    z = [0] * WEN_N
                    for k, q in enumerate(qubits):
                        if mask & (1 << (2 * k)):
                            x[q] = 1
                        if mask & (1 << (2 * k + 1)):
                            z[q] = 1
                    candidate = Pauli(tuple(x), tuple(z))
                    if all(candidate.commutes_with(s) for s in paulis) and not stabilizer_membership(
                        candidate, paulis
                    ):
                        min_weight_le3 = candidate.weight
                        break
                if min_weight_le3 is not None:
                    break
            if min_weight_le3 is not None:
                break

    reps = {
        "X_L_row0": pauli_from_support("X", tuple(qidx(0, c) for c in range(WEN_L)), WEN_N),
        "X_L_col0": pauli_from_support("X", tuple(qidx(r, 0) for r in range(WEN_L)), WEN_N),
        "Z_L_row0": pauli_from_support("Z", tuple(qidx(0, c) for c in range(WEN_L)), WEN_N),
        "Z_L_col0": pauli_from_support("Z", tuple(qidx(r, 0) for r in range(WEN_L)), WEN_N),
    }
    reps_valid = all(
        all(rep.commutes_with(s) for s in paulis) and not stabilizer_membership(rep, paulis)
        for rep in reps.values()
    )

    return {
        "n_data_qubits": WEN_N,
        "n_stabilizer_generators": len(paulis),
        "all_pairs_commute": commuting,
        "stabilizer_rank": rank,
        "n_logical_qubits_k": n_logical,
        "nontrivial_logical_weight_le3": min_weight_le3,
        "distance": 4 if (check_distance and min_weight_le3 is None) else min_weight_le3,
        "logical_representatives_valid": reps_valid,
        "capability_class": "deterministic_verification",
        "execution_mode": "CLASSICAL_SIMULATION",
    }
