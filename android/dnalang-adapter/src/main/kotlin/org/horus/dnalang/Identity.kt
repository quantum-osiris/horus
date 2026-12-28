// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

/**
 * Logical circuit id (LCID), the physical compilation id (PCID) of a simulator run, and the decoupling
 * parity check. Ported from dnalang-core `dnalang/lcid.py`; docs/SYS-021-LCID-PCID.md there is normative.
 */
object Identity {
    const val LCID_SCHEMA = "osiris.dnalang.lcid.v1"
    const val PCID_SCHEMA = "osiris.dnalang.pcid.v1"

    /** What the logical circuit is: source text, names, metadata and comments do not enter it. */
    fun projection(org: Organism): Map<String, Any?> {
        val d = Sema.check(org)
        if (!d.ok) throw SemaError(d.errors.joinToString("; "))
        val genes = org.genes.associateBy { it.name }
        val ops = mutableListOf<Map<String, Any?>>()
        var cbit = 0
        for (inst in org.genome) {
            val g = genes.getValue(inst.gene)
            val env = g.params.zip(inst.args).associate { (p, a) -> p.name to Sema.eval(a, emptyMap()) }
            val port = g.ports.zip(inst.qubits).toMap()
            fun wires(names: List<String>) = names.map(port::getValue)
            for (s in g.body) ops += when (s) {
                is Stmt.Gate -> mapOf("kind" to "gate", "name" to s.op, "qubits" to wires(s.qubits), "params" to s.args.map {
                    val v = Sema.eval(it, env).value
                    FloatText.hex(if (v == 0.0) 0.0 else v)
                })
                is Stmt.Wait -> {
                    val v = Sema.eval(s.duration, env)
                    mapOf("kind" to "wait", "duration_s" to Timing.canonical(v.exact ?: Rational.ofShortest(v.value)), "qubits" to wires(s.qubits))
                }
                is Stmt.Echo -> mapOf("kind" to "echo", "axis" to s.pauli.toString(), "qubits" to wires(s.qubits))
                is Stmt.Measure -> mapOf("kind" to "measure", "cbit" to cbit++, "qubits" to wires(listOf(s.qubit)))
                is Stmt.Barrier -> mapOf("kind" to "barrier", "qubits" to wires(s.qubits))
            }
        }
        if (ops.all { it["kind"] == "barrier" }) throw SemaError("${org.pos}: the genome has no executable circuit operations")
        return mapOf("n_cbits" to cbit, "n_qubits" to 1 + org.genome.maxOf { it.qubits.max() }, "ops" to ops, "schema" to LCID_SCHEMA)
    }

    fun lcid(org: Organism): String = Json.digest(projection(org))

    /** One qubit's echo pulses: an even count is not enough, their product must also be the identity. */
    data class Echo(val qubit: Int, val axes: String, val product: Char, val interleavedGates: Int) {
        val ok: Boolean get() = axes.length % 2 == 0 && product == 'I'
    }

    fun echoes(projection: Map<String, Any?>): List<Echo> {
        val axes = sortedMapOf<Int, StringBuilder>()
        val span = hashMapOf<Int, IntArray>()
        val gates = hashMapOf<Int, MutableList<Int>>()
        (projection["ops"] as List<*>).forEachIndexed { i, any ->
            val op = any as Map<*, *>
            for (q in (op["qubits"] as List<*>).map { it as Int }) when (op["kind"]) {
                "echo" -> {
                    axes.getOrPut(q) { StringBuilder() }.append(op["axis"])
                    span.getOrPut(q) { intArrayOf(i, i) }[1] = i
                }
                "gate" -> gates.getOrPut(q) { mutableListOf() }.add(i)
            }
        }
        return axes.map { (q, a) ->
            // The product of X^x and Y^y up to phase depends only on both parities.
            val x = a.count { it == 'X' } % 2
            val y = a.count { it == 'Y' } % 2
            val (first, last) = span.getValue(q)
            Echo(q, a.toString(), "IXYZ"[if (x == 1 && y == 1) 3 else x + 2 * y], gates[q].orEmpty().count { it in (first + 1) until last })
        }
    }

    /**
     * PCID manifest of a compilation for a local simulator, with the identity layout. Hardware targets
     * need a calibration snapshot and a placement decision, which stay in dnalang-core on the PC.
     */
    fun simulatorManifest(
        org: Organism, circuit: Circuit, qasm: String, backend: String,
        dt: Rational? = null, quantize: Boolean = false,
        compiler: String = DnaLang.NAME, compilerVersion: String = DnaLang.VERSION,
    ): Map<String, Any?> = mapOf(
        "backend" to mapOf("capability_sha256" to null, "name" to backend, "native_gates" to null),
        "calibration" to null,
        "compiler" to mapOf("name" to compiler, "passes" to listOf("lower", "gene_barriers"), "version" to compilerVersion),
        "artifacts" to mapOf(
            "circuit_ir_sha256" to circuit.sha256(), "qasm3_sha256" to sha256Hex(qasm), "submission_payload_sha256" to null,
        ),
        "lcid" to lcid(org),
        "lcid_schema" to LCID_SCHEMA,
        "layout" to (0 until circuit.numQubits).toList(),
        "measure_map" to circuit.ops.filter { it.name == "measure" }.map { listOf(it.qubits[0], it.cbit) },
        "provenance_tier" to "SIMULATED",
        "schema" to PCID_SCHEMA,
        "timing" to mapOf(
            "dt_s" to dt?.let(Timing::canonical),
            "policy" to if (quantize) "quantize" else "exact",
            "quantized_delays" to if (dt == null) emptyList<Any>() else circuit.resolveTiming(dt, quantize).map {
                mapOf("adjustment_s" to Timing.canonical(it.adjustment), "op_index" to it.opIndex,
                    "requested_s" to Timing.canonical(it.requested), "ticks" to it.ticks.toLong())
            },
        ),
    )
}
