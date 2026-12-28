// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

/** The on-device dna::}{::lang compiler: source to checked organism to circuit to OpenQASM 3. */
object DnaLang {
    const val NAME = "horus-dnalang-kotlin"
    const val VERSION = "1"
    /** The Python compiler this is a port of. The conformance tests compare against its output at this commit. */
    const val PORTED_FROM = "dnalang-core 65a5e5a007220a8487790ec35a6f55fa21a47919"

    const val MAX_SOURCE = 1_000_000
    const val MAX_OPS = 200_000

    fun parse(source: String): Organism {
        if (source.length > MAX_SOURCE) throw ParseError("1:1: source is longer than $MAX_SOURCE characters")
        return Parser.parse(source)
    }

    /** Lower a checked organism. Throws [SemaError] when it has errors. */
    fun lower(org: Organism, geneBarriers: Boolean = true): Circuit {
        val d = Sema.check(org)
        if (!d.ok) throw SemaError(d.errors.joinToString("; "))
        if (org.genome.isEmpty()) throw SemaError("${org.pos}: organism '${org.name}' has no circuit genes to compile")
        val genes = org.genes.associateBy { it.name }
        val ops = ArrayList<Op>()
        var cbit = 0
        for (inst in org.genome) {
            val g = genes.getValue(inst.gene)
            val env = g.params.zip(inst.args).associate { (p, a) -> p.name to Sema.eval(a, emptyMap()) }
            val port = g.ports.zip(inst.qubits).toMap()
            for (s in g.body) when (s) {
                is Stmt.Gate -> ops += Op(s.op, s.qubits.map(port::getValue), s.args.firstOrNull()?.let {
                    val v = Sema.eval(it, env).value
                    if (!v.isFinite()) throw SemaError("${it.pos}: gate '${s.op}' parameter is non-finite (instantiated at ${inst.pos})")
                    v
                })
                is Stmt.Wait -> {
                    val v = Sema.eval(s.duration, env)
                    val exact = v.exact ?: Rational.ofShortest(v.value)
                    for (q in s.qubits) ops += Op("delay", listOf(port.getValue(q)), duration = exact)
                }
                is Stmt.Echo -> for (q in s.qubits) ops += Op(s.pauli.lowercase(), listOf(port.getValue(q)))
                is Stmt.Measure -> ops += Op("measure", listOf(port.getValue(s.qubit)), cbit = cbit++)
                is Stmt.Barrier -> ops += Op("barrier", s.qubits.map(port::getValue))
            }
            if (geneBarriers) ops += Op("barrier", inst.qubits)
            if (ops.size > MAX_OPS) throw SemaError("${inst.pos}: the circuit has more than $MAX_OPS operations")
        }
        return Circuit(1 + org.genome.maxOf { it.qubits.max() }, cbit, ops, org.name)
    }
}
