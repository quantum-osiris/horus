package org.horus.app

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import java.util.Locale

enum class QuantumExecutionTier(val badge: String, val subtitle: String) {
    TIER_1_SIM("1 · Sim (Free)", "Deterministic in-app statevector & projective branch engine (hardware=false)"),
    TIER_2_DRY_RUN("2 · Dry Run", "Target ISA transpilation & coupling layout check (0 QPU credits)"),
    TIER_3_CAPSULE("3 · QPU Capsule", "Unsigned RFC 8785 Execution Capsule staged for local Ed25519 countersigning"),
}

enum class QuantumBackendTarget(val title: String, val isaSummary: String) {
    IBM_FEZ("ibm_fez (156Q Heron r2 · Heavy-Hex)", "{cz, id, rx, rz, rzz, sx, x} · Heavy-Hex degree-2/3"),
    IONQ_ARIA("ionq_aria (QCCD · All-to-All)", "{gpi, gpi2, ms, zz} · All-to-All trapped-ion ring"),
    BLUEQUBIT_CPU("BlueQubit CPU / MPS (34Q+)", "OpenQASM 2.0/3.0 · Matrix Product State tensor contraction"),
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ExecutionTierAndCapsuleBar(
    result: HorusQuantumEngine.QuantumSimulationResult,
    optimization: HorusQuantumOptimizer.OptimizationReport,
    matrix: HorusQuantumOptimizer.BackendMatrixComparison,
) {
    val context = LocalContext.current
    var tierIdx by rememberSaveable { mutableIntStateOf(0) }
    var targetIdx by rememberSaveable { mutableIntStateOf(0) }
    val activeTier = QuantumExecutionTier.entries[tierIdx.coerceIn(0, QuantumExecutionTier.entries.lastIndex)]
    val activeTarget = QuantumBackendTarget.entries[targetIdx.coerceIn(0, QuantumBackendTarget.entries.lastIndex)]

    Surface(
        shape = RoundedCornerShape(16.dp),
        color = HorusPalette.BgCard,
        border = BorderStroke(1.dp, HorusPalette.BorderAccent),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column {
            // Neon Quantum Agent Lab accent bar
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(3.dp)
                    .background(
                        Brush.horizontalGradient(
                            listOf(
                                HorusPalette.AccentCyan,
                                HorusPalette.VerifiedGreen,
                                HorusPalette.ResearchViolet,
                            )
                        )
                    ),
            )
            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    StatusBadge("DEPTH ${optimization.baseline.depth}", HorusPalette.AccentCyan)
                    StatusBadge(
                        "${result.circuit.numQubits}Q / ${matrix.logical2Q}×2Q" +
                            if (matrix.logical3Q > 0) " / ${matrix.logical3Q}×CCX" else "",
                        HorusPalette.VerifiedGreen,
                    )
                    StatusBadge("FITNESS ${"%.2f".format(Locale.US, optimization.searchBest.fitness)}", HorusPalette.ResearchViolet)
                    StatusBadge("SHA-256: ${result.receipt.qasmSha256.take(8)}…", HorusPalette.WarningAmber)
                }

                Row(
                    modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    QuantumExecutionTier.entries.forEachIndexed { idx, tier ->
                        FilterChip(
                            selected = idx == tierIdx,
                            onClick = { tierIdx = idx },
                            label = { Text(tier.badge, fontSize = 11.5.sp, fontWeight = FontWeight.SemiBold) },
                            modifier = Modifier.testTag("exec_tier_${idx + 1}"),
                        )
                    }
                }

                Row(
                    modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    QuantumBackendTarget.entries.forEachIndexed { idx, tgt ->
                        FilterChip(
                            selected = idx == targetIdx,
                            onClick = { targetIdx = idx },
                            label = { Text(tgt.title, fontSize = 11.sp) },
                            modifier = Modifier.testTag("backend_target_$idx"),
                        )
                    }
                }

                Text(activeTier.subtitle, fontSize = 11.5.sp, color = HorusPalette.TextSecondary)

                if (activeTier == QuantumExecutionTier.TIER_2_DRY_RUN) {
                    val native2Q = when (activeTarget) {
                        QuantumBackendTarget.IBM_FEZ -> matrix.heronNative2Q
                        QuantumBackendTarget.IONQ_ARIA -> matrix.qccdNative2Q
                        QuantumBackendTarget.BLUEQUBIT_CPU -> matrix.logical2Q + matrix.logical3Q * 6
                    }
                    val swaps = if (activeTarget == QuantumBackendTarget.IBM_FEZ) matrix.heronSwaps else 0
                    Surface(
                        shape = RoundedCornerShape(10.dp),
                        color = HorusPalette.BgCode,
                        border = BorderStroke(1.dp, HorusPalette.VerifiedGreen.copy(alpha = 0.45f)),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Text(
                                "ISA DRY-RUN VERIFIED · ${activeTarget.title}",
                                fontFamily = FontFamily.Monospace,
                                fontWeight = FontWeight.Bold,
                                fontSize = 11.5.sp,
                                color = HorusPalette.VerifiedGreen,
                            )
                            Text("Basis ISA: ${activeTarget.isaSummary}", fontFamily = FontFamily.Monospace, fontSize = 10.5.sp, color = HorusPalette.TextSecondary)
                            Text(
                                "Transpiled 2Q: $native2Q · Routing SWAPs: $swaps · QPU cost: \$0.00 (local ISA check)",
                                fontFamily = FontFamily.Monospace,
                                fontSize = 10.5.sp,
                                color = HorusPalette.AccentCyan,
                            )
                        }
                    }
                } else if (activeTier == QuantumExecutionTier.TIER_3_CAPSULE) {
                    val capsuleId = result.receipt.qasmSha256.take(16)
                    val cliCmd = "npx @quantum-osiris/cli run --capsule capsule_$capsuleId.jcs.json --backend ${activeTarget.name.lowercase(Locale.US)}"
                    Surface(
                        shape = RoundedCornerShape(10.dp),
                        color = HorusPalette.BgCode,
                        border = BorderStroke(1.dp, HorusPalette.WarningAmber.copy(alpha = 0.55f)),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                            Text(
                                "FAIL-CLOSED GOVERNANCE: PRIVILEGED_CAPSULE_REQUIRES_TRUSTED_SIGNATURE",
                                fontFamily = FontFamily.Monospace,
                                fontWeight = FontWeight.Bold,
                                fontSize = 11.sp,
                                color = HorusPalette.WarningAmber,
                            )
                            Text(
                                "Unsigned mobile/browser Execution Capsules never hold QPU credentials. Countersign locally with your Ed25519 operator key via OSIRIS CLI Worker:",
                                fontSize = 11.sp,
                                color = HorusPalette.TextSecondary,
                            )
                            Text(cliCmd, fontFamily = FontFamily.Monospace, fontSize = 11.sp, color = HorusPalette.VerifiedGreen)
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                TextButton(onClick = { copyToClipboard(context, "OSIRIS Capsule CLI", cliCmd) }) {
                                    Text("Copy CLI Command", fontSize = 11.5.sp)
                                }
                                TextButton(onClick = { copyToClipboard(context, "OpenQASM 3.0", result.circuit.openQasm3) }) {
                                    Text("Copy .qasm for BlueQubit", fontSize = 11.5.sp)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
fun FaultInjectionVsControlCard(circuit: HorusQuantumEngine.ParsedCircuit) {
    var presetIdx by rememberSaveable { mutableIntStateOf(2) } // Default X on q1 (AdaptiveQEC middle wire)
    val preset = HorusQuantumOptimizer.FaultPreset.entries[presetIdx.coerceIn(0, HorusQuantumOptimizer.FaultPreset.entries.lastIndex)]

    val report = remember(circuit, preset) {
        if (circuit.numQubits > HorusQuantumEngine.MAX_LOCAL_QUBITS) null
        else HorusQuantumOptimizer.runFaultVsControlExperiment(circuit, preset, shots = 1024, seed = 42)
    } ?: return

    SectionCard(
        title = "Syndrome Fault-Injection vs Matched Control",
        subtitle = "Side-by-side fault channel vs zero-fault baseline (${circuit.numQubits}Q)",
        badge = "RECOVERY ${"%.0f".format(Locale.US, report.injectedDataRecoveryPct)}%",
        badgeColor = if (report.injectedDataRecoveryPct >= 95.0) HorusPalette.VerifiedGreen else HorusPalette.WarningAmber,
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            HorusQuantumOptimizer.FaultPreset.entries.forEachIndexed { idx, p ->
                FilterChip(
                    selected = idx == presetIdx,
                    onClick = { presetIdx = idx },
                    label = { Text(p.label, fontSize = 11.5.sp) },
                    modifier = Modifier.testTag("fault_preset_${p.name.lowercase(Locale.US)}"),
                )
            }
        }

        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
            Surface(
                modifier = Modifier.weight(1f),
                shape = RoundedCornerShape(12.dp),
                color = HorusPalette.BgElevated,
                border = BorderStroke(1.dp, HorusPalette.AccentCyan.copy(alpha = 0.4f)),
            ) {
                Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    Text("INJECTED (${preset.label})", fontSize = 10.5.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.AccentCyan)
                    Text("|${report.injectedTopBitstring}⟩", fontSize = 15.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Monospace, color = HorusPalette.TextPrimary)
                    Text("Syndrome: |${report.injectedSyndromeBits}⟩", fontSize = 11.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.WarningAmber)
                    Text("Data |0…0⟩: ${"%.1f".format(Locale.US, report.injectedDataRecoveryPct)}%", fontSize = 11.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.VerifiedGreen)
                }
            }
            Surface(
                modifier = Modifier.weight(1f),
                shape = RoundedCornerShape(12.dp),
                color = HorusPalette.BgElevated,
                border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
            ) {
                Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    Text("MATCHED CONTROL (0 Fault)", fontSize = 10.5.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.TextMuted)
                    Text("|${report.controlTopBitstring}⟩", fontSize = 15.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Monospace, color = HorusPalette.TextPrimary)
                    Text("Syndrome: |${report.controlSyndromeBits}⟩", fontSize = 11.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.TextSecondary)
                    Text("Data |0…0⟩: ${"%.1f".format(Locale.US, report.controlDataRecoveryPct)}%", fontSize = 11.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.VerifiedGreen)
                }
            }
        }

        Text(report.explanation, fontSize = 11.5.sp, color = HorusPalette.TextSecondary)
    }
}

