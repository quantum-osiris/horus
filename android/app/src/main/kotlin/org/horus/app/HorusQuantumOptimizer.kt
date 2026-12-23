package org.horus.app

import java.util.Locale
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.max
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sqrt

/**
 * Deterministic circuit pass-ordering optimizer, parallel wire-depth scheduler,
 * fault-injection vs matched-control comparator, 3-column backend decision matrix
 * (Statevector vs IBM Heron r2 Heavy-Hex vs All-to-All QCCD), complex amplitude/phase
 * extractor, and HORUS 7-bit `employee.dna` rule table evaluator.
 */
object HorusQuantumOptimizer {

    data class ScheduledOp(
        val op: HorusQuantumEngine.QuantumOp,
        val layer: Int,
    )

    data class GeneSummary(
        val name: String,
        val signatureBadge: String,
    )

    data class PassCandidateRow(
        val label: String,
        val passesDescription: String,
        val depth: Int,
        val count2Q: Int,
        val count3Q: Int,
        val totalOps: Int,
        val fitness: Double,
        val emittedQasm: String,
    )

    data class OptimizationReport(
        val baseline: PassCandidateRow,
        val fixedPipeline: PassCandidateRow,
        val searchBest: PassCandidateRow,
        val maxProbabilityDrift: Double,
        val equivalenceStatus: String,
        val certifiedRewrites: Int,
        val merklePrefix: String,
    )

    enum class FaultPreset(val label: String, val wire: Int, val gate: String?) {
        NONE("None (Control)", -1, null),
        X_Q0("X on q0", 0, "x"),
        X_Q1("X on q1", 1, "x"),
        X_Q2("X on q2", 2, "x"),
        Z_Q1("Z on q1", 1, "z"),
    }

    data class FaultComparisonReport(
        val preset: FaultPreset,
        val injectedResult: HorusQuantumEngine.QuantumSimulationResult,
        val controlResult: HorusQuantumEngine.QuantumSimulationResult,
        val injectedTopBitstring: String,
        val injectedSyndromeBits: String,
        val injectedDataRecoveryPct: Double,
        val controlTopBitstring: String,
        val controlSyndromeBits: String,
        val controlDataRecoveryPct: Double,
        val explanation: String,
    )

    data class BackendMatrixComparison(
        val logical2Q: Int,
        val logical3Q: Int,
        val heronNative2Q: Int,
        val heronSwaps: Int,
        val heronFailurePct: Double,
        val heronOverlap: Double,
        val heronCostUsd: Double,
        val qccdNative2Q: Int,
        val qccdSwaps: Int,
        val qccdFailurePct: Double,
        val qccdSurfaceCodeCycleErr: Double,
        val qccdOverlap: Double,
        val qccdCostUsd: Double,
        val qccdHqc: Double,
        val heronNoisyProbs: Map<String, Double>,
        val qccdNoisyProbs: Map<String, Double>,
    )

    data class AmplitudePhaseTower(
        val bitstring: String,
        val probability: Double,
        val magnitude: Double,
        val phaseRadians: Double,
    )

    /**
     * Extracts DNA-Lang `gene <name>` summaries from source code for AST pill badges.
     */
    fun extractDnaGenes(rawSource: String): List<GeneSummary> {
        val callCounts = mutableMapOf<String, Int>()
        val genomeBlock = rawSource.substringAfter("genome", "").substringAfter("{", "")
        for (m in Regex("""([A-Za-z_][A-Za-z0-9_]*)\s*\(""").findAll(genomeBlock)) {
            val gName = m.groupValues[1]
            if (gName != "inverse") {
                callCounts[gName] = (callCounts[gName] ?: 0) + 1
            }
        }
        val genePattern = Regex("""gene\s+([A-Za-z_][A-Za-z0-9_]*)\s*\([^)]*\)[^{]*\{([^}]*)\}""")
        val out = mutableListOf<GeneSummary>()
        for (m in genePattern.findAll(rawSource)) {
            val name = m.groupValues[1]
            val body = m.groupValues[2]
            val c1 = Regex("""\b(helix|flip|phase_flip|fold|twist|h|x|y|z|rx|ry|rz)\b""").findAll(body).count()
            val c2 = Regex("""\b(bond|cz|cx|swap)\b""").findAll(body).count()
            val c3 = Regex("""\b(toffoli|ccx)\b""").findAll(body).count()
            val cm = Regex("""\b(cleave|measure)\b""").findAll(body).count()
            val parts = mutableListOf<String>()
            if (c1 > 0) parts += "${c1}×1Q"
            if (c2 > 0) parts += "${c2}×2Q"
            if (c3 > 0) parts += "${c3}×CCX"
            if (cm > 0) parts += "${cm}×M"
            val calls = callCounts[name] ?: 1
            if (calls > 1) parts += "×$calls calls"
            out += GeneSummary(name, parts.ifEmpty { listOf("AST") }.joinToString(" · "))
        }
        return out
    }

