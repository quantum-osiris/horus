// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

import java.security.MessageDigest

fun sha256Hex(data: ByteArray): String {
    val hex = "0123456789abcdef"
    val out = StringBuilder(64)
    for (b in MessageDigest.getInstance("SHA-256").digest(data)) {
        out.append(hex[(b.toInt() shr 4) and 15]).append(hex[b.toInt() and 15])
    }
    return out.toString()
}

fun sha256Hex(text: String): String = sha256Hex(text.toByteArray(Charsets.UTF_8))

/** One operation on physical qubits. [param] is an angle in radians, [duration] an exact time in seconds. */
data class Op(
    val name: String,
    val qubits: List<Int>,
    val param: Double? = null,
    val duration: Rational? = null,
    val cbit: Int? = null,
)

/** The flat circuit IR ("QC-IR"). Ported from dnalang-core `dnalang/qc_ir.py`; digests and QASM are byte-identical. */
class Circuit(val numQubits: Int, val numCbits: Int, val ops: List<Op>, val name: String = "circuit") {

    init {
        ops.forEachIndexed { i, o ->
            fun bad(why: String): Nothing = throw IrError("Op #$i (${o.name}) $why")
            if (o.qubits.isEmpty()) bad("has no qubits")
            for (q in o.qubits) if (q !in 0 until numQubits) bad("qubit index $q out of range [0, $numQubits)")
            if (o.qubits.toSet().size != o.qubits.size) bad("binds duplicate qubits ${o.qubits}")
            val width = when (o.name) { in ONE_QUBIT, "delay", "measure" -> 1; in TWO_QUBIT -> 2; "barrier" -> null; else -> bad("is not supported") }
            if (width != null && o.qubits.size != width) bad("expects $width qubit(s), got ${o.qubits.size}")
            if ((o.param != null) != (o.name in ROTATIONS)) bad("has the wrong number of parameters")
            if (o.param != null && !o.param.isFinite()) bad("has a non-finite parameter")
            if ((o.duration != null) != (o.name == "delay")) bad("has a misplaced duration")
            if (o.duration != null && o.duration.signum() < 0) bad("has a negative duration")
            if ((o.cbit != null) != (o.name == "measure")) bad("has a misplaced classical bit")
            if (o.cbit != null && o.cbit !in 0 until numCbits) bad("classical bit ${o.cbit} out of range [0, $numCbits)")
        }
    }

    fun count(name: String): Int = ops.count { it.name == name }
    val twoQubitCount: Int get() = ops.count { it.name in TWO_QUBIT }

    fun depth(): Int {
        val level = IntArray(numQubits)
        for (o in ops) {
            if (o.name == "barrier") continue
            val t = o.qubits.maxOf { level[it] } + 1
            for (q in o.qubits) level[q] = t
        }
        return level.maxOrNull() ?: 0
    }

    /** The compiler's own canonical rows (Python `json.dumps`, not RFC 8785). The IR digest is taken over this text. */
    fun canonical(): String = ops.joinToString(",", "[", "]") { o ->
        val p = o.param?.let { FloatText.repr(FloatText.round12(it)) } ?: ""
        val d = o.duration?.let { "\"${Timing.canonical(it)}\"" } ?: "null"
        "[\"${o.name}\",[${o.qubits.joinToString(",")}],[$p],$d,${o.cbit ?: "null"}]"
    }

    fun sha256(): String = sha256Hex(canonical())

    fun resolveTiming(dt: Rational, quantize: Boolean): List<Timing.Ticks> =
        ops.mapIndexedNotNull { i, o -> o.duration?.let { Timing.resolve(it, dt, quantize, i) } }

    /** OpenQASM 3 text. Without [dt] a delay that has no exact decimal is refused, never rounded. */
    fun toQasm3(dt: Rational? = null, quantize: Boolean = false): String {
        val ticks = if (dt == null) emptyMap() else resolveTiming(dt, quantize).associate { it.opIndex to it.ticks }
        val out = StringBuilder("OPENQASM 3.0;\ninclude \"stdgates.inc\";\nqubit[$numQubits] q;\nbit[$numCbits] c;\n")
        ops.forEachIndexed { i, o ->
            val qs = o.qubits.joinToString(", ") { "q[$it]" }
            out.append(when (o.name) {
                "delay" -> "delay[${ticks[i]?.let { "${it}dt" } ?: Timing.qasmNanoseconds(o.duration!!)}] $qs;"
                "measure" -> "c[${o.cbit}] = measure $qs;"
                else -> if (o.param != null) "${o.name}(${FloatText.repr(o.param)}) $qs;" else "${o.name} $qs;"
            }).append('\n')
        }
        return out.toString()
    }

    companion object {
        val ONE_QUBIT = setOf("h", "x", "y", "z", "s", "t", "sx", "rx", "ry", "rz")
        val TWO_QUBIT = setOf("cx", "cz", "swap", "rzz")
        val ROTATIONS = setOf("rx", "ry", "rz", "rzz")
        /** Ops with no action in an ideal run. */
        val IDLE = setOf("delay", "barrier")
    }
}
