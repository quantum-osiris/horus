// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

import kotlin.math.PI

/**
 * Aaronson-Gottesman tableau for Clifford circuits only. Any other gate is refused by name, so a
 * non-Clifford circuit can never get an answer from here.
 *
 * Row signs are kept as XORs of the random measurement outcomes seen so far. One pass therefore gives every
 * measured bit as a formula, and the outcomes are exactly the 2^k assignments of the k random ones, equally likely.
 */
internal object Stabilizer {
    const val MAX_QUBITS = 512
    private const val MAX_WORK = 1L shl 33

    /** Quarter turns of an angle, or null. The angle must be the double nearest k*pi/2, with no tolerance. */
    private fun quarterTurns(angle: Double): Int? {
        val k = Math.rint(angle / (PI / 2))
        return if (Math.abs(k) <= 1 shl 20 && k * (PI / 2) == angle) Math.floorMod(k.toLong(), 4L).toInt() else null
    }

    fun firstNonClifford(circuit: Circuit): String? {
        for ((i, o) in circuit.ops.withIndex()) {
            if (o.name == "t" || (o.param != null && quarterTurns(o.param) == null)) {
                return "operation ${i + 1}, ${o.name}${o.param?.let { "(${FloatText.repr(it)})" } ?: ""} on qubit ${o.qubits.joinToString(", ")}"
            }
        }
        return null
    }

    fun outcomes(circuit: Circuit, checkpoint: () -> Unit): List<Simulator.Part> {
        firstNonClifford(circuit)?.let { throw SimulatorLimit("not a Clifford circuit: $it. Use the statevector instead") }
        val active = circuit.ops.filter { it.name !in Circuit.IDLE }.flatMap { it.qubits }.distinct().sorted()
        if (active.size > MAX_QUBITS) throw SimulatorLimit("${active.size} qubits are used and the stabilizer simulator stops at $MAX_QUBITS")
        val measured = circuit.count("measure").toLong()
        val rows = 2L * active.size + 1
        if (measured * rows * (active.size / 64 + 1) * 4 + circuit.ops.size * rows > MAX_WORK) {
            throw SimulatorLimit("$measured measurements on ${active.size} qubits would take too long on this device")
        }
        val index = active.withIndex().associate { (i, q) -> q to i }
        val t = Tableau(active.size, measured.toInt())
        val formulas = ArrayList<Pair<Int, LongArray>>()
        for (o in circuit.ops) {
            if (o.name in Circuit.IDLE) continue
            checkpoint()
            val q = o.qubits.map(index::getValue)
            if (o.name == "measure") formulas += o.cbit!! to t.measure(q[0])
            else t.gate(o.name, q[0], q.getOrElse(1) { -1 }, o.param?.let { quarterTurns(it)!! } ?: 0)
        }
        // Bits that share no random variable are independent; one part holds them all and draws k fair coins per shot.
        return listOf(Affine(formulas, t.random))
    }

    /** Sign words: bit 0 is the constant, bit v+1 the v-th random outcome. */
    private class Tableau(val n: Int, measurements: Int) {
        private val words = n / 64 + 1
        private val signWords = (measurements + 1) / 64 + 1
        // Rows 0..n-1 destabilizers, n..2n-1 stabilizers, 2n scratch.
        private val x = Array(2 * n + 1) { LongArray(words) }
        private val z = Array(2 * n + 1) { LongArray(words) }
        private val r = Array(2 * n + 1) { LongArray(signWords) }
        var random = 0
            private set

        init { for (i in 0 until n) { set(x[i], i); set(z[n + i], i) } }

        private fun set(a: LongArray, i: Int) { a[i shr 6] = a[i shr 6] or (1L shl (i and 63)) }
        private fun bit(a: LongArray, i: Int) = (a[i shr 6] ushr (i and 63)) and 1L

        private fun h(q: Int) {
            val w = q shr 6; val m = 1L shl (q and 63)
            for (i in 0 until 2 * n) {
                val a = x[i][w] and m; val b = z[i][w] and m
                if (a != 0L && b != 0L) r[i][0] = r[i][0] xor 1L
                x[i][w] = (x[i][w] and m.inv()) or b
                z[i][w] = (z[i][w] and m.inv()) or a
            }
        }
        private fun s(q: Int) {
            for (i in 0 until 2 * n) {
                val a = bit(x[i], q)
                r[i][0] = r[i][0] xor (a and bit(z[i], q))
                z[i][q shr 6] = z[i][q shr 6] xor (a shl (q and 63))
            }
        }
        private fun pauli(q: Int, flipX: Boolean, flipZ: Boolean) {
            // X flips the sign of rows with a Z part, Z those with an X part, Y those with exactly one.
            for (i in 0 until 2 * n) r[i][0] = r[i][0] xor
                ((if (flipX) bit(z[i], q) else 0L) xor (if (flipZ) bit(x[i], q) else 0L))
        }
        private fun cx(a: Int, b: Int) {
            for (i in 0 until 2 * n) {
                val xa = bit(x[i], a); val zb = bit(z[i], b)
                r[i][0] = r[i][0] xor (xa and zb and (bit(x[i], b) xor bit(z[i], a) xor 1L))
                x[i][b shr 6] = x[i][b shr 6] xor (xa shl (b and 63))
                z[i][a shr 6] = z[i][a shr 6] xor (zb shl (a and 63))
            }
        }
        private fun quarter(q: Int, turns: Int) {
            if (turns and 2 != 0) pauli(q, flipX = false, flipZ = true)
            if (turns and 1 != 0) s(q)
        }

