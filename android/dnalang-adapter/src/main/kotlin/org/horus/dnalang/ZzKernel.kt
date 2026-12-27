// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

import kotlin.math.PI

/**
 * One entry of a ZZ-feature-map quantum kernel as a program for the workbench: K(x, y) = |<phi(y)|phi(x)>|^2 is the
 * probability of reading all zeros.
 *
 * The map is dnalang-core's `qkernel` family "zz" (Havlicek et al. 2019, with neighbouring pairs only): [reps] times
 * H on every qubit, rz(2 x_i) on qubit i, and rz(2 (pi - x_i)(pi - x_j)) on the parity of qubits i and j = i + 1.
 */
object ZzKernel {
    const val MAX_FEATURES = 8

    fun source(x: List<Double>, y: List<Double>, reps: Int = 2): String {
        require(x.size == y.size) { "both points need the same number of features" }
        require(x.size in 1..MAX_FEATURES) { "use 1 to $MAX_FEATURES features" }
        require(reps in 1..4) { "use 1 to 4 repetitions" }
        require((x + y).all { it.isFinite() && kotlin.math.abs(it) <= 1000 }) { "features must be numbers between -1000 and 1000" }
        val n = x.size
        val all = (0 until n).joinToString(", ")
        val lines = mutableListOf<String>()
        fun phases(v: List<Double>, sign: Int) {
            for (i in 0 until n) lines += "phase(${number(sign * 2 * v[i])}) @ [$i];"
            for (i in 0 until n - 1) lines += "pair(${number(sign * 2 * (PI - v[i]) * (PI - v[i + 1]))}) @ [$i, ${i + 1}];"
        }
        repeat(reps) {
            for (i in 0 until n) lines += "mix() @ [$i];"
            phases(x, 1)
        }
        // The inverse map: all phases commute, so only the order of layers is reversed.
        repeat(reps) {
            phases(y, -1)
            for (i in 0 until n) lines += "mix() @ [$i];"
        }
        for (i in 0 until n) lines += "read() @ [$i];"
        return buildString {
            append("// ZZ feature map kernel, $reps repetition${if (reps == 1) "" else "s"}. K(x, y) is the probability of ${"0".repeat(n)}.\n")
            append("// x = $x\n// y = $y\n// Qubits: $all\n")
            append("lang dna 0.5;\n\norganism ZzKernel {\n")
            append("  gene mix() on q { helix q; }\n")
            append("  gene phase(a: angle) on q { rz(a) q; }\n")
            if (n > 1) append("  gene pair(a: angle) on p, q { bond p, q; rz(a) q; bond p, q; }\n")
            append("  gene read() on q { cleave q -> m; }\n\n  genome {\n")
            for (l in lines) append("    $l\n")
            append("  }\n}\n")
        }
    }

    private fun number(v: Double) = FloatText.repr(if (v == 0.0) 0.0 else v)
}
