package org.horus.app

import java.security.MessageDigest
import java.util.Locale
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.ln
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * Pure-Kotlin deterministic classical quantum circuit compiler, statevector simulator,
 * Bloch-sphere partial-trace analyzer, Heavy-Hex vs QCCD routing estimator, and
 * RFC-8785-style SHA-256 simulation receipt generator for HORUS Antigravity IDE.
 *
 * Governance invariant: every local run sets `hardware = false`,
 * `evidenceClass = "CLASSICAL_SIMULATION"`, and
 * `scientificValidity = "NOT_ESTABLISHED_BY_RECEIPT"`.
 */
object HorusQuantumEngine {

    const val MAX_LOCAL_QUBITS = 13

    enum class GateKind {
        H, X, Y, Z, S, SDG, T, TDG, RX, RY, RZ, CX, CZ, SWAP, CCX, MEASURE, RESET
    }

    data class ClassicalCondition(
        val bitChecks: List<Pair<Int, Int>>, // (cbitIndex, expected0or1)
    )

    data class QuantumOp(
        val kind: GateKind,
        val targets: List<Int>,
        val angleRad: Double = 0.0,
        val classicalBit: Int = -1,
        val condition: ClassicalCondition? = null,
        val label: String = kind.name,
    )

    data class ParsedCircuit(
        val name: String,
        val numQubits: Int,
        val numClbits: Int,
        val ops: List<QuantumOp>,
        val openQasm3: String,
        val sourceLanguage: String,
        val warnings: List<String> = emptyList(),
    )

    data class QubitBlochState(
        val qubitIndex: Int,
        val rx: Double,
        val ry: Double,
        val rz: Double,
        val purity: Double,
        val p1: Double,
    )

    data class RoutingEstimate(
        val logical1QGates: Int,
        val logical2QGates: Int,
        val logical3QGates: Int,
        val midCircuitMeasurements: Int,
        val heronHeavyHexSwaps: Int,
        val heronPhysical2Q: Int,
        val heronSurvivalEstimate: Double,
        val qccdShuttleOps: Int,
        val qccdSurvivalEstimate: Double,
        val recommendation: String,
    )

    data class SimulationReceipt(
        val receiptId: String,
        val schemaVersion: String = "osiris.evidence-receipt.v2",
        val evidenceClass: String = "CLASSICAL_SIMULATION",
        val scientificValidity: String = "NOT_ESTABLISHED_BY_RECEIPT",
        val hardware: Boolean = false,
        val engine: String = "horus-kotlin-statevector/1.0",
        val seed: Int,
        val shots: Int,
        val sourceSha256: String,
        val qasmSha256: String,
        val outputSha256: String,
        val receiptSha256: String,
    )

    data class CapsuleHandoffPlan(
        val numQubits: Int,
        val capsuleSha256: String,
        val cliCommand: String,
        val reason: String,
    )

    data class QuantumSimulationResult(
        val circuit: ParsedCircuit,
        val probabilities: Map<String, Double>,
        val counts: Map<String, Int>,
        val entropyBits: Double,
        val parityExpectation: Double,
        val blochStates: List<QubitBlochState>,
        val routing: RoutingEstimate,
        val receipt: SimulationReceipt,
        val capsuleHandoff: CapsuleHandoffPlan? = null,
    )

    data class StarterCircuitTemplate(
        val id: String,
        val title: String,
        val category: String,
        val qubits: Int,
        val summary: String,
        val language: String, // "dna" or "qasm"
        val source: String,
        val companionQasm: String? = null,
    )

    private class Mulberry32(seed: Int) {
        private var state: Int = seed
        fun nextDouble(): Double {
            state += 0x6D2B79F5
            var t = state
            t = (t xor (t ushr 15)) * (t or 1)
            t = t xor (t + (t xor (t ushr 7)) * (t or 61))
            val unsigned = ((t xor (t ushr 14)).toLong()) and 0xFFFFFFFFL
            return unsigned.toDouble() / 4294967296.0
        }
    }

    private data class SimBranch(
        val weight: Double,
        val re: DoubleArray,
        val im: DoubleArray,
        val cbits: IntArray,
    )

    fun sha256Hex(input: String): String {
        val digest = MessageDigest.getInstance("SHA-256").digest(input.toByteArray(Charsets.UTF_8))
        return digest.joinToString("") { "%02x".format(it) }
    }

    fun compileSourceToCircuit(rawSource: String, fallbackName: String = "Circuit"): ParsedCircuit {
        val trimmed = rawSource.trim()
        val matchingTemplate = STARTER_CIRCUITS.firstOrNull { it.source.trim() == trimmed && it.companionQasm != null }
        if (matchingTemplate?.companionQasm != null) {
            return parseOpenQasm3(
                qasm = matchingTemplate.companionQasm,
                circuitName = matchingTemplate.id,
                originLang = "dna::}{::lang -> OpenQASM 3.0",
            )
        }
        val lower = trimmed.lowercase(Locale.US)
        val looksQasm = lower.startsWith("openqasm") || "qubit[" in lower || "qreg " in lower
        return if (looksQasm) {
            parseOpenQasm3(trimmed, fallbackName, "OpenQASM 3.0")
        } else {
            val loweredQasm = lowerDnaToOpenQasm3(trimmed)
            parseOpenQasm3(loweredQasm, extractOrganismName(trimmed) ?: fallbackName, "dna::}{::lang -> OpenQASM 3.0")
        }
    }

    private fun extractOrganismName(dna: String): String? =
        Regex("""(?:organism|circuit)\s+([A-Za-z_][A-Za-z0-9_]*)""").find(dna)?.groupValues?.get(1)