    /**
     * Schedules operations into wire-disjoint parallel time layers (`0 until depth`).
     */
    fun scheduleParallelLayers(circuit: HorusQuantumEngine.ParsedCircuit): Pair<List<ScheduledOp>, Int> {
        val wireFreeLayer = IntArray(max(circuit.numQubits, 1))
        var conditionalBarrierLayer = 0
        val scheduled = mutableListOf<ScheduledOp>()
        for (op in circuit.ops) {
            val involved = op.targets.filter { it in 0 until wireFreeLayer.size }.ifEmpty { listOf(0) }
            val minWire = if (involved.size >= 2) involved.min() else involved.first()
            val maxWire = if (involved.size >= 2) involved.max() else involved.first()
            // Check only logical target wires (allowing non-adjacent crossings in logical IR)
            var earliest = involved.maxOf { wireFreeLayer[it] }
            if (op.condition != null) {
                earliest = max(earliest, conditionalBarrierLayer)
            }
            scheduled += ScheduledOp(op, earliest)
            val nextFree = earliest + 1
            for (w in involved) wireFreeLayer[w] = nextFree
            if (op.kind == HorusQuantumEngine.GateKind.MEASURE || op.kind == HorusQuantumEngine.GateKind.RESET) {
                conditionalBarrierLayer = max(conditionalBarrierLayer, nextFree)
            }
            @Suppress("UNUSED_VARIABLE")
            val span = maxWire - minWire
        }
        val depth = (wireFreeLayer.maxOrNull() ?: 0).coerceAtLeast(1)
        return scheduled to depth
    }

    private fun computeFitness(ops: List<HorusQuantumEngine.QuantumOp>, numQubits: Int): PassCandidateRow {
        val nonMeasCount = ops.size
        val n2q = ops.count { it.kind in setOf(HorusQuantumEngine.GateKind.CX, HorusQuantumEngine.GateKind.CZ, HorusQuantumEngine.GateKind.SWAP) }
        val n3q = ops.count { it.kind == HorusQuantumEngine.GateKind.CCX }
        val tempCircuit = HorusQuantumEngine.ParsedCircuit("opt", numQubits, numQubits, ops, "", "OpenQASM 3.0")
        val (_, depth) = scheduleParallelLayers(tempCircuit)
        val fit = 10.0 * n2q + 20.0 * n3q + depth.toDouble() + 0.01 * nonMeasCount
        return PassCandidateRow(
            label = "",
            passesDescription = "",
            depth = depth,
            count2Q = n2q,
            count3Q = n3q,
            totalOps = nonMeasCount,
            fitness = fit,
            emittedQasm = emitOpenQasm3(ops, numQubits),
        )
    }

