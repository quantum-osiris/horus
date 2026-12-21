# Topology-Native Spanning-Tree GHZ Preparation and Distance-7 Repetition-Code Memory on IBM Heron r2 Processors

**Authors:** OSIRIS / DNA-Lang Research Program  
**Date:** 2026-12-14  
**Evidence Class:** `HARDWARE_ATTESTED` (Zero postselection; RFC 8785 write-ahead preregistered)  
**Audit Receipt:** `docs/CAMPAIGNS_AB_G1_G8_AUDIT.json`  

---

## Abstract

We report two write-ahead preregistered, hardware-attested experiments executed on 156-qubit IBM Heron r2 processors (`ibm_kingston`, `ibm_marrakesh`, `ibm_fez`). **Campaign A** evaluates a $2 \times 2$ factorial design ($N = 15$ interleaved trial blocks, $4{,}096$ shots/PUB, $136.0\text{ s}$ total QPU time) comparing an unconstrained log-depth 8-qubit GHZ baseline (`31–37` native CZ gates on matched layouts; `13` CZs when unconstrained) against a `dnalang-core`-compiled, topology-native `7`-CZ spanning-tree circuit with and without native XY4 dynamical decoupling (`X–RZ(π)–X–RZ(−π)`). Pooled across all three backends, the combined treatment improves the 8-qubit GHZ fidelity witness lower bound $F_W = \frac{1}{2}(P_Z + \langle X^{\otimes 8}\rangle)$ by $\Delta F_W = +0.0877$ ($95\%$ bootstrap CI $[+0.0697, +0.1047]$, exact two-sided sign-flip $p = 6.10 \times 10^{-5}$, Cohen's $d_z = 2.46$). Factorial decomposition isolates the entire gain to SWAP-free spanning-tree compilation ($\Delta F_W(B - A) = +0.0915$, $95\%$ CI $[+0.0736, +0.1083]$, $p = 6.10 \times 10^{-5}$), whereas XY4 dynamical decoupling yields no statistically significant gain on these shallow depth-$13$–$15$ circuits ($\Delta F_W(D - B) = -0.0039$, $p = 0.0718$). Cross-window diagnostics on `ibm_marrakesh` (`07:08 UTC` vs. `07:33 UTC`) further isolate an unannounced $22.7\%$ transient Z-disagreement on edge `(111, 98)` (`q98` $P(1) = 0.5764$), underscoring the necessity of contemporaneous interleaved controls. **Campaign B** executes a prospective $d \in \{3, 5, 7\}$ no-reset bit-flip repetition code across $R \in \{1, 3, 5, 7, 9\}$ rounds ($52$ PUBs, $212{,}992$ shots, $60\text{ s}$ QPU time) on `ibm_kingston` (`dcfpn8l97ukc738u8umg`) with $0.17\%$ 16-CZ echo sentinel drift. Logical bit-flip error rates decrease monotonically from $0.010874$ ($d=3$) to $0.003156$ ($d=5$) to $0.000934$ ($d=7$)—$5.9\times$ below the matched unencoded 1-qubit control ($0.005518$)—with suppression factors $\Lambda_{3\to 5} = 3.4455$ ($95\%$ CI $[2.6284, 4.9747]$) and $\Lambda_{5\to 7} = 3.3790$ ($95\%$ CI $[2.5000, 6.2857]$).

---

## 1. Methods

### 1.1 Write-Ahead Preregistration & Cryptographic Provenance
All experiments followed the `PREPARE → TRANSPILE → VERIFY → FREEZE → AUTHORIZE → DISPATCH → COLLECT → SEAL → ANALYZE` lifecycle. Prior to hardware submission, logical circuits, transpiled ISA `.qpy` bundles, OpenQASM 3.0 exports, backend calibration snapshots, and acceptance criteria were canonicalized under RFC 8785 (JCS) and SHA-256 locked:
- **Triad Baseline Lock (`heron_triad_preregistration_lock.json`):** `d8faf9c55702af5179163fa6485798eb5a5f328086903232c9d467a1a58d392a`
- **Campaign A Lock (`campaign_a_preregistration_lock.json`):** `4295e26a6c981c929eed9c4d347b689cdb3774dc85d67a5d5b0c4774e1a2b8e6`
- **Campaign B Lock (`rep7_preregistration_lock_kingston.json`):** `d2ac3f412b300b0b8c73e3e160cc6c4d113c5874d7159345704a66b997734c9d`

Immediately upon `SamplerV2` completion, native per-shot bitstrings (`get_bitstrings()` per classical register) were saved without postselection to `.json.gz` archives and SHA-256 sealed before statistical analysis.

### 1.2 Campaign A: DNA-Lang Spanning-Tree Synthesis & $2 \times 2$ Factorial Design
For each Heron r2 backend, live `target["cz"]` and `target["measure"]` calibration errors were extracted to select an outlier-free connected 8-qubit subgraph and a minimum-error rooted spanning tree (`extract_topology_and_spanning_tree`). The 7-CZ GHZ preparation was expressed in DNA-Lang (`dnalang-core` `parse` $\to$ `check` $\to$ `lower_and_verify_pcid` with `CalibrationSnapshot`), lowered to OpenQASM 3.0, verified via ideal `Statevector` simulation ($P_Z = 1.0$, $\langle X^{\otimes 8}\rangle = 1.0$), and transpiled with `optimization_level=3` onto the matched 8-qubit layout. Native XY4 dynamical decoupling was inserted via `ALAPScheduleAnalysis` and `PadDynamicalDecoupling` using `[X, RZ(π), X, RZ(−π), X, RZ(π), X, RZ(−π)]` with `[0.125, 0.25, 0, 0, 0.25, 0.25, 0, 0, 0.125]` spacing and `pulse_alignment=16`. Five randomized-order blocks of all four arms (`A`: 13-CZ baseline, no DD; `B`: 7-CZ tree, no DD; `C`: 13-CZ baseline, XY4; `D`: 7-CZ tree, XY4) were interleaved in a single 40-PUB job per backend ($4{,}096$ shots/PUB).

### 1.3 Campaign B: Distance-3, 5, 7 Repetition Code on `ibm_kingston`
A contiguous 13-qubit linear chain (`[57,67,68,69,78,89,88,87,97,107,106,105,117]`, mean 2Q error $0.001596$, max readout error $0.016113$) was selected on `ibm_kingston`. We executed $52$ PUBs at $4{,}096$ uniform shots ($212{,}992$ total shots): $40$ no-reset `rep7` PUBs ($R \in \{1,3,5,7,9\}$, logical seed $\in \{0,1\}$, $4$ randomized gauge blocks), $10$ matched unencoded 1-qubit controls on `q[6]`, and $2$ bracketing 16-CZ echo sentinels (`echo_pre_16cz`, `echo_post_16cz`). Sub-chain parities $s_r = m_r \oplus m_{r-1}$ were decoded via frozen space-time majority vote over $d \in \{3, 5, 7\}$.

---

## 2. Results

### 2.1 Campaign A: Cross-Baseline & Factorial Comparison

\begin{table}[h]
\centering
\caption{Campaign A hardware telemetry, native CZ/depth counts, and 8-qubit GHZ fidelity witness lower bounds ($F_W$) across IBM Heron r2 processors ($4{,}096$ shots/PUB).}
\label{tab:campaign_a}
\begin{tabular}{llccccccc}
\hline
Backend & Job ID & Layout & Triad 13-CZ & Arm A (CZ/D) & Arm B (CZ/D) & Arm C $F_W$ & Arm D $F_W$ & $\Delta F_W (D-A)$ \\
\hline
\texttt{ibm\_kingston} & \texttt{dcfpkk7amn1s73at9tng} & \texttt{[1..5,16,22,23]} & 0.8319 & 0.8150 (31/45) & \textbf{0.8592} (7/13) & 0.8021 & 0.8552 & +0.0402 \\
\texttt{ibm\_fez} & \texttt{dcfpmi0m0k8s738o6jn0} & \texttt{[91,92,98,109..112,118]} & 0.7883 & 0.7010 (37/53) & \textbf{0.8204} (7/15) & 0.7106 & 0.8116 & +0.1106 \\
\texttt{ibm\_marrakesh} & \texttt{dcfpm3famn1s73ata07g} & \texttt{[98,107..111,118,129]} & 0.8091 & 0.5632 (34/50) & \textbf{0.6741} (7/14) & 0.5538 & 0.6754 & +0.1122 \\
\hline
\end{tabular}
\end{table}

Pooled across all $n = 15$ paired blocks:
- **Combined ($D - A$):** $+0.087671$, $95\%$ CI $[+0.069669, +0.104697]$, $d_z = 2.4626$, exact two-sided sign-flip $p = 6.1035 \times 10^{-5}$.
- **Topology Only ($B - A$):** $+0.091545$, $95\%$ CI $[+0.073584, +0.108344]$, $d_z = 2.5667$, exact $p = 6.1035 \times 10^{-5}$.
- **XY4 DD Only ($C - A$):** $-0.004232$, $95\%$ CI $[-0.011369, +0.002531]$, exact $p = 0.2754$.
- **XY4 DD on Tree ($D - B$):** $-0.003874$, $95\%$ CI $[-0.007487, +0.000041]$, exact $p = 0.0718$.

### 2.2 `ibm_marrakesh` Transient Drift Isolation (`07:08 UTC` vs. `07:33 UTC`)
At `07:08 UTC` (`dcfpbmgm0k8s738o5uug`, 13-CZ SabreLayout), `ibm_marrakesh` achieved $F_W = 0.8091$ on `[98, 107, 108, 109, 110, 111, 118, 129]`. Twenty-five minutes later (`07:33 UTC`, `dcfpm3famn1s73ata07g`), the same physical qubits yielded $F_W = 0.6741$ for Arm B ($Z_{\text{pop}} = 0.6848$, $\langle X^{\otimes 8}\rangle = 0.6635$). Bitstring-level edge diagnostics across all $20{,}480$ Arm B Z-basis shots isolate a localized $22.70\%$ Z-disagreement on edge `(111, 98)` ($P(Z_{111} \neq Z_{98}) = 0.2270$, with `q98` marginal $P(1) = 0.5764$ vs. $0.4802$–$0.4924$ on all other qubits), while the remaining six tree edges maintained $2.29\%$–$4.02\%$ disagreement.

### 2.3 Campaign B: Repetition-Code Distance Scaling on `ibm_kingston`

\begin{table}[h]
\centering
\caption{Campaign B (`dcfpn8l97ukc738u8umg`, `ibm_kingston`, $60\text{ s}$ QPU) logical bit-flip error rates and defect rates across $R \in \{1,3,5,7,9\}$. Echo sentinels: pre $= 0.9644$, post $= 0.9661$ ($\Delta = 0.0017$).}
\label{tab:campaign_b}
\begin{tabular}{cccccc}
\hline
Rounds $R$ & Unencoded ($q_6$) & $d=3$ Error & $d=5$ Error & $d=7$ Error & $d=7$ Defect Rate \\
\hline
1 & 0.004395 & 0.000966 & 0.000076 & 0.000000 & 0.049110 \\
3 & 0.004272 & 0.004252 & 0.000702 & 0.000214 & 0.052101 \\
5 & 0.006592 & 0.011790 & 0.002731 & 0.000519 & 0.054300 \\
7 & 0.006104 & 0.016622 & 0.005219 & 0.001587 & 0.053686 \\
9 & 0.006226 & 0.020742 & 0.007050 & 0.002350 & 0.052829 \\
\hline
\textbf{Pooled} & \textbf{0.005518} & \textbf{0.010874} & \textbf{0.003156} & \textbf{0.000934} & — \\
\hline
\end{tabular}
\end{table}

Distance-scaling suppression factors are $\Lambda_{3\to 5} = 3.4455$ ($95\%$ CI $[2.6284, 4.9747]$) and $\Lambda_{5\to 7} = 3.3790$ ($95\%$ CI $[2.5000, 6.2857]$), with two-sided exact sign-flip $p = 0.0625$ ($5/5$ rounds positive) for $d_3 - d_5$, $d_5 - d_7$, and $\text{unencoded} - d_7$.

---

## 3. Limitations & Scope Boundaries
1. **Repetition Code Scope:** A 1D bit-flip repetition code suppresses classical $X$-type memory errors only; it does not correct phase-flip ($Z$) errors or establish a general fault-tolerance threshold for 2D surface/qLDPC codes.
2. **Unencoded Control Duration:** `optimization_level=1` stripped identity gates from `unenc_R*` controls ($2{,}180\text{ ns}$ vs. $4{,}624$–$24{,}176\text{ ns}$ for `rep7`), making the unencoded control a conservative lower bound on single-qubit idle error.
3. **Artifact Integrity:** All 15 SHA-256 and RFC 8785 verification checks passed (`docs/CAMPAIGNS_AB_G1_G8_AUDIT.json`). Raw shot archives: `ibm_kingston_raw_shots.json.gz` (`1b896b7f...`), `ibm_marrakesh_raw_shots.json.gz` (`594856ca...`), `ibm_fez_raw_shots.json.gz` (`009dafd1...`), and `rep7_kingston_raw_shots.json.gz` (`269af925...`).