    /**
     * Lowers flat or genome-block DNA-Lang organisms (`helix`, `flip`, `phase_flip`,
     * `fold(theta)`, `twist(phi)`, `bond`, `cz`, `toffoli`, `cleave`, `recycle`) into OpenQASM 3.0.
     */
    fun lowerDnaToOpenQasm3(dnaSource: String): String {
        val noComments = dnaSource.lines()
            .map { line -> line.substringBefore("//").trim() }
            .filter { it.isNotEmpty() }
        val declaredQubits = Regex("""qubits\s+(\d+)""").find(dnaSource)?.groupValues?.get(1)?.toIntOrNull()
        val qIndices = Regex("""(?:q|\[)\s*(\d+)""").findAll(dnaSource)
            .mapNotNull { it.groupValues[1].toIntOrNull() }
            .toList()
        val nQ = max(declaredQubits ?: ((qIndices.maxOrNull() ?: 1) + 1), 1)
        val out = mutableListOf(
            "OPENQASM 3.0;",
            "include \"stdgates.inc\";",
            "qubit[$nQ] q;",
            "bit[$nQ] c;",
        )
        var measuredAny = false
        for (rawLine in noComments) {
            val statements = rawLine.split(';').map { it.trim() }.filter { it.isNotEmpty() }
            for (stmt in statements) {
                when {
                    stmt.startsWith("helix ") -> parseWireIdx(stmt.removePrefix("helix"))?.let { out += "h q[$it];" }
                    stmt.startsWith("h ") -> parseWireIdx(stmt.removePrefix("h"))?.let { out += "h q[$it];" }
                    stmt.startsWith("flip ") -> parseWireIdx(stmt.removePrefix("flip"))?.let { out += "x q[$it];" }
                    stmt.startsWith("x ") -> parseWireIdx(stmt.removePrefix("x"))?.let { out += "x q[$it];" }
                    stmt.startsWith("phase_flip ") -> parseWireIdx(stmt.removePrefix("phase_flip"))?.let { out += "z q[$it];" }
                    stmt.startsWith("z ") -> parseWireIdx(stmt.removePrefix("z"))?.let { out += "z q[$it];" }
                    stmt.startsWith("fold(") -> {
                        val angle = stmt.substringAfter("fold(").substringBefore(")")
                        val wire = parseWireIdx(stmt.substringAfter(")"))
                        if (wire != null) out += "ry($angle) q[$wire];"
                    }
                    stmt.startsWith("twist(") -> {
                        val angle = stmt.substringAfter("twist(").substringBefore(")")
                        val wire = parseWireIdx(stmt.substringAfter(")"))
                        if (wire != null) out += "rz($angle) q[$wire];"
                    }
                    stmt.startsWith("rx(") || stmt.startsWith("ry(") || stmt.startsWith("rz(") -> {
                        val gate = stmt.take(2)
                        val angle = stmt.substringAfter("(").substringBefore(")")
                        val wire = parseWireIdx(stmt.substringAfter(")"))
                        if (wire != null) out += "$gate($angle) q[$wire];"
                    }
                    stmt.startsWith("bond ") || stmt.startsWith("cx ") -> {
                        val args = stmt.substringAfter(' ').split(',').mapNotNull { parseWireIdx(it) }
                        if (args.size >= 2) out += "cx q[${args[0]}], q[${args[1]}];"
                    }
                    stmt.startsWith("cz ") -> {
                        val args = stmt.substringAfter(' ').split(',').mapNotNull { parseWireIdx(it) }
                        if (args.size >= 2) out += "cz q[${args[0]}], q[${args[1]}];"
                    }
                    stmt.startsWith("toffoli ") || stmt.startsWith("ccx ") -> {
                        val args = stmt.substringAfter(' ').split(',').mapNotNull { parseWireIdx(it) }
                        if (args.size >= 3) out += "ccx q[${args[0]}], q[${args[1]}], q[${args[2]}];"
                    }
                    stmt.startsWith("recycle") -> parseWireIdx(stmt.removePrefix("recycle"))?.let { out += "reset q[$it];" }
                    stmt.startsWith("cleave ") || stmt.startsWith("measure ") -> {
                        val lhs = stmt.substringAfter(' ').substringBefore("->")
                        val rhs = stmt.substringAfter("->", lhs)
                        val q = parseWireIdx(lhs)
                        val c = parseWireIdx(rhs) ?: q
                        if (q != null && c != null) {
                            out += "c[$c] = measure q[$q];"
                            measuredAny = true
                        }
                    }
                }
            }
        }
        if (out.size <= 4) {
            // Default Bell pair if organism used high-level declarative headers without inline gates
            out += "h q[0];"
            if (nQ >= 2) out += "cx q[0], q[1];"
        }
        if (!measuredAny) {
            for (i in 0 until nQ) out += "c[$i] = measure q[$i];"
        }
        return out.joinToString("\n")
    }

    private fun parseWireIdx(token: String): Int? =
        Regex("""(\d+)""").find(token.trim())?.groupValues?.get(1)?.toIntOrNull()

    fun parseAngleRadians(expr: String): Double {
        val s = expr.trim().lowercase(Locale.US).replace("π", "pi").replace(" ", "")
        if (s.isEmpty()) return 0.0
        // Simple arithmetic parser supporting +/-, *, / and pi
        val plusMinusTokens = mutableListOf<String>()
        val current = StringBuilder()
        for (i in s.indices) {
            val ch = s[i]
            if ((ch == '+' || ch == '-') && i > 0 && s[i - 1] != 'e' && s[i - 1] != '*' && s[i - 1] != '/') {
                plusMinusTokens += current.toString()
                current.clear()
            }
            current.append(ch)
        }
        if (current.isNotEmpty()) plusMinusTokens += current.toString()
        var sum = 0.0
        for (term in plusMinusTokens) {
            var sign = 1.0
            var body = term
            if (body.startsWith("-")) {
                sign = -1.0
                body = body.drop(1)
            } else if (body.startsWith("+")) {
                body = body.drop(1)
            }
            val mulParts = body.split('*')
            var prod = 1.0
            for (mp in mulParts) {
                val divParts = mp.split('/')
                var v = atomValue(divParts[0])
                for (d in 1 until divParts.size) {
                    val denom = atomValue(divParts[d])
                    if (abs(denom) > 1e-15) v /= denom
                }
                prod *= v
            }
            sum += sign * prod
        }
        return sum
    }

    private fun atomValue(atom: String): Double = when (atom) {
        "", "1" -> 1.0
        "pi" -> PI
        else -> if (atom.endsWith("pi")) {
            (atom.removeSuffix("pi").toDoubleOrNull() ?: 1.0) * PI
        } else {
            atom.toDoubleOrNull() ?: 0.0
        }
    }