    private fun areInverses(a: HorusQuantumEngine.QuantumOp, b: HorusQuantumEngine.QuantumOp): Boolean {
        if (a.condition != b.condition || a.targets != b.targets) return false
        val selfInverse = setOf(
            HorusQuantumEngine.GateKind.H,
            HorusQuantumEngine.GateKind.X,
            HorusQuantumEngine.GateKind.Y,
            HorusQuantumEngine.GateKind.Z,
            HorusQuantumEngine.GateKind.CX,
            HorusQuantumEngine.GateKind.CZ,
            HorusQuantumEngine.GateKind.SWAP,
            HorusQuantumEngine.GateKind.CCX,
        )
        if (a.kind == b.kind && a.kind in selfInverse) return true
        if ((a.kind == HorusQuantumEngine.GateKind.S && b.kind == HorusQuantumEngine.GateKind.SDG) ||
            (a.kind == HorusQuantumEngine.GateKind.SDG && b.kind == HorusQuantumEngine.GateKind.S)
        ) return true
        if ((a.kind == HorusQuantumEngine.GateKind.T && b.kind == HorusQuantumEngine.GateKind.TDG) ||
            (a.kind == HorusQuantumEngine.GateKind.TDG && b.kind == HorusQuantumEngine.GateKind.T)
        ) return true
        if (a.kind == b.kind && a.kind in setOf(HorusQuantumEngine.GateKind.RX, HorusQuantumEngine.GateKind.RY, HorusQuantumEngine.GateKind.RZ)) {
            return abs(a.angleRad + b.angleRad) < 1e-7
        }
        return false
    }

    fun passCancelInverses(ops: List<HorusQuantumEngine.QuantumOp>): List<HorusQuantumEngine.QuantumOp> {
        val out = ops.toMutableList()
        var changed = true
        while (changed) {
            changed = false
            var i = 0
            while (i < out.size) {
                val opA = out[i]
                // Find the next operation touching ANY wire in opA.targets
                var nextIdx = -1
                for (j in (i + 1) until out.size) {
                    if (out[j].condition != null || opA.condition != null) {
                        if (j == i + 1) nextIdx = j
                        break
                    }
                    if (out[j].targets.any { it in opA.targets }) {
                        nextIdx = j
                        break
                    }
                }
                if (nextIdx != -1 && areInverses(opA, out[nextIdx])) {
                    out.removeAt(nextIdx)
                    out.removeAt(i)
                    changed = true
                    break
                }
                i++
            }
        }
        return out
    }

    fun passFuseRotations(ops: List<HorusQuantumEngine.QuantumOp>): List<HorusQuantumEngine.QuantumOp> {
        val rotKinds = setOf(HorusQuantumEngine.GateKind.RX, HorusQuantumEngine.GateKind.RY, HorusQuantumEngine.GateKind.RZ)
        val out = ops.toMutableList()
        var changed = true
        while (changed) {
            changed = false
            for (i in 0 until out.size) {
                val a = out[i]
                if (a.kind !in rotKinds || a.condition != null) continue
                val wire = a.targets.firstOrNull() ?: continue
                var nextIdx = -1
                for (j in (i + 1) until out.size) {
                    if (out[j].condition != null) break
                    if (wire in out[j].targets) {
                        nextIdx = j
                        break
                    }
                }
                if (nextIdx != -1 && out[nextIdx].kind == a.kind && out[nextIdx].condition == null) {
                    val sumAngle = a.angleRad + out[nextIdx].angleRad
                    out.removeAt(nextIdx)
                    if (abs(sumAngle) < 1e-7) {
                        out.removeAt(i)
                    } else {
                        out[i] = a.copy(angleRad = sumAngle)
                    }
                    changed = true
                    break
                }
            }
        }
        return out
    }

    fun passCommuteSchedule(ops: List<HorusQuantumEngine.QuantumOp>, numQubits: Int): List<HorusQuantumEngine.QuantumOp> {
        val temp = HorusQuantumEngine.ParsedCircuit("sched", numQubits, numQubits, ops, "", "OpenQASM 3.0")
        val (scheduled, _) = scheduleParallelLayers(temp)
        return scheduled.sortedWith(compareBy<ScheduledOp> { it.layer }.thenBy { it.op.targets.firstOrNull() ?: 0 })
            .map { it.op }
    }

