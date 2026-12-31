"""Generate publication-grade 6-panel scientific dashboard for MQW 2026 OTOC results."""

from __future__ import annotations

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


ROOT = Path(__file__).resolve().parent.parent
ART = ROOT / "artifacts"
OUT_PNG = ROOT / "reports" / "otoc_analysis_dashboard.png"


def main() -> int:
    s1 = json.loads((ART / "exact_S1.json").read_text(encoding="utf-8"))
    s2 = json.loads((ART / "exact_S2.json").read_text(encoding="utf-8"))
    s3 = json.loads((ART / "exact_S3.json").read_text(encoding="utf-8"))
    mps = json.loads((ART / "calibration_S2_mps.json").read_text(encoding="utf-8"))
    pp = json.loads((ART / "calibration_S3_pauli_path.json").read_text(encoding="utf-8"))

    plt.rcParams.update({
        "figure.facecolor": "#0b1120",
        "axes.facecolor": "#111827",
        "axes.edgecolor": "#334155",
        "axes.labelcolor": "#e2e8f0",
        "text.color": "#e2e8f0",
        "xtick.color": "#94a3b8",
        "ytick.color": "#94a3b8",
        "grid.color": "#1e293b",
        "font.size": 9.5,
    })

    fig, axes = plt.subplots(2, 3, figsize=(16.5, 9.8), dpi=180)
    fig.suptitle(
        "MidQWest 2026 OTOC Challenge — Exact RTX 5070 Ti (complex128) Oracles & Approximation Calibration Labs",
        fontsize=14,
        fontweight="bold",
        color="#f8fafc",
        y=0.98,
    )

    # Panel A: S1 & S2 1D Chain Light-Cone Profiles
    ax = axes[0, 0]
    s2_q = [r["qubit"] for r in s2["values"]]
    s2_z = [r["expectation_z"] for r in s2["values"]]
    s1_q = [r["qubit"] for r in s1["values"]]
    s1_z = [r["expectation_z"] for r in s1["values"]]
    ax.axhline(0, color="#475569", lw=1, ls="--")
    ax.plot(s2_q, s2_z, "o-", color="#38bdf8", lw=2.2, ms=6, label="S2 (16q Haar 1D, butterfly q[0])")
    ax.plot(s1_q, s1_z, "s--", color="#fbbf24", lw=2.0, ms=6, label="S1 (4q disordered 1D, butterfly q[0])")
    ax.axvspan(-0.4, 8.5, color="#ef4444", alpha=0.08, label="S2 Scrambled Zone (q0..q8)")
    ax.set_title("A. Exact 1D Scrambling Light-Cones (S1 & S2)", fontweight="bold", color="#f8fafc")
    ax.set_xlabel("Probe Qubit Index q")
    ax.set_ylabel("Exact <Z_q>  (complex128)")
    ax.set_xticks(range(0, 16, 2))
    ax.grid(True, alpha=0.5)
    ax.legend(facecolor="#0f172a", edgecolor="#334155", fontsize=8)

    # Panel B: S3 5x5 Snake-Grid 2D Heatmap
    ax = axes[0, 1]
    grid = np.zeros((5, 5), dtype=np.float64)
    q_labels = np.zeros((5, 5), dtype=int)
    for r in s3["values"]:
        q = r["qubit"]
        row = q // 5
        col = (q % 5) if (row % 2 == 0) else (4 - (q % 5))
        grid[row, col] = r["expectation_z"]
        q_labels[row, col] = q
    vmax = max(abs(grid.min()), abs(grid.max()))
    im = ax.imshow(grid, cmap="RdBu_r", vmin=-vmax, vmax=vmax)
    for r_i in range(5):
        for c_i in range(5):
            qid = q_labels[r_i, c_i]
            val = grid[r_i, c_i]
            txt_col = "#f8fafc" if abs(val) >= 0.20 else "#0f172a"
            star = "★" if qid == 11 else ""
            ax.text(
                c_i, r_i, f"q{qid}{star}\n{val:+.3f}",
                ha="center", va="center", fontsize=7.8,
                fontweight="bold" if qid == 11 else "normal",
                color=txt_col,
            )
    cbar = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
    cbar.set_label("Exact <Z_q>", color="#e2e8f0")
    ax.set_title("B. Exact S3 (25q, 5×5 Snake Grid, ★ Butterfly q11)", fontweight="bold", color="#f8fafc")
    ax.set_xlabel("Grid Column")
    ax.set_ylabel("Grid Row")
    ax.set_xticks(range(5))
    ax.set_yticks(range(5))

    # Panel C: S2 MPS Bond-Dimension Convergence
    ax = axes[0, 2]
    chis = [r["bond_dim"] for r in mps]
    r2_mps = [r["r_squared"] for r in mps]
    smax_mps = [r["max_entropy_bits"] for r in mps]
    ax.plot(chis, r2_mps, "o-", color="#34d399", lw=2.4, ms=7, label="Pearson r² (vs exact)")
    ax.axhline(0.9, color="#fbbf24", ls=":", lw=1.3, label="90-pt threshold (r²=0.9)")
    ax.set_xscale("log", base=2)
    ax.set_xticks(chis)
    ax.set_xticklabels([str(c) for c in chis])
    ax.set_ylim(0.45, 1.03)
    ax.set_title("C. S2 MPS Convergence vs Bond Dimension χ", fontweight="bold", color="#f8fafc")
    ax.set_xlabel("MPS Bond Dimension χ")
    ax.set_ylabel("Pearson r²", color="#34d399")
    ax.grid(True, alpha=0.5)
    ax2 = ax.twinx()
    ax2.plot(chis, smax_mps, "s--", color="#c084fc", lw=1.8, ms=5, label="Peak Entanglement S_max (bits)")
    ax2.set_ylabel("Max Bond Entropy S_max (bits)", color="#c084fc")
    ax2.tick_params(axis="y", colors="#c084fc")
    ax2.spines["right"].set_color("#c084fc")
    lines1, labels1 = ax.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax.legend(lines1 + lines2, labels1 + labels2, loc="lower right", facecolor="#0f172a", edgecolor="#334155", fontsize=7.8)

    # Panel D: S3 Pauli-Path Threshold Convergence
    ax = axes[1, 0]
    thrs = [r["threshold"] for r in pp]
    r2_pp = [r["r_squared"] for r in pp]
    peaks = [r["max_peak_paulis"] for r in pp]
    ax.plot(thrs, r2_pp, "o-", color="#f472b6", lw=2.4, ms=7, label="Pearson r² (vs exact 25q)")
    ax.axhline(0.9, color="#fbbf24", ls=":", lw=1.3, label="90-pt threshold (r²=0.9)")
    ax.set_xscale("log")
    ax.invert_xaxis()
    ax.set_ylim(0.20, 1.03)
    ax.set_title("D. S3 Symplectic Pauli-Path vs Threshold ε", fontweight="bold", color="#f8fafc")
    ax.set_xlabel("Truncation Threshold ε (tighter →)")
    ax.set_ylabel("Pearson r²", color="#f472b6")
    ax.grid(True, alpha=0.5)
    ax2 = ax.twinx()
    ax2.plot(thrs, peaks, "^--", color="#60a5fa", lw=1.8, ms=6, label="Peak Pauli Strings")
    ax2.set_yscale("log")
    ax2.set_ylabel("Peak Pauli Strings (log)", color="#60a5fa")
    ax2.tick_params(axis="y", colors="#60a5fa")
    ax2.spines["right"].set_color("#60a5fa")
    lines1, labels1 = ax.get_legend_handles_labels()
    lines2, labels2 = ax2.get_legend_handles_labels()
    ax.legend(lines1 + lines2, labels1 + labels2, loc="lower left", facecolor="#0f172a", edgecolor="#334155", fontsize=7.8)

    # Panel E: S3 Exact GPU vs Best Pauli-Path (thr=0.002) Scatter
    ax = axes[1, 1]
    exact_s3_vals = np.array([r["expectation_z"] for r in s3["values"]])
    pp_best = np.array(pp[-1]["predictions"])
    lim = max(abs(exact_s3_vals).max(), abs(pp_best).max()) * 1.12
    ax.plot([-lim, lim], [-lim, lim], "--", color="#64748b", lw=1.4, label="Ideal y = x")
    ax.scatter(exact_s3_vals, pp_best, c="#38bdf8", edgecolor="#0f172a", s=65, zorder=3, label="25 qubits (thr=0.002)")
    ax.set_xlim(-lim, lim)
    ax.set_ylim(-lim, lim)
    ax.set_title(
        f"E. S3 Exact 25q GPU vs Pauli-Path (r²={pp[-1]['r_squared']:.5f})",
        fontweight="bold",
        color="#f8fafc",
    )
    ax.set_xlabel("Exact RTX 5070 Ti <Z_q> (complex128)")
    ax.set_ylabel("Symplectic Pauli-Path <Z_q> (ε=0.002)")
    ax.grid(True, alpha=0.5)
    ax.text(
        0.05, 0.88,
        f"r = {pp[-1]['pearson_r']:+.5f}\nRMSE = {pp[-1]['rmse']:.5f}\nPeak = {pp[-1]['max_peak_paulis']:,} Paulis",
        transform=ax.transAxes,
        bbox=dict(boxstyle="round,pad=0.4", facecolor="#0f172a", edgecolor="#334155"),
        fontsize=8.3,
    )
    ax.legend(loc="lower right", facecolor="#0f172a", edgecolor="#334155", fontsize=8)

    # Panel F: Full 3,000-Point Challenge Map & $30 Coupon Plan
    ax = axes[1, 2]
    probs = ["S1\n(4q)", "S2\n(16q)", "S3\n(25q)", "G1\n(30q)", "G2\n(36q)", "G3\n(36q)", "G4\n(38q)"]
    pts = [100, 100, 100, 300, 600, 800, 1000]
    colors = ["#22c55e", "#22c55e", "#22c55e", "#38bdf8", "#818cf8", "#f472b6", "#fb923c"]
    bars = ax.bar(probs, pts, color=colors, edgecolor="#0f172a", lw=1.2)
    notes = ["EXACT\n$0", "EXACT\n$0", "EXACT\n$0", "gpu/\nmps\n~$4.5", "mps\n.gpu\n~$7.5", "pauli\n-path\n~$6.0", "pauli+\nmps\n~$10"]
    for b, note in zip(bars, notes):
        ax.text(
            b.get_x() + b.get_width() / 2,
            b.get_height() + 25,
            note,
            ha="center", va="bottom", fontsize=7.6, color="#e2e8f0",
        )
    ax.set_ylim(0, 1220)
    ax.set_title("F. Challenge Points (3,000) & $30 Coupon Plan", fontweight="bold", color="#f8fafc")
    ax.set_ylabel("Maximum Problem Points")
    ax.grid(True, axis="y", alpha=0.5)
    ax.text(
        0.04, 0.85,
        "Green = Solved EXACT locally (300/300 ready)\nColored = Hidden BlueQubit (Dry-Run Armed, ~USD 28 / 30)",
        transform=ax.transAxes,
        bbox=dict(boxstyle="round,pad=0.35", facecolor="#0f172a", edgecolor="#334155"),
        fontsize=7.8,
    )

    plt.tight_layout(rect=[0, 0, 1, 0.95])
    OUT_PNG.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT_PNG, dpi=180, facecolor=fig.get_facecolor())
    plt.close(fig)
    print(f"Saved dashboard: {OUT_PNG}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