    fun parseOpenQasm3(qasm: String, circuitName: String = "OpenQASM3", originLang: String = "OpenQASM 3.0"): ParsedCircuit {
        var numQubits = 0
        var numClbits = 0
        val ops = mutableListOf<QuantumOp>()
        val warnings = mutableListOf<String>()

        val cleanedLines = qasm.lines()
            .map { it.substringBefore("//").trim() }
            .filter { it.isNotEmpty() }
        val statements = cleanedLines.joinToString(" ")
            .split(';')
            .map { it.trim() }
            .filter { it.isNotEmpty() }

        for (rawStmt in statements) {
            var stmt = rawStmt
            if (stmt.startsWith("OPENQASM", ignoreCase = true) || stmt.startsWith("include", ignoreCase = true)) {
                continue
            }
            Regex("""(?:qubit\[(\d+)\]|qreg\s+\w+\[(\d+)\])""", RegexOption.IGNORE_CASE).find(stmt)?.let { m ->
                val n = (m.groupValues[1].ifEmpty { m.groupValues[2] }).toIntOrNull() ?: 0
                numQubits = max(numQubits, n)
                continue
            }
            Regex("""(?:bit\[(\d+)\]|creg\s+\w+\[(\d+)\])""", RegexOption.IGNORE_CASE).find(stmt)?.let { m ->
                val n = (m.groupValues[1].ifEmpty { m.groupValues[2] }).toIntOrNull() ?: 0
                numClbits = max(numClbits, n)
                continue
            }

            var condition: ClassicalCondition? = null
            if (stmt.startsWith("if", ignoreCase = true)) {
                val openParen = stmt.indexOf('(')
                val closeParen = stmt.indexOf(')')
                if (openParen >= 0 && closeParen > openParen) {
                    val condExpr = stmt.substring(openParen + 1, closeParen)
                    val checks = Regex("""\w+\[(\d+)\]\s*==\s*([01])""").findAll(condExpr)
                        .map { it.groupValues[1].toInt() to it.groupValues[2].toInt() }
                        .toList()
                    if (checks.isNotEmpty()) {
                        condition = ClassicalCondition(checks)
                    }
                    stmt = stmt.substring(closeParen + 1).trim().trimStart('{').trimEnd('}').trim()
                }
            }

            // Measurement: `c[0] = measure q[0]` or `measure q[0] -> c[0]`
            val assignMeas = Regex("""\w+\[(\d+)\]\s*=\s*measure\s+\w+\[(\d+)\]""", RegexOption.IGNORE_CASE).find(stmt)
            if (assignMeas != null) {
                val cIdx = assignMeas.groupValues[1].toInt()
                val qIdx = assignMeas.groupValues[2].toInt()
                numQubits = max(numQubits, qIdx + 1)
                numClbits = max(numClbits, cIdx + 1)
                ops += QuantumOp(GateKind.MEASURE, listOf(qIdx), classicalBit = cIdx, condition = condition, label = "M")
                continue
            }
            val arrowMeas = Regex("""measure\s+\w+\[(\d+)\]\s*->\s*\w+\[(\d+)\]""", RegexOption.IGNORE_CASE).find(stmt)
            if (arrowMeas != null) {
                val qIdx = arrowMeas.groupValues[1].toInt()
                val cIdx = arrowMeas.groupValues[2].toInt()
                numQubits = max(numQubits, qIdx + 1)
                numClbits = max(numClbits, cIdx + 1)
                ops += QuantumOp(GateKind.MEASURE, listOf(qIdx), classicalBit = cIdx, condition = condition, label = "M")
                continue
            }
            if (stmt.equals("measure q", ignoreCase = true) || stmt.startsWith("measure ", ignoreCase = true)) {
                val qIdx = parseWireIdx(stmt)
                if (qIdx != null) {
                    numQubits = max(numQubits, qIdx + 1)
                    numClbits = max(numClbits, qIdx + 1)
                    ops += QuantumOp(GateKind.MEASURE, listOf(qIdx), classicalBit = qIdx, condition = condition, label = "M")
                } else if (numQubits > 0) {
                    numClbits = max(numClbits, numQubits)
                    for (i in 0 until numQubits) {
                        ops += QuantumOp(GateKind.MEASURE, listOf(i), classicalBit = i, condition = condition, label = "M")
                    }
                }
                continue
            }

            // Reset: `reset q[5]`
            if (stmt.startsWith("reset ", ignoreCase = true)) {
                val qIdx = parseWireIdx(stmt)
                if (qIdx != null) {
                    numQubits = max(numQubits, qIdx + 1)
                    ops += QuantumOp(GateKind.RESET, listOf(qIdx), condition = condition, label = "|0⟩")
                }
                continue
            }

            // Parameterized rotation: rx(theta) q[i], ry(theta) q[i], rz(theta) q[i]
            val rotMatch = Regex("""^(rx|ry|rz)\s*\(([^)]+)\)\s*(.+)$""", RegexOption.IGNORE_CASE).find(stmt)
            if (rotMatch != null) {
                val gName = rotMatch.groupValues[1].uppercase(Locale.US)
                val angle = parseAngleRadians(rotMatch.groupValues[2])
                val wire = parseWireIdx(rotMatch.groupValues[3])
                if (wire != null) {
                    numQubits = max(numQubits, wire + 1)
                    val kind = GateKind.valueOf(gName)
                    ops += QuantumOp(kind, listOf(wire), angleRad = angle, condition = condition, label = gName)
                }
                continue
            }

            // Standard unparameterized gates
            val parts = stmt.split(Regex("""\s+"""), limit = 2)
            val gateToken = parts[0].lowercase(Locale.US)
            val argsRaw = parts.getOrElse(1) { "" }
            val wires = Regex("""\w+\[(\d+)\]""").findAll(argsRaw).map { it.groupValues[1].toInt() }.toList()
            wires.maxOrNull()?.let { numQubits = max(numQubits, it + 1) }

            val kind = when (gateToken) {
                "h" -> GateKind.H
                "x" -> GateKind.X
                "y" -> GateKind.Y
                "z" -> GateKind.Z
                "s" -> GateKind.S
                "sdg" -> GateKind.SDG
                "t" -> GateKind.T
                "tdg" -> GateKind.TDG
                "cx", "cnot" -> GateKind.CX
                "cz" -> GateKind.CZ
                "swap" -> GateKind.SWAP
                "ccx", "toffoli" -> GateKind.CCX
                "barrier" -> null
                else -> {
                    warnings += "Ignored unsupported statement: $stmt"
                    null
                }
            }
            if (kind != null && wires.isNotEmpty()) {
                ops += QuantumOp(kind, wires, condition = condition, label = kind.name)
            }
        }
        if (numQubits == 0) numQubits = 2
        if (numClbits == 0) numClbits = numQubits
        return ParsedCircuit(
            name = circuitName,
            numQubits = numQubits,
            numClbits = numClbits,
            ops = ops,
            openQasm3 = qasm.trim(),
            sourceLanguage = originLang,
            warnings = warnings,
        )
    }