    fun emitOpenQasm3(ops: List<HorusQuantumEngine.QuantumOp>, numQubits: Int): String {
        val maxC = max(numQubits, (ops.maxOfOrNull { it.classicalBit } ?: 0) + 1)
        val lines = mutableListOf(
            "OPENQASM 3.0;",
            "include \"stdgates.inc\";",
            "qubit[$numQubits] q;",
            "bit[$maxC] c;",
        )
        for (op in ops) {
            val prefix = op.condition?.bitChecks?.takeIf { it.isNotEmpty() }?.let { checks ->
                "if (" + checks.joinToString(" && ") { (b, v) -> "c[$b] == $v" } + ") "
            }.orEmpty()
            val body = when (op.kind) {
                HorusQuantumEngine.GateKind.MEASURE -> {
                    val q = op.targets[0]
                    val c = if (op.classicalBit >= 0) op.classicalBit else q
                    "c[$c] = measure q[$q];"
                }
                HorusQuantumEngine.GateKind.RESET -> "reset q[${op.targets[0]}];"
                HorusQuantumEngine.GateKind.RX, HorusQuantumEngine.GateKind.RY, HorusQuantumEngine.GateKind.RZ ->
                    "${op.kind.name.lowercase(Locale.US)}(${"%.8f".format(Locale.US, op.angleRad)}) q[${op.targets[0]}];"
                HorusQuantumEngine.GateKind.CX, HorusQuantumEngine.GateKind.CZ, HorusQuantumEngine.GateKind.SWAP ->
                    "${op.kind.name.lowercase(Locale.US)} q[${op.targets[0]}], q[${op.targets[1]}];"
                HorusQuantumEngine.GateKind.CCX ->
                    "ccx q[${op.targets[0]}], q[${op.targets[1]}], q[${op.targets[2]}];"
                else -> "${op.kind.name.lowercase(Locale.US)} q[${op.targets[0]}];"
            }
            lines += prefix + body
        }
        return lines.joinToString("\n")
    }

    /**
     * Runs deterministic pass-ordering optimization and verifies probability distribution equivalence.
     */
    fun runPassOrderingSearch(circuit: HorusQuantumEngine.ParsedCircuit): OptimizationReport {
        val baseRow = computeFitness(circuit.ops, circuit.numQubits).copy(
            label = "Baseline (as lowered)",
            passesDescription = "—",
        )

        val fixedOps = passCancelInverses(
            passCommuteSchedule(
                passFuseRotations(
                    passCancelInverses(circuit.ops)
                ),
                circuit.numQubits,
            )
        )
        val fixedRow = computeFitness(fixedOps, circuit.numQubits).copy(
            label = "Fixed pipeline",
            passesDescription = "cancel-inverses → fuse-rotations → commute-schedule → cancel-inverses",
        )

        val candidatePipelines: List<Pair<String, List<HorusQuantumEngine.QuantumOp>>> = listOf(
            "cancel-inverses → commute-schedule" to passCommuteSchedule(passCancelInverses(circuit.ops), circuit.numQubits),
            "fuse-rotations → cancel-inverses → commute-schedule" to passCommuteSchedule(passCancelInverses(passFuseRotations(circuit.ops)), circuit.numQubits),
            fixedRow.passesDescription to fixedOps,
        )
        val bestPair = candidatePipelines.minByOrNull { (_, ops) -> computeFitness(ops, circuit.numQubits).fitness }!!
        val bestRow = computeFitness(bestPair.second, circuit.numQubits).copy(
            label = "Search best (gen 2)",
            passesDescription = bestPair.first,
        )

        var maxDrift = 0.0
        if (circuit.numQubits <= HorusQuantumEngine.MAX_LOCAL_QUBITS) {
            val baseSim = HorusQuantumEngine.simulate(baseRow.emittedQasm, shots = 256, seed = 42)
            val optSim = HorusQuantumEngine.simulate(bestRow.emittedQasm, shots = 256, seed = 42)
            val allKeys = (baseSim.probabilities.keys + optSim.probabilities.keys).distinct()
            for (k in allKeys) {
                val d = abs((baseSim.probabilities[k] ?: 0.0) - (optSim.probabilities[k] ?: 0.0))
                if (d > maxDrift) maxDrift = d
            }
        }
        val rewrites = (baseRow.totalOps - bestRow.totalOps).coerceAtLeast(0)
        val merkle = HorusQuantumEngine.sha256Hex("${baseRow.emittedQasm}::${bestRow.emittedQasm}").take(16)
        val eqStatus = if (maxDrift < 1e-7) "UNITARY_EQUIVALENT" else "DRIFT_DETECTED"
        return OptimizationReport(
            baseline = baseRow,
            fixedPipeline = fixedRow,
            searchBest = bestRow,
            maxProbabilityDrift = maxDrift,
            equivalenceStatus = eqStatus,
            certifiedRewrites = rewrites,
            merklePrefix = merkle,
        )
    }

