// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

import java.math.BigDecimal

/** The circuit is outside what the chosen simulator can do on this device. The message says what to change. */
class SimulatorLimit(message: String) : IllegalArgumentException(message)

/**
 * A stated noise model, always simulated exactly as a density matrix:
 *  - after each one-qubit gate (echo pulses included), with probability [oneQubit] a random X, Y or Z hits it;
 *  - after each two-qubit gate, with probability [twoQubit] one of the 15 non-identity Pauli pairs hits it;
 *  - each measured bit is flipped with probability [readout].
 * Waits add no noise, so this model cannot show a benefit of decoupling.
 * Probabilities are decimal strings, so records stay free of floating point.
 */
data class NoiseModel(val oneQubit: String, val twoQubit: String, val readout: String) {
    val p1 = probability(oneQubit, 0.75, "one-qubit")
    val p2 = probability(twoQubit, 0.9375, "two-qubit")
    val flip = probability(readout, 0.5, "readout")

    init { require(p1 > 0 || p2 > 0 || flip > 0) { "a noise model needs at least one probability above 0" } }

    fun toRecord(): Map<String, Any?> = mapOf(
        "model" to MODEL, "one_qubit" to oneQubit, "two_qubit" to twoQubit, "readout_flip" to readout,
    )

    companion object {
        const val MODEL = "pauli-depolarizing+readout-flip"

        private fun probability(text: String, max: Double, what: String): Double {
            val d = if (FORM.matches(text)) BigDecimal(text).toDouble() else null
            require(d != null && d <= max) { "the $what error must be a plain decimal between 0 and $max" }
            return d
        }
        private val FORM = Regex("""[0-9]+(\.[0-9]{1,12})?""")
    }
}

enum class Engine(val label: String, val title: String) {
    STATEVECTOR("horus-kotlin-statevector 1", "Statevector (exact)"),
    STABILIZER("horus-kotlin-stabilizer 1", "Stabilizer (Clifford only)"),
    DENSITY_MATRIX("horus-kotlin-density-matrix 1", "Density matrix (noise model)"),
}

/** Outcomes are strings with c[0] on the right, as Qiskit prints them. */
class SimulationResult(
    val engine: Engine,
    val noise: NoiseModel?,
    val counts: Map<String, Int>,
    /** The exact distribution the counts were drawn from, or null when it has too many outcomes to list. */
    val probabilities: Map<String, Double>?,
) {
    /** HORUS's execution tier (`ExecutionTier` in research/contracts.py). Nothing here can say HARDWARE. */
    val tier: String get() = if (noise == null) IDEAL else NOISY

    companion object {
        const val IDEAL = "IDEAL SIM"
        const val NOISY = "NOISY SIM"
    }
}

object Simulator {
    const val MAX_SHOTS = 1_000_000
    const val MAX_LISTED = 4096
    private const val MAX_DRAWS = 20_000_000L

    /**
     * Run [circuit]. [engine] null picks one: density matrix when there is [noise], else the statevector,
     * else the stabilizer tableau if the circuit is Clifford and too wide for the statevector.
     */
    fun run(
        circuit: Circuit, shots: Int, seed: Long, engine: Engine? = null, noise: NoiseModel? = null,
        maxListed: Int = MAX_LISTED, checkpoint: () -> Unit = {},
    ): SimulationResult {
        require(shots in 1..MAX_SHOTS) { "shots must be between 1 and $MAX_SHOTS" }
        require(seed in 0 until (1L shl 53)) { "seed must be a whole number from 0 to 2^53 - 1" }
        if (circuit.numCbits == 0) throw SimulatorLimit("nothing is measured: add a 'cleave q -> c;' to read a result")
        if (noise != null && engine != null && engine != Engine.DENSITY_MATRIX) {
            throw SimulatorLimit("${engine.title} has no noise model: turn noise off or use the density matrix")
        }
        if (noise == null && engine == Engine.DENSITY_MATRIX) throw SimulatorLimit("the density matrix run needs a noise model")
        val chosen = engine ?: if (noise != null) Engine.DENSITY_MATRIX else {
            val why = Statevector.limit(circuit)
            if (why != null && Stabilizer.firstNonClifford(circuit) == null) Engine.STABILIZER else Engine.STATEVECTOR
        }
        val parts = when (chosen) {
            Engine.STATEVECTOR -> Statevector.distributions(circuit, checkpoint)
            Engine.STABILIZER -> Stabilizer.outcomes(circuit, checkpoint)
            Engine.DENSITY_MATRIX -> DensityMatrix.distributions(circuit, noise!!, checkpoint)
        }
        val draws = shots.toLong() * parts.sumOf { it.drawsPerShot }
        if (draws > MAX_DRAWS) throw SimulatorLimit("$shots shots would need $draws random draws; use at most ${maxOf(1, MAX_DRAWS * shots / draws)} shots")
        return SimulationResult(chosen, noise, sample(parts, circuit.numCbits, shots, seed, checkpoint), list(parts, circuit.numCbits, maxListed))
    }