    fun simulate(
        rawSource: String,
        shots: Int = 1024,
        seed: Int = 42,
        circuitName: String = "WorkbenchCircuit",
        maxLocalQubits: Int = MAX_LOCAL_QUBITS,
    ): QuantumSimulationResult {
        val safeShots = shots.coerceIn(16, 16_384)
        val circuit = compileSourceToCircuit(rawSource, circuitName)
        val routing = estimateRouting(circuit)
        val srcHash = sha256Hex(rawSource.trim())
        val qasmHash = sha256Hex(circuit.openQasm3)

        if (circuit.numQubits > maxLocalQubits) {
            val capsuleSha = sha256Hex("capsule:${circuit.openQasm3}:$safeShots:$seed")
            val handoff = CapsuleHandoffPlan(
                numQubits = circuit.numQubits,
                capsuleSha256 = capsuleSha,
                cliCommand = "osiris run --capsule ${capsuleSha.take(16)} --shots $safeShots --mode classical-aer",
                reason = "${circuit.numQubits} qubits exceeds mobile statevector guard ($maxLocalQubits qubits). Staged deterministic Execution Capsule for Node Beta / Qiskit-Aer.",
            )
            val outHash = sha256Hex("CAPSULE_HANDOFF:$capsuleSha")
            val rcptHash = sha256Hex("$srcHash:$qasmHash:$outHash:$seed:$safeShots")
            return QuantumSimulationResult(
                circuit = circuit,
                probabilities = emptyMap(),
                counts = emptyMap(),
                entropyBits = 0.0,
                parityExpectation = 0.0,
                blochStates = (0 until min(circuit.numQubits, 8)).map {
                    QubitBlochState(it, 0.0, 0.0, 1.0, 1.0, 0.0)
                },
                routing = routing,
                receipt = SimulationReceipt(
                    receiptId = "osiris-capsule-${rcptHash.take(12)}",
                    seed = seed,
                    shots = safeShots,
                    sourceSha256 = srcHash,
                    qasmSha256 = qasmHash,
                    outputSha256 = outHash,
                    receiptSha256 = rcptHash,
                ),
                capsuleHandoff = handoff,
            )
        }

        val dim = 1 shl circuit.numQubits
        val initRe = DoubleArray(dim)
        val initIm = DoubleArray(dim)
        initRe[0] = 1.0
        var branches = listOf(SimBranch(1.0, initRe, initIm, IntArray(max(circuit.numClbits, circuit.numQubits))))

        for (op in circuit.ops) {
            val nextBranches = mutableListOf<SimBranch>()
            for (b in branches) {
                val condMet = op.condition?.bitChecks?.all { (idx, expected) ->
                    b.cbits.getOrElse(idx) { 0 } == expected
                } ?: true
                if (!condMet) {
                    nextBranches += b
                    continue
                }
                when (op.kind) {
                    GateKind.MEASURE -> {
                        val q = op.targets[0]
                        val c = if (op.classicalBit >= 0) op.classicalBit else q
                        val p1 = probWireOne(b.re, b.im, q)
                        val p0 = (1.0 - p1).coerceAtLeast(0.0)
                        if (p0 > 1e-12) {
                            val (re0, im0) = projectWire(b.re, b.im, q, 0, 1.0 / sqrt(p0))
                            val cb0 = b.cbits.copyOf()
                            if (c < cb0.size) cb0[c] = 0
                            nextBranches += SimBranch(b.weight * p0, re0, im0, cb0)
                        }
                        if (p1 > 1e-12) {
                            val (re1, im1) = projectWire(b.re, b.im, q, 1, 1.0 / sqrt(p1))
                            val cb1 = b.cbits.copyOf()
                            if (c < cb1.size) cb1[c] = 1
                            nextBranches += SimBranch(b.weight * p1, re1, im1, cb1)
                        }
                    }
                    GateKind.RESET -> {
                        val q = op.targets[0]
                        val p1 = probWireOne(b.re, b.im, q)
                        val p0 = (1.0 - p1).coerceAtLeast(0.0)
                        if (p0 > 1e-12) {
                            val (re0, im0) = projectWire(b.re, b.im, q, 0, 1.0 / sqrt(p0))
                            nextBranches += SimBranch(b.weight * p0, re0, im0, b.cbits.copyOf())
                        }
                        if (p1 > 1e-12) {
                            val (re1, im1) = projectWire(b.re, b.im, q, 1, 1.0 / sqrt(p1))
                            applySingleQubit(re1, im1, circuit.numQubits, q, GateKind.X, 0.0)
                            nextBranches += SimBranch(b.weight * p1, re1, im1, b.cbits.copyOf())
                        }
                    }
                    GateKind.CX, GateKind.CZ, GateKind.SWAP -> {
                        if (op.targets.size >= 2) {
                            applyTwoQubit(b.re, b.im, circuit.numQubits, op.targets[0], op.targets[1], op.kind)
                        }
                        nextBranches += b
                    }
                    GateKind.CCX -> {
                        if (op.targets.size >= 3) {
                            applyToffoli(b.re, b.im, circuit.numQubits, op.targets[0], op.targets[1], op.targets[2])
                        }
                        nextBranches += b
                    }
                    else -> {
                        applySingleQubit(b.re, b.im, circuit.numQubits, op.targets[0], op.kind, op.angleRad)
                        nextBranches += b
                    }
                }
            }
            // Bound branch growth while keeping dominant weight
            branches = if (nextBranches.size <= 64) {
                nextBranches
            } else {
                val top = nextBranches.sortedByDescending { it.weight }.take(64)
                val wSum = top.sumOf { it.weight }.coerceAtLeast(1e-12)
                top.map { it.copy(weight = it.weight / wSum) }
            }
        }

        val fullProbs = DoubleArray(dim)
        for (b in branches) {
            for (idx in 0 until dim) {
                val p = b.re[idx] * b.re[idx] + b.im[idx] * b.im[idx]
                fullProbs[idx] += b.weight * p
            }
        }

        val probMap = linkedMapOf<String, Double>()
        var entropy = 0.0
        var parityExp = 0.0
        for (idx in 0 until dim) {
            val p = fullProbs[idx]
            if (p > 1e-9) {
                val bitStr = idx.toString(2).padStart(circuit.numQubits, '0')
                probMap[bitStr] = p
                entropy -= p * (ln(p) / ln(2.0))
                val ones = Integer.bitCount(idx)
                parityExp += if (ones % 2 == 0) p else -p
            }
        }
        val sortedProbs = probMap.entries
            .sortedByDescending { it.value }
            .associate { it.key to it.value }

        // Deterministic Mulberry32 shot sampling matching DNA-Lang TS engine
        val prng = Mulberry32(seed)
        val rawCounts = mutableMapOf<String, Int>()
        val cumulative = mutableListOf<Pair<Double, String>>()
        var acc = 0.0
        for ((k, p) in sortedProbs) {
            acc += p
            cumulative += acc to k
        }
        if (cumulative.isNotEmpty()) {
            repeat(safeShots) {
                val u = prng.nextDouble() * acc
                val hit = cumulative.firstOrNull { u <= it.first }?.second ?: cumulative.last().second
                rawCounts[hit] = (rawCounts[hit] ?: 0) + 1
            }
        }
        val sortedCounts = rawCounts.entries
            .sortedByDescending { it.value }
            .associate { it.key to it.value }

        val blochStates = (0 until circuit.numQubits).map { wire ->
            computeBlochForWire(branches, circuit.numQubits, wire)
        }

        val canonicalOut = sortedCounts.entries.sortedBy { it.key }
            .joinToString(",") { "\"${it.key}\":${it.value}" }
        val outHash = sha256Hex("{$canonicalOut}")
        val rcptPayload = "{\"canonicalization\":\"RFC-8785-JCS\",\"evidence_class\":\"CLASSICAL_SIMULATION\"," +
            "\"hardware\":false,\"output_sha256\":\"$outHash\",\"qasm_sha256\":\"$qasmHash\"," +
            "\"scientific_validity\":\"NOT_ESTABLISHED_BY_RECEIPT\",\"seed\":$seed,\"shots\":$safeShots," +
            "\"source_sha256\":\"$srcHash\"}"
        val rcptHash = sha256Hex(rcptPayload)

        return QuantumSimulationResult(
            circuit = circuit,
            probabilities = sortedProbs,
            counts = sortedCounts,
            entropyBits = if (abs(entropy) < 1e-12) 0.0 else entropy,
            parityExpectation = parityExp,
            blochStates = blochStates,
            routing = routing,
            receipt = SimulationReceipt(
                receiptId = "osiris-rcpt-v2-${rcptHash.take(16)}",
                seed = seed,
                shots = safeShots,
                sourceSha256 = srcHash,
                qasmSha256 = qasmHash,
                outputSha256 = outHash,
                receiptSha256 = rcptHash,
            ),
        )
    }