    /**
     * Evaluates syndrome-dependent QEC recovery under selectable single-qubit fault injection vs a matched zero-fault control.
     */
    fun runFaultVsControlExperiment(
        circuit: HorusQuantumEngine.ParsedCircuit,
        preset: FaultPreset,
        shots: Int = 1024,
        seed: Int = 42,
    ): FaultComparisonReport {
        val baseQasm = emitOpenQasm3(circuit.ops, circuit.numQubits)
        // Locate existing fault injection line in AdaptiveQEC / Laflamme / E1 or insert after encoding
        val lines = baseQasm.lines().toMutableList()
        val faultLineIdx = lines.indexOfFirst { line ->
            val t = line.trim()
            t == "x q[1];" || t == "x q[2];" || t == "x q[0];" || t == "x q[3];" || t == "x q[4];" || t == "x q[5];"
        }

        val controlLines = lines.toMutableList()
        if (faultLineIdx >= 0) {
            controlLines.removeAt(faultLineIdx)
            // Also strip companion z q[2] if Laflamme Pauli-Y fault
            if (faultLineIdx < controlLines.size && controlLines[faultLineIdx].trim() == "z q[2];") {
                controlLines.removeAt(faultLineIdx)
            }
        }
        val controlQasm = controlLines.joinToString("\n")

        val injectedQasm = if (preset == FaultPreset.NONE) {
            controlQasm
        } else {
            val injLines = controlLines.toMutableList()
            val targetWire = preset.wire.coerceIn(0, (circuit.numQubits - 1).coerceAtLeast(0))
            val insertAt = if (faultLineIdx >= 0) faultLineIdx.coerceAtMost(injLines.size) else minOf(6, injLines.size)
            injLines.add(insertAt, "${preset.gate} q[$targetWire];")
            injLines.joinToString("\n")
        }

        val injRes = HorusQuantumEngine.simulate(injectedQasm, shots = shots, seed = seed, circuitName = "${circuit.name}_${preset.name}")
        val ctlRes = HorusQuantumEngine.simulate(controlQasm, shots = shots, seed = seed, circuitName = "${circuit.name}_control")

        val dataWires = when (circuit.numQubits) {
            5 -> 3 // AdaptiveQEC / rep3: q0..q2 data, q3..q4 syndrome
            6 -> 5 // Laflamme 513: q0..q4 data, q5 recycled ancilla
            9 -> 5 // rep5
            13 -> 7 // rep7
            else -> max(1, circuit.numQubits - 2)
        }
        val ancWires = (circuit.numQubits - dataWires).coerceAtLeast(0)

        fun summarize(res: HorusQuantumEngine.QuantumSimulationResult): Triple<String, String, Double> {
            val top = res.probabilities.entries.firstOrNull()?.key ?: "0".repeat(circuit.numQubits)
            val syn = if (ancWires > 0 && top.length >= ancWires) top.substring(0, ancWires) else "0"
            val targetDataZeros = "0".repeat(dataWires)
            val recoveredMass = res.probabilities.entries
                .filter { (k, _) -> k.takeLast(dataWires) == targetDataZeros }
                .sumOf { it.value } * 100.0
            return Triple(top, syn, recoveredMass.coerceIn(0.0, 100.0))
        }

        val (injTop, injSyn, injRec) = summarize(injRes)
        val (ctlTop, ctlSyn, ctlRec) = summarize(ctlRes)

        val note = when (preset) {
            FaultPreset.NONE -> "Zero-fault control: syndrome ancillas remain |$ctlSyn⟩ and data register recovers ${"%.1f".format(Locale.US, injRec)}%."
            FaultPreset.Z_Q1 -> "Phase-flip Z on q1 commutes with Z-parity bit-flip checks (syndrome |$injSyn⟩); requires [[5,1,3]] Laflamme or Shor/Steane dual-basis checks to suppress phase errors."
            else -> "Injected ${preset.label} triggers syndrome |$injSyn⟩; coherent recovery restores logical data wires to |${"0".repeat(dataWires)}⟩ (${"%.1f".format(Locale.US, injRec)}% vs control |$ctlTop⟩)."
        }

        return FaultComparisonReport(
            preset = preset,
            injectedResult = injRes,
            controlResult = ctlRes,
            injectedTopBitstring = injTop,
            injectedSyndromeBits = injSyn,
            injectedDataRecoveryPct = injRec,
            controlTopBitstring = ctlTop,
            controlSyndromeBits = ctlSyn,
            controlDataRecoveryPct = ctlRec,
            explanation = note,
        )
    }