    /** An independent piece of the outcome: its own classical bits and how to draw and list their values. */
    internal interface Part {
        val drawsPerShot: Int
        /** log2 of an upper bound on the number of outcomes. */
        val outcomes: Long
        /** Draw one value per shot. Equal values mean equal outcomes. */
        fun draw(rng: PyRandom, shots: Int): IntArray
        fun list(): List<Pair<Int, Double>>
        /** Write the classical bits of [value] into [out], where out[c] is bit c. */
        fun write(value: Int, out: BooleanArray)
    }

    private fun text(bits: BooleanArray) = String(CharArray(bits.size) { if (bits[bits.size - 1 - it]) '1' else '0' })

    private fun sample(parts: List<Part>, width: Int, shots: Int, seed: Long, checkpoint: () -> Unit): Map<String, Int> {
        val rng = PyRandom(seed)
        // Join the parts shot by shot: each distinct joint outcome so far gets a small id.
        var ids = IntArray(shots)
        var joint: List<IntArray> = listOf(IntArray(0))
        for (part in parts) {
            checkpoint()
            val values = part.draw(rng, shots)
            val seen = HashMap<Long, Int>()
            val nextJoint = ArrayList<IntArray>()
            for (s in 0 until shots) {
                ids[s] = seen.getOrPut((ids[s].toLong() shl 32) or values[s].toLong()) {
                    nextJoint += joint[ids[s]] + values[s]
                    nextJoint.size - 1
                }
            }
            joint = nextJoint
        }
        val n = IntArray(joint.size)
        for (id in ids) n[id]++
        val counts = sortedMapOf<String, Int>()
        joint.forEachIndexed { id, values ->
            val bits = BooleanArray(width)
            parts.forEachIndexed { k, part -> part.write(values[k], bits) }
            counts[text(bits)] = n[id]
        }
        return counts
    }

    private fun list(parts: List<Part>, width: Int, max: Int): Map<String, Double>? {
        if (parts.any { it.outcomes > max }) return null
        var joint = listOf(BooleanArray(width) to 1.0)
        for (part in parts) {
            val own = part.list()
            if (joint.size.toLong() * own.size > max) return null
            joint = joint.flatMap { (bits, p) -> own.map { (v, q) -> bits.copyOf().also { part.write(v, it) } to p * q } }
        }
        return joint.associateTo(sortedMapOf()) { (bits, p) -> text(bits) to p }
    }

    /** A finite distribution over integer values, drawn the way Python's local_sim.py draws it. */
    internal class Finite(
        private val values: IntArray, private val weights: DoubleArray, private val bits: List<Pair<Int, Int>>,
    ) : Part {
        override val drawsPerShot get() = 1
        override val outcomes get() = values.size.toLong()
        override fun list() = values.indices.map { values[it] to weights[it] }
        override fun write(value: Int, out: BooleanArray) {
            for ((position, c) in bits) out[c] = (value shr position) and 1 == 1
        }
        override fun draw(rng: PyRandom, shots: Int): IntArray {
            val limits = DoubleArray(weights.size)
            var acc = 0.0
            for (i in weights.indices) { acc += weights[i]; limits[i] = acc }
            return IntArray(shots) {
                val x = rng.nextDouble() * acc
                // bisect_right(limits, x, 0, last)
                var lo = 0
                var hi = limits.size - 1
                while (lo < hi) { val mid = (lo + hi) ushr 1; if (x < limits[mid]) hi = mid else lo = mid + 1 }
                values[lo]
            }
        }
    }
}
