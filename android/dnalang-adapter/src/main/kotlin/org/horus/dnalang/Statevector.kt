// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * Splits a circuit into groups of qubits that never share a two-qubit gate, as HORUS's
 * `research/local_sim.py` does. A qubit used again after its measurement is copied to a spare qubit at
 * that point (deferred measurement), which keeps the outcome distribution exact.
 */
internal object Plan {
    class Step(val name: String, val wires: IntArray, val angle: Double)
    class Group(var width: Int = 0, val steps: MutableList<Step> = mutableListOf(), val bits: MutableList<Pair<Int, Int>> = mutableListOf())

    fun of(circuit: Circuit): List<Group> {
        val lastGate = IntArray(circuit.numQubits) { -1 }
        val parent = IntArray(circuit.numQubits) { it }
        fun find(q: Int): Int { var x = q; while (parent[x] != x) { parent[x] = parent[parent[x]]; x = parent[x] }; return x }
        circuit.ops.forEachIndexed { i, o ->
            if (o.name in Circuit.IDLE || o.name == "measure") return@forEachIndexed
            for (q in o.qubits) lastGate[q] = i
            if (o.qubits.size == 2) parent[find(o.qubits[0])] = find(o.qubits[1])
        }
        val groups = linkedMapOf<Int, Group>()
        val where = IntArray(circuit.numQubits) { -1 }
        circuit.ops.forEachIndexed { i, o ->
            if (o.name in Circuit.IDLE) return@forEachIndexed
            val g = groups.getOrPut(find(o.qubits[0])) { Group() }
            fun local(q: Int): Int { if (where[q] < 0) where[q] = g.width++; return where[q] }
            if (o.name != "measure") {
                g.steps += Step(o.name, IntArray(o.qubits.size) { local(o.qubits[it]) }, o.param ?: 0.0)
                return@forEachIndexed
            }
            var q = local(o.qubits[0])
            if (lastGate[o.qubits[0]] > i) {
                g.steps += Step(COPY, intArrayOf(q, g.width), 0.0)
                q = g.width++
            }
            g.bits += q to o.cbit!!
        }
        return groups.values.filter { it.bits.isNotEmpty() }
    }

    /** A noiseless CX onto a fresh qubit; it records a measurement and is not a gate of the circuit. */
    const val COPY = "copy"
}

/** Exact, noiseless amplitudes. Bit q of an index is local qubit q. */
internal object Statevector {
    const val MAX_QUBITS = 20
    private const val MAX_WORK = 1L shl 31
    private const val ROUNDING = 1e-14  // a smaller probability is floating-point residue, not a possible outcome
    private val R = sqrt(0.5)

    fun limit(circuit: Circuit): String? = limit(Plan.of(circuit))

    private fun limit(groups: List<Plan.Group>): String? {
        val widest = groups.maxOfOrNull { it.width } ?: 0
        if (widest > MAX_QUBITS) {
            return "$widest qubits are entangled together (a qubit used again after its measurement counts twice) " +
                "and the statevector stops at $MAX_QUBITS"
        }
        val work = groups.sumOf { (it.steps.size + 1L) shl it.width }
        return if (work > MAX_WORK) "${groups.sumOf { it.steps.size }} gates on up to $widest entangled qubits would take too long on this device" else null
    }

    fun distributions(circuit: Circuit, checkpoint: () -> Unit): List<Simulator.Part> {
        val groups = Plan.of(circuit)
        limit(groups)?.let { throw SimulatorLimit(it) }
        return groups.map { g ->
            val re = DoubleArray(1 shl g.width)
            val im = DoubleArray(1 shl g.width)
            re[0] = 1.0
            for (s in g.steps) { checkpoint(); apply(re, im, s.name, s.wires, s.angle) }
            // Sum out unmeasured qubits; position k of a value is the k-th measured qubit.
            val kept = g.bits.map { it.first }.distinct().sorted()
            val probs = DoubleArray(1 shl kept.size)
            for (i in re.indices) {
                var v = 0
                for (k in kept.indices) v = v or (((i ushr kept[k]) and 1) shl k)
                probs[v] += re[i] * re[i] + im[i] * im[i]
            }
            val values = probs.indices.filter { probs[it] > ROUNDING }.toIntArray()
            Simulator.Finite(values, DoubleArray(values.size) { probs[values[it]] }, g.bits.map { (q, c) -> kept.indexOf(q) to c })
        }
    }

