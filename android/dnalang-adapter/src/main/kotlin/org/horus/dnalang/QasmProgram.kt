// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

import kotlin.math.PI

/**
 * OpenQASM as people write it: several statements on a line, angles such as `-pi/4`, `sdg`, `ccx`, `reset`, and gates
 * that depend on measured bits. One quantum and one classical register. A statement that is not understood is an error
 * with its line number; nothing is skipped.
 */
class QasmProgram private constructor(val numQubits: Int, val numCbits: Int, val ops: List<Step>) {
    /** [condition] lists (classical bit, required value); all must hold. */
    data class Step(
        val name: String, val qubits: List<Int>, val angle: Double? = null, val cbit: Int? = null,
        val condition: List<Pair<Int, Int>> = emptyList(), val line: Int = 0,
    )

    /** Why this cannot be a flat circuit (the kind dna::}{::lang compiles to), or null when it can. */
    fun notFlat(): String? {
        val seen = hashSetOf<Int>()
        for (o in ops) {
            if (o.condition.isNotEmpty()) return "line ${o.line} depends on a measured bit"
            if (o.name == "reset" || o.name == "ccx") return "line ${o.line} uses ${o.name}"
            if (o.cbit != null && !seen.add(o.cbit)) return "line ${o.line} measures into c[${o.cbit}] a second time"
        }
        return null
    }

    /** The same circuit in the flat gate set, with what had to be rewritten. */
    fun toCircuit(name: String = "circuit"): Pair<Circuit, List<String>> {
        notFlat()?.let { throw IrError(it) }
        val notes = linkedSetOf<String>()
        val flat = ops.map { o ->
            val turn = when (o.name) { "sdg" -> -PI / 2; "tdg" -> -PI / 4; else -> null }
            if (turn == null) Op(o.name, o.qubits, o.angle, cbit = o.cbit)
            else {
                notes += "${o.name} is run as rz(${if (o.name == "sdg") "-pi/2" else "-pi/4"}), which is the same gate up to a global phase"
                Op("rz", o.qubits, turn)
            }
        }
        return Circuit(numQubits, numCbits, flat, name) to notes.toList()
    }