        fun gate(name: String, a: Int, b: Int, turns: Int) {
            when (name) {
                "h" -> h(a)
                "x" -> pauli(a, flipX = true, flipZ = false)
                "y" -> pauli(a, flipX = true, flipZ = true)
                "z" -> pauli(a, flipX = false, flipZ = true)
                "s" -> s(a)
                "sx" -> { h(a); s(a); h(a) }
                "rz" -> quarter(a, turns)
                "rx" -> { h(a); quarter(a, turns); h(a) }
                "ry" -> { quarter(a, 3); h(a); quarter(a, turns); h(a); s(a) }
                "cx" -> cx(a, b)
                "cz" -> { h(b); cx(a, b); h(b) }
                "swap" -> { cx(a, b); cx(b, a); cx(a, b) }
                "rzz" -> { cx(a, b); quarter(b, turns); cx(a, b) }
                else -> throw SimulatorLimit("not a Clifford circuit: gate '$name'. Use the statevector instead")
            }
        }

        /** Row [h] becomes row [i] times row [h], with the sign. */
        private fun multiply(h: Int, i: Int) {
            // Count the +i and -i factors of the single-qubit Pauli products, 64 qubits at a time.
            var phase = 0
            for (w in 0 until words) {
                val x1 = x[i][w]; val z1 = z[i][w]; val x2 = x[h][w]; val z2 = z[h][w]
                val plus = (x1 and z1 and z2 and x2.inv()) or (x1 and z1.inv() and z2 and x2) or (x1.inv() and z1 and x2 and z2.inv())
                val minus = (x1 and z1 and x2 and z2.inv()) or (x1 and z1.inv() and z2 and x2.inv()) or (x1.inv() and z1 and x2 and z2)
                phase += java.lang.Long.bitCount(plus) - java.lang.Long.bitCount(minus)
                x[h][w] = x2 xor x1
                z[h][w] = z2 xor z1
            }
            for (w in 0 until signWords) r[h][w] = r[h][w] xor r[i][w]
            if (Math.floorMod(phase, 4) >= 2) r[h][0] = r[h][0] xor 1L
        }

        /** The outcome of measuring Z on [q], as a sign word. */
        fun measure(q: Int): LongArray {
            val p = (n until 2 * n).firstOrNull { bit(x[it], q) == 1L }
            if (p != null) {
                for (i in 0 until 2 * n) if (i != p && bit(x[i], q) == 1L) multiply(i, p)
                x[p].copyInto(x[p - n]); z[p].copyInto(z[p - n]); r[p].copyInto(r[p - n])
                x[p].fill(0); z[p].fill(0); r[p].fill(0)
                set(z[p], q)
                set(r[p], ++random)
                return r[p].copyOf()
            }
            val scratch = 2 * n
            x[scratch].fill(0); z[scratch].fill(0); r[scratch].fill(0)
            for (i in 0 until n) if (bit(x[i], q) == 1L) multiply(scratch, i + n)
            return r[scratch].copyOf()
        }
    }

    /** Measured bits as XORs of [variables] fair coins. */
    private class Affine(private val formulas: List<Pair<Int, LongArray>>, private val variables: Int) : Simulator.Part {
        private val drawn = ArrayList<LongArray>()
        override val drawsPerShot get() = variables
        override val outcomes get() = if (variables < 62) 1L shl variables else Long.MAX_VALUE

        override fun draw(rng: PyRandom, shots: Int): IntArray {
            drawn.clear()
            val seen = HashMap<String, Int>()
            return IntArray(shots) {
                val v = LongArray(variables / 64 + 1).also { it[0] = 1L }
                for (k in 1..variables) if (rng.nextDouble() < 0.5) v[k shr 6] = v[k shr 6] or (1L shl (k and 63))
                seen.getOrPut(v.joinToString(",")) { drawn += v; drawn.size - 1 }
            }
        }

        override fun list(): List<Pair<Int, Double>> {
            drawn.clear()
            return (0 until (1 shl variables)).map { drawn += longArrayOf((it.toLong() shl 1) or 1L); it to 1.0 / (1 shl variables) }
        }

        override fun write(value: Int, out: BooleanArray) {
            val v = drawn[value]
            for ((c, f) in formulas) {
                var parity = 0
                for (w in v.indices) if (w < f.size) parity = parity xor (java.lang.Long.bitCount(f[w] and v[w]) and 1)
                out[c] = parity == 1
            }
        }
    }
}