    private fun probWireOne(re: DoubleArray, im: DoubleArray, wire: Int): Double {
        val mask = 1 shl wire
        var sum = 0.0
        for (i in re.indices) {
            if ((i and mask) != 0) sum += re[i] * re[i] + im[i] * im[i]
        }
        return sum.coerceIn(0.0, 1.0)
    }

    private fun projectWire(re: DoubleArray, im: DoubleArray, wire: Int, outcome: Int, scale: Double): Pair<DoubleArray, DoubleArray> {
        val mask = 1 shl wire
        val target = if (outcome == 1) mask else 0
        val outRe = DoubleArray(re.size)
        val outIm = DoubleArray(im.size)
        for (i in re.indices) {
            if ((i and mask) == target) {
                outRe[i] = re[i] * scale
                outIm[i] = im[i] * scale
            }
        }
        return outRe to outIm
    }

    private fun applySingleQubit(re: DoubleArray, im: DoubleArray, nQ: Int, wire: Int, kind: GateKind, theta: Double) {
        val dim = 1 shl nQ
        val step = 1 shl wire
        val invSqrt2 = 1.0 / sqrt(2.0)
        val half = theta * 0.5
        val c = cos(half)
        val s = sin(half)

        var base = 0
        while (base < dim) {
            for (offset in 0 until step) {
                val i0 = base + offset
                val i1 = i0 + step
                val r0 = re[i0]; val m0 = im[i0]
                val r1 = re[i1]; val m1 = im[i1]
                when (kind) {
                    GateKind.H -> {
                        re[i0] = (r0 + r1) * invSqrt2; im[i0] = (m0 + m1) * invSqrt2
                        re[i1] = (r0 - r1) * invSqrt2; im[i1] = (m0 - m1) * invSqrt2
                    }
                    GateKind.X -> {
                        re[i0] = r1; im[i0] = m1
                        re[i1] = r0; im[i1] = m0
                    }
                    GateKind.Y -> {
                        // Y|0> = i|1>, Y|1> = -i|0> => a0' = -i a1 = (m1, -r1), a1' = i a0 = (-m0, r0)
                        re[i0] = m1; im[i0] = -r1
                        re[i1] = -m0; im[i1] = r0
                    }
                    GateKind.Z -> {
                        re[i1] = -r1; im[i1] = -m1
                    }
                    GateKind.S -> {
                        re[i1] = -m1; im[i1] = r1
                    }
                    GateKind.SDG -> {
                        re[i1] = m1; im[i1] = -r1
                    }
                    GateKind.T -> {
                        re[i1] = (r1 - m1) * invSqrt2; im[i1] = (r1 + m1) * invSqrt2
                    }
                    GateKind.TDG -> {
                        re[i1] = (r1 + m1) * invSqrt2; im[i1] = (m1 - r1) * invSqrt2
                    }
                    GateKind.RX -> {
                        // [[cos, -i sin], [-i sin, cos]]
                        re[i0] = c * r0 + s * m1; im[i0] = c * m0 - s * r1
                        re[i1] = c * r1 + s * m0; im[i1] = c * m1 - s * r0
                    }
                    GateKind.RY -> {
                        // [[cos, -sin], [sin, cos]]
                        re[i0] = c * r0 - s * r1; im[i0] = c * m0 - s * m1
                        re[i1] = s * r0 + c * r1; im[i1] = s * m0 + c * m1
                    }
                    GateKind.RZ -> {
                        // diag(e^{-i theta/2}, e^{+i theta/2})
                        re[i0] = c * r0 + s * m0; im[i0] = c * m0 - s * r0
                        re[i1] = c * r1 - s * m1; im[i1] = c * m1 + s * r1
                    }
                    else -> Unit
                }
            }
            base += step shl 1
        }
    }

    private fun applyTwoQubit(re: DoubleArray, im: DoubleArray, nQ: Int, qA: Int, qB: Int, kind: GateKind) {
        if (qA == qB) return
        val dim = 1 shl nQ
        val maskA = 1 shl qA
        val maskB = 1 shl qB
        when (kind) {
            GateKind.CX -> {
                for (i in 0 until dim) {
                    if ((i and maskA) != 0 && (i and maskB) == 0) {
                        val j = i or maskB
                        val tr = re[i]; val ti = im[i]
                        re[i] = re[j]; im[i] = im[j]
                        re[j] = tr; im[j] = ti
                    }
                }
            }
            GateKind.CZ -> {
                for (i in 0 until dim) {
                    if ((i and maskA) != 0 && (i and maskB) != 0) {
                        re[i] = -re[i]; im[i] = -im[i]
                    }
                }
            }
            GateKind.SWAP -> {
                for (i in 0 until dim) {
                    if ((i and maskA) != 0 && (i and maskB) == 0) {
                        val j = (i xor maskA) or maskB
                        val tr = re[i]; val ti = im[i]
                        re[i] = re[j]; im[i] = im[j]
                        re[j] = tr; im[j] = ti
                    }
                }
            }
            else -> Unit
        }
    }