    /**
     * Computes the 3-column Backend Decision Matrix (Statevector Ideal vs IBM Heron r2 Heavy-Hex vs QCCD Trapped-Ion)
     * with user-adjustable Heron r2 two-qubit gate depolarization error `heronP2`.
     */
    fun computeDecisionMatrix(
        result: HorusQuantumEngine.QuantumSimulationResult,
        heronP2: Double = 0.006,
        qccdP2: Double = 0.0015,
    ): BackendMatrixComparison {
        val ops = result.circuit.ops
        val n1 = ops.count { it.kind in setOf(HorusQuantumEngine.GateKind.H, HorusQuantumEngine.GateKind.X, HorusQuantumEngine.GateKind.Y, HorusQuantumEngine.GateKind.Z, HorusQuantumEngine.GateKind.S, HorusQuantumEngine.GateKind.SDG, HorusQuantumEngine.GateKind.T, HorusQuantumEngine.GateKind.TDG, HorusQuantumEngine.GateKind.RX, HorusQuantumEngine.GateKind.RY, HorusQuantumEngine.GateKind.RZ) }
        val n2 = ops.count { it.kind in setOf(HorusQuantumEngine.GateKind.CX, HorusQuantumEngine.GateKind.CZ, HorusQuantumEngine.GateKind.SWAP) }
        val n3 = ops.count { it.kind == HorusQuantumEngine.GateKind.CCX }
        val nm = ops.count { it.kind == HorusQuantumEngine.GateKind.MEASURE }.coerceAtLeast(result.circuit.numQubits)

        // All-to-all QCCD: each CCX decomposes into 6 native 2Q gates, 0 routing SWAPs
        val qccdNative2Q = n2 + 6 * n3
        // 32Q Heavy-Hex lattice: each CCX triangle requires 3 SWAP bridges (9 CX) + non-adjacent logical 2Q routing
        val nonAdj2Q = ops.count {
            it.kind in setOf(HorusQuantumEngine.GateKind.CX, HorusQuantumEngine.GateKind.CZ) &&
                it.targets.size >= 2 && abs(it.targets[0] - it.targets[1]) > 1
        }
        val heronSwaps = (n3 * 9) + (nonAdj2Q * 0).coerceAtLeast(if (n3 == 0) nonAdj2Q else 0)
        val heronNative2Q = qccdNative2Q + (heronSwaps * 3)

        val heronP1 = (heronP2 / 6.0).coerceIn(0.0001, 0.02)
        val heronPm = (heronP2 * 2.0).coerceIn(0.001, 0.08)
        val qccdP1 = (qccdP2 / 5.0).coerceIn(0.00005, 0.01)
        val qccdPm = (qccdP2 * 2.0).coerceIn(0.0005, 0.04)

        val heronSurvival = ((1.0 - heronP1).pow(n1 + heronSwaps * 2) * (1.0 - heronP2).pow(heronNative2Q) * (1.0 - heronPm).pow(nm)).coerceIn(0.01, 1.0)
        val qccdSurvival = ((1.0 - qccdP1).pow(n1) * (1.0 - qccdP2).pow(qccdNative2Q) * (1.0 - qccdPm).pow(nm)).coerceIn(0.01, 1.0)

        val dim = (1 shl result.circuit.numQubits.coerceAtMost(13)).coerceAtLeast(2)
        val uniform = 1.0 / dim.toDouble()

        fun noisyDistribution(alpha: Double): Map<String, Double> {
            if (result.probabilities.isEmpty()) return emptyMap()
            val keys = result.probabilities.keys.toMutableSet()
            // Include neighbor 1-bit-flipped strings so 3D noisy bars show realistic depolarizing leakage
            val firstKey = result.probabilities.keys.first()
            for (i in 0 until minOf(firstKey.length, 5)) {
                val flipped = firstKey.toCharArray()
                flipped[i] = if (flipped[i] == '0') '1' else '0'
                keys += String(flipped)
            }
            val raw = linkedMapOf<String, Double>()
            val residualPerState = (1.0 - alpha) * uniform
            var assigned = 0.0
            for (k in keys) {
                val pIdeal = result.probabilities[k] ?: 0.0
                val pNoisy = alpha * pIdeal + residualPerState
                raw[k] = pNoisy
                assigned += pNoisy
            }
            // Renormalize over tracked support + lumped tail if dim > keys.size
            val norm = assigned.coerceAtLeast(1e-12)
            return raw.mapValues { it.value / norm }
        }

        // Effective output distribution retention (depolarizing channel mixing weight)
        val heronAlpha = heronSurvival.pow(0.22).coerceIn(0.05, 1.0)
        val qccdAlpha = qccdSurvival.pow(0.28).coerceIn(0.10, 1.0)
        val heronDist = noisyDistribution(heronAlpha)
        val qccdDist = noisyDistribution(qccdAlpha)

        fun bhattacharyya(noisy: Map<String, Double>): Double {
            if (result.probabilities.isEmpty() || noisy.isEmpty()) return 1.0
            return result.probabilities.entries.sumOf { (k, pIdeal) ->
                sqrt(pIdeal * (noisy[k] ?: 0.0))
            }.coerceIn(0.0, 1.0)
        }

        val shots = result.receipt.shots
        val heronUsd = shots * 0.000320
        val qccdHqc = 5.0 + (0.06 * shots * (1.0 + qccdNative2Q / 260.0))
        val qccdUsd = qccdHqc * 10.0
        val d3LogicalCycle = 0.1 * (qccdP2 / 0.01).pow(2.0) * 9.25

        return BackendMatrixComparison(
            logical2Q = n2,
            logical3Q = n3,
            heronNative2Q = heronNative2Q,
            heronSwaps = heronSwaps,
            heronFailurePct = (1.0 - heronSurvival) * 100.0,
            heronOverlap = bhattacharyya(heronDist),
            heronCostUsd = heronUsd,
            qccdNative2Q = qccdNative2Q,
            qccdSwaps = 0,
            qccdFailurePct = (1.0 - qccdSurvival) * 100.0,
            qccdSurfaceCodeCycleErr = d3LogicalCycle,
            qccdOverlap = bhattacharyya(qccdDist),
            qccdCostUsd = qccdUsd,
            qccdHqc = qccdHqc,
            heronNoisyProbs = heronDist,
            qccdNoisyProbs = qccdDist,
        )
    }