@Composable
fun PassOrderingOptimizerCard(
    report: HorusQuantumOptimizer.OptimizationReport,
    onForkOptimizedQasm: (String) -> Unit,
) {
    var show3WayLens by rememberSaveable { mutableStateOf(false) }

    SectionCard(
        title = "Seeded Pass-Ordering Optimizer & 3-Way Lens",
        subtitle = "Fitness = 10·N2q + 20·N3q + depth + 0.01·Nops · merkle:${report.merklePrefix}…",
        badge = report.equivalenceStatus,
        badgeColor = if (report.equivalenceStatus == "UNITARY_EQUIVALENT") HorusPalette.VerifiedGreen else HorusPalette.WarningAmber,
    ) {
        val rows = listOf(report.baseline, report.fixedPipeline, report.searchBest)
        for (r in rows) {
            val isBest = r === report.searchBest
            Surface(
                shape = RoundedCornerShape(10.dp),
                color = if (isBest) HorusPalette.VerifiedGreen.copy(alpha = 0.10f) else HorusPalette.BgElevated,
                border = BorderStroke(1.dp, if (isBest) HorusPalette.VerifiedGreen.copy(alpha = 0.45f) else HorusPalette.BorderSubtle),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(Modifier.padding(9.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text(r.label, fontWeight = FontWeight.SemiBold, fontSize = 12.sp, color = HorusPalette.TextPrimary)
                        Text(
                            "Fit ${"%.2f".format(Locale.US, r.fitness)}",
                            fontFamily = FontFamily.Monospace,
                            fontWeight = FontWeight.Bold,
                            fontSize = 12.sp,
                            color = if (isBest) HorusPalette.VerifiedGreen else HorusPalette.AccentCyan,
                        )
                    }
                    Text(
                        "Depth ${r.depth} · 2Q=${r.count2Q} · 3Q=${r.count3Q} · Ops=${r.totalOps}",
                        fontFamily = FontFamily.Monospace,
                        fontSize = 11.sp,
                        color = HorusPalette.TextSecondary,
                    )
                    Text("Passes: ${r.passesDescription}", fontSize = 10.5.sp, color = HorusPalette.TextMuted)
                }
            }
        }

        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            FilledTonalButton(
                onClick = { onForkOptimizedQasm(report.searchBest.emittedQasm) },
                modifier = Modifier.testTag("ide_fork_optimized_qasm_button"),
            ) {
                Text("Fork Optimized QASM", fontSize = 11.5.sp)
            }
            OutlinedButton(onClick = { show3WayLens = !show3WayLens }) {
                Text(if (show3WayLens) "Hide 3-Way Lens" else "3-Way Lens IR Diff", fontSize = 11.5.sp)
            }
        }

        if (show3WayLens) {
            Surface(
                shape = RoundedCornerShape(10.dp),
                color = HorusPalette.BgCode,
                border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(
                        "Certified rewrites: ${report.certifiedRewrites} ops removed · max |ΔP| = ${"%.2e".format(Locale.US, report.maxProbabilityDrift)}",
                        fontFamily = FontFamily.Monospace,
                        fontSize = 11.sp,
                        color = HorusPalette.AccentCyan,
                    )
                    Text(
                        report.searchBest.emittedQasm,
                        fontFamily = FontFamily.Monospace,
                        fontSize = 11.sp,
                        color = HorusPalette.VerifiedGreen,
                        modifier = Modifier.horizontalScroll(rememberScrollState()),
                    )
                }
            }
        }
    }
}