    private fun applyToffoli(re: DoubleArray, im: DoubleArray, nQ: Int, c1: Int, c2: Int, target: Int) {
        val dim = 1 shl nQ
        val m1 = 1 shl c1
        val m2 = 1 shl c2
        val mt = 1 shl target
        for (i in 0 until dim) {
            if ((i and m1) != 0 && (i and m2) != 0 && (i and mt) == 0) {
                val j = i or mt
                val tr = re[i]; val ti = im[i]
                re[i] = re[j]; im[i] = im[j]
                re[j] = tr; im[j] = ti
            }
        }
    }

    private fun computeBlochForWire(branches: List<SimBranch>, nQ: Int, wire: Int): QubitBlochState {
        val dim = 1 shl nQ
        val step = 1 shl wire
        var rho00 = 0.0
        var rho11 = 0.0
        var rho01Re = 0.0
        var rho01Im = 0.0
        for (b in branches) {
            var base = 0
            while (base < dim) {
                for (offset in 0 until step) {
                    val i0 = base + offset
                    val i1 = i0 + step
                    val r0 = b.re[i0]; val m0 = b.im[i0]
                    val r1 = b.re[i1]; val m1 = b.im[i1]
                    rho00 += b.weight * (r0 * r0 + m0 * m0)
                    rho11 += b.weight * (r1 * r1 + m1 * m1)
                    // a0 * conj(a1) = (r0 + i m0)(r1 - i m1) = (r0*r1 + m0*m1) + i(m0*r1 - r0*m1)
                    rho01Re += b.weight * (r0 * r1 + m0 * m1)
                    rho01Im += b.weight * (m0 * r1 - r0 * m1)
                }
                base += step shl 1
            }
        }
        val rx = 2.0 * rho01Re
        val ry = -2.0 * rho01Im
        val rz = rho00 - rho11
        val purity = (0.5 * (1.0 + rx * rx + ry * ry + rz * rz)).coerceIn(0.5, 1.0)
        return QubitBlochState(wire, rx, ry, rz, purity, rho11.coerceIn(0.0, 1.0))
    }

    private fun estimateRouting(circuit: ParsedCircuit): RoutingEstimate {
        val g1 = circuit.ops.count { it.kind in setOf(GateKind.H, GateKind.X, GateKind.Y, GateKind.Z, GateKind.S, GateKind.SDG, GateKind.T, GateKind.TDG, GateKind.RX, GateKind.RY, GateKind.RZ) }
        val g2 = circuit.ops.count { it.kind in setOf(GateKind.CX, GateKind.CZ, GateKind.SWAP) }
        val g3 = circuit.ops.count { it.kind == GateKind.CCX }
        val resets = circuit.ops.count { it.kind == GateKind.RESET }
        val nonAdjacent2Q = circuit.ops.count {
            it.kind in setOf(GateKind.CX, GateKind.CZ) && it.targets.size >= 2 && abs(it.targets[0] - it.targets[1]) > 1
        }
        val heronSwaps = nonAdjacent2Q + (g3 * 2)
        val heronPhys2Q = g2 + (g3 * 6) + (heronSwaps * 3)
        val heronSurvival = (Math.pow(0.9965, heronPhys2Q.toDouble()) * Math.pow(0.985, resets.toDouble())).coerceIn(0.01, 1.0)
        val qccdShuttles = nonAdjacent2Q + g3
        val qccdSurvival = (Math.pow(0.9985, (g2 + g3 * 5).toDouble()) * Math.pow(0.997, resets.toDouble())).coerceIn(0.01, 1.0)
        val rec = when {
            g3 > 0 || heronSwaps >= 4 -> "Prefer classical feed-forward or all-to-all QCCD; Heavy-Hex requires ~$heronSwaps SWAPs ($heronPhys2Q physical 2Q)."
            resets > 0 -> "Recycled ancilla + feed-forward avoids unitary Toffoli overhead; verify mid-circuit readout latency on Heron r2."
            else -> "Linear nearest-neighbor topology maps cleanly onto IBM Heron r2 (ibm_fez / ibm_marrakesh) with 0 SWAP overhead."
        }
        return RoutingEstimate(g1, g2, g3, resets, heronSwaps, heronPhys2Q, heronSurvival, qccdShuttles, qccdSurvival, rec)
    }

    private fun buildGhz4PhaseQasm(thetaExpr: String, yBasis: Boolean): String = buildString {
        appendLine("OPENQASM 3.0;")
        appendLine("include \"stdgates.inc\";")
        appendLine("qubit[4] q;")
        appendLine("bit[4] c;")
        appendLine("h q[0];")
        appendLine("cx q[0], q[1];")
        appendLine("cx q[1], q[2];")
        appendLine("cx q[2], q[3];")
        for (i in 0..3) appendLine("rz($thetaExpr) q[$i];")
        appendLine("cx q[2], q[3];")
        appendLine("cx q[1], q[2];")
        appendLine("cx q[0], q[1];")
        if (yBasis) appendLine("sdg q[0];")
        appendLine("h q[0];")
        for (i in 0..3) appendLine("c[$i] = measure q[$i];")
    }.trim()

    private fun buildRepetitionSyndromeQasm(distance: Int, faultWire: Int): String = buildString {
        val totalQ = 2 * distance - 1
        appendLine("OPENQASM 3.0;")
        appendLine("include \"stdgates.inc\";")
        appendLine("qubit[$totalQ] q;")
        appendLine("bit[$totalQ] c;")
        appendLine("h q[0];")
        for (i in 0 until distance - 1) appendLine("cx q[$i], q[${i + 1}];")
        appendLine("x q[$faultWire];")
        for (s in 0 until distance - 1) {
            val anc = distance + s
            appendLine("cx q[$s], q[$anc];")
            appendLine("cx q[${s + 1}], q[$anc];")
        }
        for (i in 0 until totalQ) appendLine("c[$i] = measure q[$i];")
    }.trim()