    /** Apply a gate; with [conjugate] its complex conjugate, which is what the column side of a density matrix needs. */
    fun apply(re: DoubleArray, im: DoubleArray, name: String, wires: IntArray, angle: Double, conjugate: Boolean = false) {
        val sign = if (conjugate) -1.0 else 1.0
        if (wires.size == 2) return two(re, im, name, 1 shl wires[0], 1 shl wires[1], angle, sign)
        val c = cos(angle / 2)
        val s = sin(angle / 2)
        val q = 1 shl wires[0]
        when (name) {
            "x" -> matrix(re, im, q, 0.0, 0.0, 1.0, 0.0, 1.0, 0.0, 0.0, 0.0)
            "y" -> matrix(re, im, q, 0.0, 0.0, 0.0, -sign, 0.0, sign, 0.0, 0.0)
            "z" -> phase(re, im, q, 1.0, 0.0, -1.0, 0.0)
            "h" -> matrix(re, im, q, R, 0.0, R, 0.0, R, 0.0, -R, 0.0)
            "s" -> phase(re, im, q, 1.0, 0.0, 0.0, sign)
            "t" -> phase(re, im, q, 1.0, 0.0, R, sign * R)
            "sx" -> matrix(re, im, q, 0.5, sign * 0.5, 0.5, -sign * 0.5, 0.5, -sign * 0.5, 0.5, sign * 0.5)
            "rx" -> matrix(re, im, q, c, 0.0, 0.0, -sign * s, 0.0, -sign * s, c, 0.0)
            "ry" -> matrix(re, im, q, c, 0.0, -s, 0.0, s, 0.0, c, 0.0)
            "rz" -> phase(re, im, q, c, -sign * s, c, sign * s)
            else -> throw IrError("no simulator rule for '$name'")
        }
    }

    private fun matrix(
        re: DoubleArray, im: DoubleArray, q: Int,
        ar: Double, ai: Double, br: Double, bi: Double, cr: Double, ci: Double, dr: Double, di: Double,
    ) {
        var base = 0
        while (base < re.size) {
            for (i in base until base + q) {
                val j = i + q
                val xr = re[i]; val xi = im[i]; val yr = re[j]; val yi = im[j]
                re[i] = ar * xr - ai * xi + br * yr - bi * yi
                im[i] = ar * xi + ai * xr + br * yi + bi * yr
                re[j] = cr * xr - ci * xi + dr * yr - di * yi
                im[j] = cr * xi + ci * xr + dr * yi + di * yr
            }
            base += 2 * q
        }
    }

    private fun phase(re: DoubleArray, im: DoubleArray, q: Int, ar: Double, ai: Double, dr: Double, di: Double) {
        for (i in re.indices) if (i and q == 0) scale(re, im, i, ar, ai) else scale(re, im, i, dr, di)
    }

    private fun scale(re: DoubleArray, im: DoubleArray, i: Int, r: Double, m: Double) {
        val x = re[i]
        re[i] = r * x - m * im[i]
        im[i] = r * im[i] + m * x
    }

    private fun exchange(re: DoubleArray, im: DoubleArray, i: Int, j: Int) {
        val r = re[i]; re[i] = re[j]; re[j] = r
        val m = im[i]; im[i] = im[j]; im[j] = m
    }

    private fun two(re: DoubleArray, im: DoubleArray, name: String, a: Int, b: Int, angle: Double, sign: Double) {
        val both = a or b
        when (name) {
            "cx", Plan.COPY -> for (i in re.indices) if (i and both == a) exchange(re, im, i, i or b)
            "swap" -> for (i in re.indices) if (i and both == a) exchange(re, im, i, i xor both)
            "cz" -> for (i in re.indices) if (i and both == both) { re[i] = -re[i]; im[i] = -im[i] }
            "rzz" -> {
                val c = cos(angle / 2)
                val s = sign * sin(angle / 2)
                for (i in re.indices) {
                    val equal = (i and a == 0) == (i and b == 0)
                    scale(re, im, i, c, if (equal) -s else s)
                }
            }
            else -> throw IrError("no simulator rule for '$name'")
        }
    }
}