@Composable
fun ThreeColumnDecisionMatrixCard(
    result: HorusQuantumEngine.QuantumSimulationResult,
    heronP2: Float,
    onHeronP2Change: (Float) -> Unit,
    matrix: HorusQuantumOptimizer.BackendMatrixComparison,
) {
    val context = LocalContext.current

    SectionCard(
        title = "3-Column Backend Decision Matrix",
        subtitle = "Statevector (Ideal) vs IBM Heron r2 (Heavy-Hex) vs QCCD Trapped-Ion (All-to-All)",
        badge = "p2=${"%.4f".format(Locale.US, heronP2)}",
        badgeColor = HorusPalette.ResearchViolet,
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text("Heron p2", fontSize = 11.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.TextMuted)
            Slider(
                value = heronP2,
                onValueChange = onHeronP2Change,
                valueRange = 0.001f..0.016f,
                modifier = Modifier.weight(1f).testTag("matrix_heron_p2_slider"),
            )
            TextButton(onClick = { onHeronP2Change(0.006f) }) {
                Text("0.006", fontSize = 11.sp, fontFamily = FontFamily.Monospace)
            }
        }

        Surface(
            shape = RoundedCornerShape(12.dp),
            color = HorusPalette.BgCode,
            border = BorderStroke(1.dp, HorusPalette.BorderSubtle),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                MatrixRowHeader()
                HorizontalDivider(color = HorusPalette.BorderSubtle)
                MatrixDataRow("Provenance", "SIM_MEASURED", "ANALYTIC_MODEL", "ANALYTIC_MODEL", HorusPalette.AccentCyan)
                MatrixDataRow(
                    "Native 2Q",
                    "${matrix.logical2Q} (+${matrix.logical3Q} CCX)",
                    "${matrix.heronNative2Q}",
                    "${matrix.qccdNative2Q}",
                    HorusPalette.TextPrimary,
                )
                MatrixDataRow("Routing SWAPs", "0", "${matrix.heronSwaps}", "${matrix.qccdSwaps}", HorusPalette.WarningAmber)
                MatrixDataRow(
                    "1 - Survival",
                    "0.0%",
                    "${"%.1f".format(Locale.US, matrix.heronFailurePct)}%",
                    "${"%.1f".format(Locale.US, matrix.qccdFailurePct)}%",
                    HorusPalette.ErrorRose,
                )
                MatrixDataRow(
                    "Bhattacharyya",
                    "1.000",
                    "%.3f".format(Locale.US, matrix.heronOverlap),
                    "%.3f".format(Locale.US, matrix.qccdOverlap),
                    HorusPalette.VerifiedGreen,
                )
                MatrixDataRow(
                    "Est. Cost (USD)",
                    "\$0.00",
                    "\$${"%.2f".format(Locale.US, matrix.heronCostUsd)}",
                    "\$${"%.0f".format(Locale.US, matrix.qccdCostUsd)} (${"%.1f".format(Locale.US, matrix.qccdHqc)} HQC)",
                    HorusPalette.TextSecondary,
                )
            }
        }

        Row(horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
            Text(
                "d=3 surface-code logical cycle err (QCCD p2=0.15%): ${"%.4f".format(Locale.US, matrix.qccdSurfaceCodeCycleErr)}",
                fontSize = 10.5.sp,
                fontFamily = FontFamily.Monospace,
                color = HorusPalette.TextMuted,
                modifier = Modifier.weight(1f),
            )
            Spacer(Modifier.width(6.dp))
            TextButton(onClick = {
                val csv = buildString {
                    appendLine("metric,ideal_statevector,ibm_heron_r2_heavy_hex,qccd_trapped_ion")
                    appendLine("native_2q,${matrix.logical2Q},${matrix.heronNative2Q},${matrix.qccdNative2Q}")
                    appendLine("routing_swaps,0,${matrix.heronSwaps},${matrix.qccdSwaps}")
                    appendLine("circuit_failure_pct,0.0,${"%.2f".format(Locale.US, matrix.heronFailurePct)},${"%.2f".format(Locale.US, matrix.qccdFailurePct)}")
                    appendLine("bhattacharyya_overlap,1.000,${"%.4f".format(Locale.US, matrix.heronOverlap)},${"%.4f".format(Locale.US, matrix.qccdOverlap)}")
                    appendLine("heuristic_cost_usd,0.00,${"%.2f".format(Locale.US, matrix.heronCostUsd)},${"%.2f".format(Locale.US, matrix.qccdCostUsd)}")
                }
                copyToClipboard(context, "Decision Matrix CSV (${result.circuit.name})", csv)
            }) {
                Text("Copy CSV", fontSize = 11.5.sp)
            }
        }
    }
}