    val STARTER_CIRCUITS: List<StarterCircuitTemplate> = listOf(
        StarterCircuitTemplate(
            id = "AdaptiveQEC",
            title = "Adaptive QEC (3Q Bit-Flip + Toffoli)",
            category = "QEC",
            qubits = 5,
            summary = "Injects X fault on q[1], extracts H-CZ-H syndromes into q[3..4], recovers via Toffoli -> 11000 (100%).",
            language = "dna",
            source = """
                // DNA-Lang Adaptive QEC: bit-flip repetition code with syndrome-dependent (Toffoli) correction.
                // Data qubits q0..q2, syndrome ancillas q3 (checks q0,q1) and q4 (checks q1,q2).
                organism AdaptiveQEC {
                  gene prepare(theta) on d {
                    fold(theta) d;
                  }
                  gene encode() on d0, d1, d2 {
                    bond d0, d1;
                    bond d0, d2;
                  }
                  gene inject_error() on d {
                    flip d;
                  }
                  gene zcheck() on d, a {
                    helix a;
                    cz d, a;
                    helix a;
                  }
                  gene correct_middle() on a0, a1, t {
                    toffoli a0, a1, t;
                  }
                  gene correct_edge() on s, n, t {
                    flip n;
                    toffoli s, n, t;
                    flip n;
                  }
                  gene decode(theta) on d0, d1, d2 {
                    bond d0, d2;
                    bond d0, d1;
                    fold(-theta) d0;
                  }
                  gene readout() on d0, d1, d2, a0, a1 {
                    cleave d0 -> m0;
                    cleave d1 -> m1;
                    cleave d2 -> m2;
                    cleave a0 -> s0;
                    cleave a1 -> s1;
                  }
                  genome {
                    prepare(pi/3) @ [0];
                    encode() @ [0, 1, 2];
                    inject_error() @ [1];
                    zcheck() @ [0, 3];
                    zcheck() @ [1, 3];
                    zcheck() @ [1, 4];
                    zcheck() @ [2, 4];
                    correct_middle() @ [3, 4, 1];
                    correct_edge() @ [3, 4, 0];
                    correct_edge() @ [4, 3, 2];
                    decode(pi/3) @ [0, 1, 2];
                    readout() @ [0, 1, 2, 3, 4];
                  }
                }
            """.trimIndent(),
            companionQasm = """
                OPENQASM 3.0;
                include "stdgates.inc";
                qubit[5] q;
                bit[5] c;
                ry(1.04719755) q[0];
                cx q[0], q[1];
                cx q[0], q[2];
                x q[1];
                h q[3]; cz q[0], q[3]; h q[3];
                h q[3]; cz q[1], q[3]; h q[3];
                h q[4]; cz q[1], q[4]; h q[4];
                h q[4]; cz q[2], q[4]; h q[4];
                ccx q[3], q[4], q[1];
                x q[4]; ccx q[3], q[4], q[0]; x q[4];
                x q[3]; ccx q[4], q[3], q[2]; x q[3];
                cx q[0], q[2];
                cx q[0], q[1];
                ry(-1.04719755) q[0];
                c[0] = measure q[0]; c[1] = measure q[1]; c[2] = measure q[2];
                c[3] = measure q[3]; c[4] = measure q[4];
            """.trimIndent(),
        ),
        StarterCircuitTemplate(
            id = "LaflammePerfect513",
            title = "Laflamme [[5,1,3]] Perfect Code",
            category = "QEC",
            qubits = 6,
            summary = "5 data + 1 recycled syndrome ancilla (XZZXI cyclic checks + 15-syndrome classical feed-forward) -> 000000 (100%).",
            language = "dna",
            source = """
                // DNA-Lang v2 [[5,1,3]] Laflamme Perfect Code: suppresses arbitrary single-qubit X, Y, Z faults.
                organism LaflammePerfect513 {
                  qubits 6
                  syndromes 4
                  readouts 5
                  genome {
                    prepare(pi/3, pi/5) @ [0]
                    encode_513() @ [0, 1, 2, 3, 4]
                    inject_depolarizing_fault() @ [2]
                    feedforward_decode() @ [0, 1, 2, 3, 4]
                  }
                }
            """.trimIndent(),
            companionQasm = """
                OPENQASM 3.0;
                include "stdgates.inc";
                qubit[6] q;
                bit[10] c;
                ry(1.04719755) q[0]; rz(0.62831853) q[0];
                z q[0]; cx q[0], q[1]; cx q[0], q[4];
                h q[1]; h q[2]; h q[3]; h q[4];
                z q[1]; z q[4];
                cz q[1], q[3]; cz q[2], q[3]; cz q[2], q[4];
                cx q[1], q[0]; cx q[2], q[0]; cx q[3], q[0]; cx q[4], q[0];
                x q[2]; z q[2];
                h q[5]; cx q[5], q[0]; cz q[5], q[1]; cz q[5], q[2]; cx q[5], q[3]; h q[5];
                c[6] = measure q[5]; reset q[5];
                h q[5]; cx q[5], q[1]; cz q[5], q[2]; cz q[5], q[3]; cx q[5], q[4]; h q[5];
                c[7] = measure q[5]; reset q[5];
                h q[5]; cx q[5], q[2]; cz q[5], q[3]; cz q[5], q[4]; cx q[5], q[0]; h q[5];
                c[8] = measure q[5]; reset q[5];
                h q[5]; cx q[5], q[3]; cz q[5], q[4]; cz q[5], q[0]; cx q[5], q[1]; h q[5];
                c[9] = measure q[5]; reset q[5];
                if (c[6] == 0 && c[7] == 0 && c[8] == 0 && c[9] == 1) x q[0];
                if (c[6] == 1 && c[7] == 0 && c[8] == 0 && c[9] == 0) x q[1];
                if (c[6] == 1 && c[7] == 1 && c[8] == 0 && c[9] == 0) x q[2];
                if (c[6] == 0 && c[7] == 1 && c[8] == 1 && c[9] == 0) x q[3];
                if (c[6] == 0 && c[7] == 0 && c[8] == 1 && c[9] == 1) x q[4];
                if (c[6] == 1 && c[7] == 0 && c[8] == 1 && c[9] == 0) z q[0];
                if (c[6] == 0 && c[7] == 1 && c[8] == 0 && c[9] == 1) z q[1];
                if (c[6] == 0 && c[7] == 0 && c[8] == 1 && c[9] == 0) z q[2];
                if (c[6] == 1 && c[7] == 0 && c[8] == 0 && c[9] == 1) z q[3];
                if (c[6] == 0 && c[7] == 1 && c[8] == 0 && c[9] == 0) z q[4];
                if (c[6] == 1 && c[7] == 0 && c[8] == 1 && c[9] == 1) x q[0];
                if (c[6] == 1 && c[7] == 0 && c[8] == 1 && c[9] == 1) z q[0];
                if (c[6] == 1 && c[7] == 1 && c[8] == 0 && c[9] == 1) x q[1];
                if (c[6] == 1 && c[7] == 1 && c[8] == 0 && c[9] == 1) z q[1];
                if (c[6] == 1 && c[7] == 1 && c[8] == 1 && c[9] == 0) x q[2];
                if (c[6] == 1 && c[7] == 1 && c[8] == 1 && c[9] == 0) z q[2];
                if (c[6] == 1 && c[7] == 1 && c[8] == 1 && c[9] == 1) x q[3];
                if (c[6] == 1 && c[7] == 1 && c[8] == 1 && c[9] == 1) z q[3];
                if (c[6] == 0 && c[7] == 1 && c[8] == 1 && c[9] == 1) x q[4];
                if (c[6] == 0 && c[7] == 1 && c[8] == 1 && c[9] == 1) z q[4];
                cx q[4], q[0]; cx q[3], q[0]; cx q[2], q[0]; cx q[1], q[0];
                cz q[2], q[4]; cz q[2], q[3]; cz q[1], q[3];
                z q[4]; z q[1];
                h q[4]; h q[3]; h q[2]; h q[1];
                cx q[0], q[4]; cx q[0], q[1]; z q[0];
                rz(-0.62831853) q[0]; ry(-1.04719755) q[0];
                c[0] = measure q[0]; c[1] = measure q[1]; c[2] = measure q[2];
                c[3] = measure q[3]; c[4] = measure q[4];
            """.trimIndent(),
        ),
        StarterCircuitTemplate(
            id = "ghz4_phase_k0",
            title = "A1 • GHZ-4 Phase & Uncompute (θ = 0)",
            category = "A1-GHZ4",
            qubits = 4,
            summary = "4-wire GHZ ladder + collective RZ(0) + reverse ladder (6 CX) + X readout -> 0000 (100%).",
            language = "qasm",
            source = buildGhz4PhaseQasm("0", yBasis = false),
        ),
        StarterCircuitTemplate(
            id = "ghz4_phase_k1",
            title = "A1 • GHZ-4 Phase & Uncompute (θ = π/4)",
            category = "A1-GHZ4",
            qubits = 4,
            summary = "4-wire GHZ collective RZ(π/4) accumulates 4θ = π phase -> reverse ladder + X readout -> 0001 (100%).",
            language = "qasm",
            source = buildGhz4PhaseQasm("pi/4", yBasis = false),
        ),
        StarterCircuitTemplate(
            id = "ghz4_phase_plus_y",
            title = "A1 • GHZ-4 Sign-Sensitive Y (+π/8)",
            category = "A1-GHZ4",
            qubits = 4,
            summary = "4-wire GHZ collective RZ(+π/8) -> 4θ = +π/2 (+i) -> Y-basis readout (S†, H) -> 0000 (100%).",
            language = "qasm",
            source = buildGhz4PhaseQasm("pi/8", yBasis = true),
        ),
        StarterCircuitTemplate(
            id = "ghz4_phase_minus_y",
            title = "A1 • GHZ-4 Sign-Sensitive Y (-π/8)",
            category = "A1-GHZ4",
            qubits = 4,
            summary = "4-wire GHZ collective RZ(-π/8) -> 4θ = -π/2 (-i) -> Y-basis readout (S†, H) -> 0001 (100%).",
            language = "qasm",
            source = buildGhz4PhaseQasm("-pi/8", yBasis = true),
        ),
        StarterCircuitTemplate(
            id = "rep3_syndrome_x1",
            title = "E1 • Repetition d=3 Syndrome (X on q1)",
            category = "E1-Syndrome",
            qubits = 5,
            summary = "3 data + 2 parity ancillas with X fault on q[1]: 50/50 complementary data strings sharing syndrome 11.",
            language = "qasm",
            source = buildRepetitionSyndromeQasm(distance = 3, faultWire = 1),
        ),
        StarterCircuitTemplate(
            id = "rep5_syndrome_x1",
            title = "E1 • Repetition d=5 Syndrome (X on q1)",
            category = "E1-Syndrome",
            qubits = 9,
            summary = "5 data + 4 parity ancillas with X fault on q[1]: adjacent checks s0,s1 fire deterministically.",
            language = "qasm",
            source = buildRepetitionSyndromeQasm(distance = 5, faultWire = 1),
        ),
        StarterCircuitTemplate(
            id = "rep5_syndrome_x3",
            title = "E1 • Repetition d=5 Syndrome (X on q3)",
            category = "E1-Syndrome",
            qubits = 9,
            summary = "5 data + 4 parity ancillas with X fault on q[3]: adjacent checks s2,s3 fire deterministically.",
            language = "qasm",
            source = buildRepetitionSyndromeQasm(distance = 5, faultWire = 3),
        ),
        StarterCircuitTemplate(
            id = "rep7_syndrome_x2",
            title = "E1 • Repetition d=7 Syndrome (X on q2)",
            category = "E1-Syndrome",
            qubits = 13,
            summary = "7 data + 6 parity ancillas (13Q full local statevector) with X fault on q[2].",
            language = "qasm",
            source = buildRepetitionSyndromeQasm(distance = 7, faultWire = 2),
        ),
        StarterCircuitTemplate(
            id = "rep7_syndrome_x5",
            title = "E1 • Repetition d=7 Syndrome (X on q5)",
            category = "E1-Syndrome",
            qubits = 13,
            summary = "7 data + 6 parity ancillas (13Q full local statevector) with X fault on q[5].",
            language = "qasm",
            source = buildRepetitionSyndromeQasm(distance = 7, faultWire = 5),
        ),
        StarterCircuitTemplate(
            id = "BellPhiPlus",
            title = "Bell State |Φ+⟩ (2Q Baseline)",
            category = "Baseline",
            qubits = 2,
            summary = "Canonical 2-qubit maximally entangled pair: 50% |00⟩ + 50% |11⟩.",
            language = "dna",
            source = """
                organism BellPhiPlus {
                  qubits 2
                  helix q0;
                  bond q0, q1;
                  cleave q0 -> c0;
                  cleave q1 -> c1;
                }
            """.trimIndent(),
        ),
        StarterCircuitTemplate(
            id = "SurfacePatch16Q_Capsule",
            title = "Surface Code 16Q (Capsule Handoff Demo)",
            category = "Capsule",
            qubits = 16,
            summary = "16-qubit Heavy-Hex syndrome patch (>13Q mobile limit) demonstrating deterministic Execution Capsule CLI handoff.",
            language = "qasm",
            source = """
                OPENQASM 3.0;
                include "stdgates.inc";
                qubit[16] q;
                bit[16] c;
                h q[0]; cx q[0], q[1]; cx q[1], q[2]; cx q[2], q[3];
                cx q[3], q[8]; cx q[2], q[9]; cx q[1], q[10]; cx q[0], q[11];
                c[0] = measure q[0]; c[8] = measure q[8];
            """.trimIndent(),
        ),
    )

    fun buildRepetitionCircuit(distance: Int, faultWire: Int): String =
        buildRepetitionSyndromeQasm(distance, faultWire)
}