/** The exact mixed state under a [NoiseModel]. rho[row, column] is stored at index row + (column shl width). */
internal object DensityMatrix {
    const val MAX_QUBITS = 10
    private const val MAX_BITS = 16
    private const val MAX_WORK = 1L shl 31
    private const val ROUNDING = 1e-14

    fun distributions(circuit: Circuit, noise: NoiseModel, checkpoint: () -> Unit): List<Simulator.Part> {
        val groups = Plan.of(circuit)
        val widest = groups.maxOf { it.width }
        if (widest > MAX_QUBITS) throw SimulatorLimit(
            "$widest qubits are entangled together (a qubit used again after its measurement counts twice) and the " +
                "noisy simulator stops at $MAX_QUBITS")
        if (groups.any { it.bits.size > MAX_BITS }) throw SimulatorLimit("the noisy simulator reads at most $MAX_BITS bits per entangled group")
        if (groups.sumOf { (it.steps.size + 1L) shl (2 * it.width + 1) } > MAX_WORK) {
            throw SimulatorLimit("${groups.sumOf { it.steps.size }} gates on up to $widest qubits would take too long with noise on this device")
        }
        return groups.map { g ->
            val n = g.width
            val re = DoubleArray(1 shl (2 * n))
            val im = DoubleArray(1 shl (2 * n))
            re[0] = 1.0
            for (s in g.steps) {
                checkpoint()
                Statevector.apply(re, im, s.name, s.wires, s.angle)
                Statevector.apply(re, im, s.name, IntArray(s.wires.size) { s.wires[it] + n }, s.angle, conjugate = true)
                if (s.name == Plan.COPY) continue
                val p = if (s.wires.size == 1) noise.p1 else noise.p2
                if (p > 0) depolarize(re, im, n, s.wires, p)
            }
            var probs = DoubleArray(1 shl g.bits.size)
            for (i in 0 until (1 shl n)) {
                var v = 0
                g.bits.forEachIndexed { k, (q, _) -> v = v or (((i ushr q) and 1) shl k) }
                probs[v] += re[i or (i shl n)]
            }
            if (noise.flip > 0) for (k in g.bits.indices) {
                val old = probs
                probs = DoubleArray(old.size) { (1 - noise.flip) * old[it] + noise.flip * old[it xor (1 shl k)] }
            }
            val values = probs.indices.filter { probs[it] > ROUNDING }.toIntArray()
            Simulator.Finite(values, DoubleArray(values.size) { probs[values[it]] }, g.bits.mapIndexed { k, (_, c) -> k to c })
        }
    }

    /** With probability p, one of the 4^k - 1 non-identity Paulis: rho becomes f*rho + (1-f) * (I/2^k tensor trace). */
    private fun depolarize(re: DoubleArray, im: DoubleArray, n: Int, wires: IntArray, p: Double) {
        val dim = 1 shl wires.size
        val keep = 1 - p * dim * dim / (dim * dim - 1)
        val offset = IntArray(dim) { v -> wires.indices.sumOf { k -> ((v shr k) and 1) shl wires[k] } }
        val mask = offset[dim - 1]
        val full = mask or (mask shl n)
        for (base in re.indices) {
            if (base and full != 0) continue
            var tr = 0.0
            var ti = 0.0
            for (o in offset) { val i = base or o or (o shl n); tr += re[i]; ti += im[i] }
            for (r in offset) for (c in offset) {
                val i = base or r or (c shl n)
                re[i] *= keep
                im[i] *= keep
                if (r == c) { re[i] += (1 - keep) * tr / dim; im[i] += (1 - keep) * ti / dim }
            }
        }
    }
}