    companion object {
        private const val MAX_QUBITS = 4096
        private val DECLARE = Regex("""(qubit|bit)\[([0-9]{1,9})]\s*([A-Za-z_]\w*)|(qreg|creg)\s+([A-Za-z_]\w*)\s*\[([0-9]{1,9})]""")
        private val IF = Regex("""if\s*\(([^()]*)\)\s*(.*)""")
        private val TEST = Regex("""([A-Za-z_]\w*)\[([0-9]{1,9})]\s*==\s*([01]|true|false)""")
        private val ASSIGN = Regex("""([A-Za-z_]\w*(?:\[[0-9]{1,9}])?)\s*=\s*measure\s+([A-Za-z_]\w*(?:\[[0-9]{1,9}])?)""")
        private val ARROW = Regex("""measure\s+([A-Za-z_]\w*(?:\[[0-9]{1,9}])?)\s*->\s*([A-Za-z_]\w*(?:\[[0-9]{1,9}])?)""")
        private val DELAY = Regex("""delay\s*\[([^\[\]]*)]\s*(.*)""")
        private val GATE = Regex("""([A-Za-z_]\w*)\s*(?:\((.*)\))?\s*([^()]*)""")
        private val WIRE = Regex("""([A-Za-z_]\w*)(?:\[([0-9]{1,9})])?""")
        private val VERSION = Regex("""OPENQASM\s+[23](\.[0-9]+)?""")
        private val INCLUDE = Regex("""include\s+"(stdgates|qelib1)\.inc"""")
        private val GATES = (Circuit.ONE_QUBIT + setOf("sdg", "tdg")).associateWith { 1 } +
            Circuit.TWO_QUBIT.associateWith { 2 } + mapOf("ccx" to 3, "cnot" to 2, "toffoli" to 3)

        fun read(text: String): QasmProgram {
            var qreg: Pair<String, Int>? = null
            var creg: Pair<String, Int>? = null
            val ops = mutableListOf<Step>()
            for ((line, raw) in statements(text)) {
                fun fail(why: String): Nothing = throw ParseError("$line:1: $why")
                var s = raw
                if (VERSION.matches(s) || INCLUDE.matches(s)) continue
                val declared = DECLARE.matchEntire(s)
                if (declared != null) {
                    val quantum = declared.groupValues[1] == "qubit" || declared.groupValues[4] == "qreg"
                    val name = declared.groupValues[3].ifEmpty { declared.groupValues[5] }
                    val size = declared.groupValues[2].ifEmpty { declared.groupValues[6] }.toInt()
                    if (size !in 1..MAX_QUBITS) fail("a register needs 1 to $MAX_QUBITS entries")
                    if ((if (quantum) qreg else creg) != null) fail("only one ${if (quantum) "qubit" else "bit"} register is supported")
                    if (name == qreg?.first || name == creg?.first) fail("the name '$name' is used twice")
                    if (quantum) qreg = name to size else creg = name to size
                    continue
                }
                /** `r[3]` is one entry; a bare `r` is the whole register. */
                fun entries(token: String, quantum: Boolean): List<Int> {
                    val (name, size) = (if (quantum) qreg else creg) ?: fail("no ${if (quantum) "qubit" else "bit"} register has been declared")
                    val m = WIRE.matchEntire(token.trim()) ?: fail("cannot read '${token.trim().take(40)}'")
                    if (m.groupValues[1] != name) fail("unknown register '${m.groupValues[1]}'")
                    if (m.groupValues[2].isEmpty()) return (0 until size).toList()
                    val i = m.groupValues[2].toInt()
                    if (i >= size) fail("$name[$i] is outside $name[$size]")
                    return listOf(i)
                }
                var condition = emptyList<Pair<Int, Int>>()
                if (s == "if" || s.startsWith("if ") || s.startsWith("if(")) {
                    val m = IF.matchEntire(s) ?: fail("cannot read this condition")
                    condition = m.groupValues[1].split("&&").map { part ->
                        val t = TEST.matchEntire(part.trim()) ?: fail("a condition must be tests such as c[0] == 1 joined by &&")
                        entries("${t.groupValues[1]}[${t.groupValues[2]}]", false).single() to (if (t.groupValues[3] in listOf("1", "true")) 1 else 0)
                    }
                    s = m.groupValues[2].trim()
                }
                fun add(name: String, qubits: List<Int>, angle: Double? = null, cbit: Int? = null) { ops += Step(name, qubits, angle, cbit, condition, line) }

                val measure = ASSIGN.matchEntire(s)?.let { it.groupValues[2] to it.groupValues[1] } ?: ARROW.matchEntire(s)?.let { it.groupValues[1] to it.groupValues[2] }
                if (measure != null) {
                    val from = entries(measure.first, true)
                    val to = entries(measure.second, false)
                    if (from.size != to.size) fail("measuring ${from.size} qubits into ${to.size} bits")
                    from.zip(to).forEach { (q, c) -> add("measure", listOf(q), cbit = c) }
                    continue
                }
                DELAY.matchEntire(s)?.let { m ->
                    fail("delays are supported only in the flat form that DNA-Lang emits (delay[100ns] q[0];), not in '${m.value.take(60)}' together with other forms")
                }
                val m = GATE.matchEntire(s) ?: fail("not supported: ${s.take(80)}")
                val name = when (val g = m.groupValues[1]) { "cnot", "CX" -> "cx"; "toffoli" -> "ccx"; else -> g }
                val args = m.groupValues[3].split(",").map { entries(it, true) }
                val angle = m.groups[2]?.value?.let { try { angle(it) } catch (e: IllegalArgumentException) { fail(e.message!!) } }
                if (name == "barrier") {
                    if (angle != null) fail("barrier takes no angle")
                    add("barrier", args.flatten().distinct())
                    continue
                }
                val width = if (name == "reset") 1 else GATES[name] ?: fail("'${m.groupValues[1]}' is not supported")
                if ((angle != null) != (name in Circuit.ROTATIONS)) fail(if (angle == null) "$name needs an angle" else "$name takes no angle")
                if (args.size != width) fail("$name needs $width qubit${if (width == 1) "" else "s"}, got ${args.size}")
                // A bare register applies a one-qubit gate to every qubit in it.
                if (width == 1) { args.single().forEach { add(name, listOf(it), angle) }; continue }
                if (args.any { it.size != 1 }) fail("$name needs single qubits such as q[0]")
                val qs = args.map { it.single() }
                if (qs.toSet().size != qs.size) fail("$name uses the same qubit twice")
                add(name, qs, angle)
            }
            val n = qreg?.second ?: throw ParseError("1:1: no qubit register has been declared")
            if (ops.size > DnaLang.MAX_OPS) throw ParseError("1:1: more than ${DnaLang.MAX_OPS} operations")
            return QasmProgram(n, creg?.second ?: 0, ops)
        }

        /** Statements with the line they start on. A braced block may hold one statement, so a condition never leaks. */
        private fun statements(text: String): List<Pair<Int, String>> {
            if (text.length > DnaLang.MAX_SOURCE) throw ParseError("1:1: source is longer than ${DnaLang.MAX_SOURCE} characters")
            val out = mutableListOf<Pair<Int, String>>()
            val now = StringBuilder()
            var start = 1
            var open = false
            var closing = false
            text.lines().forEachIndexed { i, full ->
                val line = i + 1
                if ("/*" in full) throw ParseError("$line:${full.indexOf("/*") + 1}: block comments are not supported")
                for (c in full.substringBefore("//") + " ") {
                    if (now.isBlank() && !c.isWhitespace()) start = line
                    when (c) {
                        '{' -> {
                            if (open || !now.trim().startsWith("if")) throw ParseError("$line:1: only 'if (...) { one statement; }' may use braces")
                            open = true; now.append(' ')
                        }
                        '}' -> {
                            if (!closing || now.isNotBlank()) throw ParseError("$line:1: an 'if' block must hold exactly one statement")
                            open = false; closing = false
                        }
                        ';' -> {
                            if (closing) throw ParseError("$line:1: an 'if' block must hold exactly one statement")
                            if (now.isNotBlank()) out += start to now.trim().toString().replace(Regex("""\s+"""), " ")
                            now.clear()
                            closing = open
                        }
                        else -> now.append(c)
                    }
                }
            }
            if (now.isNotBlank() || open) throw ParseError("$start:1: missing ';' or '}' after '${now.trim().take(40)}'")
            return out
        }

        /** Numbers, `pi`, + - * / and parentheses. Anything else throws. */
        fun angle(text: String): Double {
            val s = text.replace("π", "pi").filterNot { it.isWhitespace() }
            var i = 0
            var depth = 0
            fun fail(): Nothing = throw IllegalArgumentException("cannot read the angle '${text.trim().take(40)}'")
            fun sum(): Double {
                fun atom(): Double {
                    if (++depth > 100) fail()
                    val v = when {
                        i >= s.length -> fail()
                        s[i] == '-' -> { i++; -atom() }
                        s[i] == '+' -> { i++; atom() }
                        s[i] == '(' -> { i++; val v = sum(); if (i >= s.length || s[i] != ')') fail(); i++; v }
                        s.startsWith("pi", i) -> { i += 2; PI }
                        else -> {
                            val m = NUMBER.matchAt(s, i) ?: fail()
                            i = m.range.last + 1
                            m.value.toDouble()
                        }
                    }
                    depth--
                    return v
                }
                fun product(): Double {
                    var v = atom()
                    while (i < s.length && (s[i] == '*' || s[i] == '/')) v = if (s[i++] == '*') v * atom() else v / atom()
                    return v
                }
                var v = product()
                while (i < s.length && (s[i] == '+' || s[i] == '-')) v = if (s[i++] == '+') v + product() else v - product()
                return v
            }
            val v = sum()
            if (i != s.length || !v.isFinite()) fail()
            return v
        }
        private val NUMBER = Regex("""([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?""")
    }
}