@Composable
private fun MatrixRowHeader() {
    Row(Modifier.fillMaxWidth()) {
        Text("Metric", Modifier.weight(1.1f), fontSize = 10.5.sp, fontWeight = FontWeight.Bold, color = HorusPalette.TextMuted)
        Text("Ideal Sim", Modifier.weight(1f), fontSize = 10.5.sp, fontWeight = FontWeight.Bold, color = HorusPalette.AccentCyan)
        Text("Heron r2", Modifier.weight(1f), fontSize = 10.5.sp, fontWeight = FontWeight.Bold, color = HorusPalette.ResearchViolet)
        Text("QCCD Ion", Modifier.weight(1.1f), fontSize = 10.5.sp, fontWeight = FontWeight.Bold, color = HorusPalette.VerifiedGreen)
    }
}

@Composable
private fun MatrixDataRow(label: String, c1: String, c2: String, c3: String, highlight: Color) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1.1f), fontSize = 10.5.sp, color = HorusPalette.TextSecondary)
        Text(c1, Modifier.weight(1f), fontSize = 10.5.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.TextPrimary)
        Text(c2, Modifier.weight(1f), fontSize = 10.5.sp, fontFamily = FontFamily.Monospace, color = highlight)
        Text(c3, Modifier.weight(1.1f), fontSize = 10.5.sp, fontFamily = FontFamily.Monospace, color = HorusPalette.VerifiedGreen)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun EmployeeDnaRuleLabCard() {
    var bitMask by rememberSaveable { mutableIntStateOf(0b1110100) } // First attempt: 1110100
    val bits = remember(bitMask) {
        BooleanArray(7) { i -> ((bitMask shr (6 - i)) and 1) == 1 }
    }
    val decision = remember(bitMask) { HorusQuantumOptimizer.evaluateEmployeeRuleRegister(bits) }
    val decisionColor = when (decision.badgeColorKind) {
        "GREEN" -> HorusPalette.VerifiedGreen
        "CYAN" -> HorusPalette.AccentCyan
        "AMBER" -> HorusPalette.WarningAmber
        else -> HorusPalette.ErrorRose
    }

    SectionCard(
        title = "HORUS 7-Bit employee.dna Rule Lab (128 Compiled States)",
        subtitle = "Deterministic 7-condition Boolean rule table · State #${decision.stateIndex}/127 (${decision.registerBits})",
        badge = decision.actionToken,
        badgeColor = decisionColor,
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            val presets = listOf(
                "First Try (1110100)" to 0b1110100,
                "Practiced (1111110)" to 0b1111110,
                "Wrong Scope (1100100)" to 0b1100100,
                "EQD Pass (1111101)" to 0b1111101,
            )
            for ((lbl, mask) in presets) {
                FilterChip(
                    selected = bitMask == mask,
                    onClick = { bitMask = mask },
                    label = { Text(lbl, fontSize = 11.sp, fontFamily = FontFamily.Monospace) },
                )
            }
        }

        FlowRow(
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
            modifier = Modifier.fillMaxWidth(),
        ) {
            HorusQuantumOptimizer.EMPLOYEE_RULE_BIT_LABELS.forEachIndexed { idx, label ->
                val active = bits[idx]
                FilterChip(
                    selected = active,
                    onClick = {
                        val bitPos = 6 - idx
                        bitMask = bitMask xor (1 shl bitPos)
                    },
                    label = { Text("${if (active) "1" else "0"} · $label", fontSize = 11.sp) },
                    modifier = Modifier.testTag("employee_dna_bit_${6 - idx}"),
                )
            }
        }

        Surface(
            shape = RoundedCornerShape(10.dp),
            color = decisionColor.copy(alpha = 0.12f),
            border = BorderStroke(1.dp, decisionColor.copy(alpha = 0.48f)),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(
                    "Action: ${decision.actionToken} (register ${decision.registerBits})",
                    fontFamily = FontFamily.Monospace,
                    fontWeight = FontWeight.Bold,
                    fontSize = 12.sp,
                    color = decisionColor,
                )
                Text(decision.summary, fontSize = 11.5.sp, color = HorusPalette.TextPrimary)
            }
        }
    }
}