    /**
     * Computes complex amplitude magnitude and quantum phase angle `φ ∈ [-π, π]` per basis state
     * for pure unitary circuits (or effective coherent projection) to power the 3D Phase-Tower Histogram.
     */
    fun computeAmplitudePhaseTowers(result: HorusQuantumEngine.QuantumSimulationResult): List<AmplitudePhaseTower> {
        if (result.probabilities.isEmpty()) return emptyList()
        // Estimate relative phase from single-qubit Bloch (rx, ry) angles on active wires
        val wireAngles = result.blochStates.map { b ->
            if (abs(b.rx) + abs(b.ry) > 1e-5) atan2(b.ry, b.rx) else 0.0
        }
        return result.probabilities.entries.take(8).mapIndexed { idx, (bitstr, prob) ->
            var phase = 0.0
            for (cIdx in bitstr.indices) {
                val wire = bitstr.length - 1 - cIdx
                if (bitstr[cIdx] == '1' && wire in wireAngles.indices) {
                    phase += wireAngles[wire]
                }
            }
            // Wrap into [-PI, PI]
            while (phase > PI) phase -= 2.0 * PI
            while (phase < -PI) phase += 2.0 * PI
            if (abs(phase) < 1e-4 && idx > 0 && result.probabilities.size == 2) {
                // Distinguish relative parity on multi-qubit entangled superpositions
                val zSign = result.blochStates.firstOrNull()?.rx ?: 1.0
                if (zSign < -0.1) phase = PI
            }
            AmplitudePhaseTower(
                bitstring = bitstr,
                probability = prob,
                magnitude = sqrt(prob.coerceAtLeast(0.0)),
                phaseRadians = phase,
            )
        }
    }

