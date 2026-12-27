// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

/**
 * Strict reader for the flat OpenQASM 3 that dnalang emits (dnalang-core docs/QASM3_SUPPORTED_SUBSET.md).
 * Anything else is an error with its line number. Nothing is skipped or guessed.
 */
object Qasm3 {
    private val QREG = Regex("""qubit\[([1-9][0-9]*)] q;""")
    private val CREG = Regex("""bit\[([0-9]+)] c;""")
    private val MEASURE = Regex("""c\[([0-9]+)] = measure q\[([0-9]+)];""")
    private val DELAY = Regex("""delay\[([0-9]+(?:\.[0-9]+)?(?:ns|us|ms|s))] q\[([0-9]+)];""")
    private val GATE = Regex("""([a-z]+)(?:\((-?[0-9]+(?:\.[0-9]+)?(?:e[+-]?[0-9]+)?)\))? (q\[[0-9]+](?:, q\[[0-9]+])*);""")
    private val WIRE = Regex("""q\[([0-9]+)]""")

    fun read(text: String, name: String = "circuit"): Circuit {
        val lines = text.lines().mapIndexed { i, l -> i + 1 to l.trim() }.filter { it.second.isNotEmpty() }
        fun fail(line: Int, why: String): Nothing = throw ParseError("$line:1: $why")
        fun header(i: Int): Pair<Int, String> = lines.getOrNull(i) ?: fail(1, "missing flat OpenQASM header")
        if (header(0).second != "OPENQASM 3.0;") fail(header(0).first, "expected 'OPENQASM 3.0;'")
        if (header(1).second != "include \"stdgates.inc\";") fail(header(1).first, "expected 'include \"stdgates.inc\";'")
        val n = QREG.matchEntire(header(2).second)?.groupValues?.get(1)?.toIntOrNull() ?: fail(header(2).first, "expected 'qubit[n] q;'")
        val m = CREG.matchEntire(header(3).second)?.groupValues?.get(1)?.toIntOrNull() ?: fail(header(3).first, "expected 'bit[m] c;'")
        val seen = hashSetOf<Int>()
        val ops = lines.drop(4).map { (line, s) ->
            fun index(t: String) = t.toIntOrNull() ?: fail(line, "index $t is too large")
            val op = MEASURE.matchEntire(s)?.let {
                val c = index(it.groupValues[1])
                if (!seen.add(c)) fail(line, "classical bit $c is written twice")
                Op("measure", listOf(index(it.groupValues[2])), cbit = c)
            } ?: DELAY.matchEntire(s)?.let {
                Op("delay", listOf(index(it.groupValues[2])), duration = Timing.parseNumber(it.groupValues[1]).first)
            } ?: GATE.matchEntire(s)?.let {
                val wires = WIRE.findAll(it.groupValues[3]).map { w -> index(w.groupValues[1]) }.toList()
                Op(it.groupValues[1], wires, it.groupValues[2].ifEmpty { null }?.toDouble())
            } ?: fail(line, "not in the supported OpenQASM 3 subset: ${s.take(80)}")
            try { Circuit(n, m, listOf(op)) } catch (e: IrError) { fail(line, e.message!!.substringAfter(") ").let { "${op.name} $it" }) }
            op
        }
        return Circuit(n, m, ops, name)
    }

    /** What [text] says differently from [circuit]; empty when it is an exact rendering (angles compared bit for bit). */
    fun differences(text: String, circuit: Circuit): List<String> {
        val back = try { read(text) } catch (e: DnaError) { return listOf(e.message!!) }
        val out = mutableListOf<String>()
        if (back.numQubits != circuit.numQubits || back.numCbits != circuit.numCbits) out += "register sizes differ"
        if (back.ops.size != circuit.ops.size) out += "${back.ops.size} operations, expected ${circuit.ops.size}"
        // Double.equals compares bits, so -0.0 differs from 0.0 here.
        back.ops.zip(circuit.ops).forEachIndexed { i, (a, b) -> if (a != b) out += "operation $i differs: $a, expected $b" }
        return out
    }
}