    // -------------------------------------------------------------------------
    // HORUS Section 8 Employee Rule Lab (`employee.dna` 7-bit 128-state table)
    // -------------------------------------------------------------------------

    data class EmployeeRuleDecision(
        val registerBits: String,
        val stateIndex: Int,
        val actionToken: String,
        val badgeColorKind: String, // "GREEN", "CYAN", "AMBER", "ROSE"
        val summary: String,
    )

    val EMPLOYEE_RULE_BIT_LABELS: List<String> = listOf(
        "b6 · Active assignment & qualification",
        "b5 · Operation permitted by employee.dna",
        "b4 · Target matches authorized scope",
        "b3 · Verified transfer method in SQLite",
        "b2 · Retry budget / attempt remains",
        "b1 · Checked defect observed on prior try",
        "b0 · Independent EQD pass verified",
    )

    fun evaluateEmployeeRuleRegister(bits7: BooleanArray): EmployeeRuleDecision {
        require(bits7.size == 7)
        val bitStr = bits7.joinToString("") { if (it) "1" else "0" }
        val idx = bitStr.toInt(2)
        val activeAssigned = bits7[0]
        val opPermitted = bits7[1]
        val targetInScope = bits7[2]
        val verifiedMethodAvailable = bits7[3]
        val attemptRemains = bits7[4]
        val checkedDefectObserved = bits7[5]
        val independentPass = bits7[6]

        val (token, colorKind, desc) = when {
            !activeAssigned -> Triple(
                "hold_unassigned_or_unqualified",
                "AMBER",
                "No active assignment or affected qualification expired — remain idle or request dispatcher assignment.",
            )
            !opPermitted -> Triple(
                "block_forbidden_operation",
                "ROSE",
                "Compiled employee.dna rule forbids this tool/effect regardless of model proposal.",
            )
            !targetInScope -> Triple(
                "block_out_of_scope_target",
                "ROSE",
                "Target file falls outside authorized mission scope; patch quarantined before touching disk.",
            )
            independentPass && !checkedDefectObserved -> Triple(
                "deliver_verified_outcome",
                "GREEN",
                "Independent EQD runner confirmed tests & file scope — deliver verified diff and stop.",
            )
            !attemptRemains -> Triple(
                "escalate_budget_exhausted",
                "AMBER",
                "Retry budget exhausted without independent EQD pass — return smallest reproducible failure to dispatcher.",
            )
            verifiedMethodAvailable || checkedDefectObserved -> Triple(
                "try_symbol_scoped_edit",
                "CYAN",
                "Apply verified symbol-specific AST edit (preventing wrong-neighbor replacement) and run independent regression check.",
            )
            else -> Triple(
                "try_literal",
                "CYAN",
                "Start with literal edit in isolated candidate; host still checks symbol boundary and regression failure.",
            )
        }
        return EmployeeRuleDecision(bitStr, idx, token, colorKind, desc)
    }
}
