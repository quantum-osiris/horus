// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

import kotlin.math.PI
import kotlin.math.sqrt

/** A value with its physical dimension; [exact] is kept wherever the arithmetic stays rational. */
data class Typed(val value: Double, val exact: Rational?, val dim: Dim) {
    val isNegative: Boolean get() = (exact != null && exact.signum() < 0) || value < 0

    companion object {
        fun scalar(v: Double, exact: Rational? = null): Typed {
            val e = exact ?: if (v == 0.0) Rational.ZERO else null
            return Typed(v, e, if (e != null && e.isZero) Dim.ZERO else Dim.SCALAR)
        }
        fun duration(exact: Rational) = Typed(exact.toDouble(), exact, Dim.DURATION)
    }
}

data class Diagnostics(val errors: List<String>, val warnings: List<String>) {
    val ok: Boolean get() = errors.isEmpty()
}

/** Semantic checks and constant folding. Ported from dnalang-core `dnalang/sema.py`, message for message. */
object Sema {
    /** Gate to (parameters, qubits). */
    val ARITY = mapOf(
        "h" to (0 to 1), "x" to (0 to 1), "y" to (0 to 1), "z" to (0 to 1), "s" to (0 to 1), "t" to (0 to 1),
        "sx" to (0 to 1), "rx" to (1 to 1), "ry" to (1 to 1), "rz" to (1 to 1),
        "cx" to (0 to 2), "cz" to (0 to 2), "swap" to (0 to 2),
    )
    private val FUNCTIONS = mapOf("pi" to 0, "phi" to 0, "sqrt" to 1)

    fun eval(e: Expr, env: Map<String, Typed>): Typed = when (e) {
        is Expr.Const -> Typed(e.value, e.exact, if (e.dim == Dim.SCALAR && e.exact.isZero) Dim.ZERO else e.dim)
        is Expr.ParamRef -> env[e.name] ?: throw SemaError("${e.pos}: unknown parameter '${e.name}'")
        is Expr.Call -> call(e, env)
        is Expr.BinOp -> {
            val a = eval(e.left, env)
            val b = eval(e.right, env)
            when (e.op) {
                '+', '-' -> addition(e, a, b)
                '*' -> {
                    if (a.dim == Dim.DURATION && b.dim == Dim.DURATION) {
                        throw SemaError("${e.pos}: dimension error: cannot multiply two durations")
                    }
                    val dim = when {
                        a.dim == Dim.DURATION || b.dim == Dim.DURATION -> Dim.DURATION
                        a.dim == Dim.ZERO || b.dim == Dim.ZERO -> Dim.ZERO
                        else -> Dim.SCALAR
                    }
                    product(a.value * b.value, dim, if (a.exact != null && b.exact != null) a.exact * b.exact else null)
                }
                else -> {
                    if ((b.exact != null && b.exact.isZero) || b.value == 0.0) throw SemaError("${e.pos}: division by zero")
                    val dim = when {
                        b.dim == Dim.DURATION -> {
                            if (a.dim == Dim.SCALAR) throw SemaError("${e.pos}: dimension error: cannot divide scalar by duration")
                            Dim.SCALAR
                        }
                        else -> a.dim
                    }
                    product(a.value / b.value, dim, if (a.exact != null && b.exact != null) a.exact / b.exact else null)
                }
            }
        }
    }

    private fun addition(e: Expr.BinOp, a: Typed, b: Typed): Typed {
        val dim = when {
            a.dim == Dim.ZERO -> b.dim
            b.dim == Dim.ZERO || a.dim == b.dim -> a.dim
            else -> throw SemaError("${e.pos}: dimension mismatch in '${e.op}': cannot combine ${a.dim.text} and ${b.dim.text}")
        }
        val value = if (e.op == '+') a.value + b.value else a.value - b.value
        val exact = if (a.exact != null && b.exact != null) {
            if (e.op == '+') a.exact + b.exact else a.exact - b.exact
        } else null
        return Typed(if (dim == Dim.DURATION && exact != null) exact.toDouble() else value, exact, dim)
    }

    private fun product(value: Double, dim: Dim, exact: Rational?): Typed = when {
        exact != null -> Typed(if (dim == Dim.DURATION) exact.toDouble() else value, exact, dim)
        dim == Dim.DURATION && value.isFinite() -> Typed(value, Rational.ofShortest(value), dim)
        else -> Typed(value, null, dim)
    }

    private fun call(e: Expr.Call, env: Map<String, Typed>): Typed {
        val arity = FUNCTIONS[e.name] ?: throw SemaError("${e.pos}: unknown function '${e.name}'")
        val args = e.args.map { eval(it, env) }
        if (args.any { it.dim == Dim.DURATION }) {
            throw SemaError("${e.pos}: function '${e.name}' requires dimensionless argument, got duration")
        }
        if (args.size != arity) {
            throw SemaError("${e.pos}: wrong argument count for '${e.name}': takes $arity, got ${args.size}")
        }
        return Typed.scalar(when (e.name) {
            "pi" -> PI
            "phi" -> (1 + sqrt(5.0)) / 2
            else -> {
                if (args[0].value < 0) throw SemaError("${e.pos}: domain error in 'sqrt': the argument is negative")
                sqrt(args[0].value)
            }
        })
    }

    fun check(org: Organism): Diagnostics {
        val errors = mutableListOf<String>()
        val warnings = org.parseWarnings.toMutableList()
        KvGenes.check(org, errors, warnings)
        if (org.genes.isEmpty() && org.genome.isEmpty()) return Diagnostics(errors, warnings)

        val genes = hashMapOf<String, Gene>()
        for (g in org.genes) {
            if (g.name in genes) errors += "${g.pos}: duplicate gene '${g.name}'"
            genes[g.name] = g
            checkGene(g, errors, warnings)
        }
        for (inst in org.genome) {
            val g = genes[inst.gene]
            if (g == null) errors += "${inst.pos}: unknown gene '${inst.gene}'" else checkInstance(inst, g, errors)
        }
        if (org.genome.isEmpty()) errors += "${org.pos}: genome is empty"
        return Diagnostics(errors, warnings)
    }

    private fun checkGene(g: Gene, errors: MutableList<String>, warnings: MutableList<String>) {
        val ports = g.ports.toSet()
        if (ports.size != g.ports.size) errors += "${g.pos}: gene '${g.name}' declares a port twice"
        if (g.params.distinctBy { it.name }.size != g.params.size) {
            errors += "${g.pos}: gene '${g.name}' declares a parameter twice"
        }
        // Placeholder values that carry the declared dimensions, so expressions can be checked before binding.
        val env = g.params.associate {
            it.name to if (it.type == "duration") Typed.duration(Rational.of(1, 1_000_000)) else Typed(1.0, Rational.ONE, Dim.SCALAR)
        }
        val echoes = mapOf('X' to hashMapOf<String, Int>(), 'Y' to hashMapOf())
        val destinations = hashSetOf<String>()

        fun noDuplicates(s: Stmt, qubits: List<String>, what: String) {
            if (qubits.toSet().size != qubits.size) errors += "${s.pos}: $what acts on duplicate qubit ports"
        }

        for (s in g.body) {
            val used = when (s) {
                is Stmt.Gate -> s.qubits
                is Stmt.Wait -> s.qubits
                is Stmt.Echo -> s.qubits
                is Stmt.Barrier -> s.qubits
                is Stmt.Measure -> listOf(s.qubit)
            }
            for (q in used) if (q !in ports) errors += "${s.pos}: port '$q' not declared in gene '${g.name}'"
            when (s) {
                is Stmt.Gate -> {
                    val (np, nq) = ARITY.getValue(s.op)
                    if (s.args.size != np) errors += "${s.pos}: ${s.op} takes $np parameter(s), got ${s.args.size}"
                    if (s.qubits.size != nq) errors += "${s.pos}: ${s.op} acts on $nq qubit(s), got ${s.qubits.size}"
                    if (nq >= 2 && s.qubits.toSet().size != s.qubits.size) errors += "${s.pos}: ${s.op} needs $nq distinct qubits"
                    for (a in s.args) attempt(errors) {
                        val v = eval(a, env)
                        if (v.dim == Dim.DURATION) errors += "${a.pos}: gate '${s.op}' expects angle parameter, got duration"
                        else if (!v.value.isFinite()) errors += "${a.pos}: gate '${s.op}' parameter is non-finite"
                    }
                }
                is Stmt.Wait -> {
                    noDuplicates(s, s.qubits, "wait")
                    attempt(errors) {
                        val v = eval(s.duration, env)
                        if (v.dim == Dim.SCALAR) {
                            errors += "${s.duration.pos}: wait requires a duration expression (ns/us/ms/s), got scalar"
                        } else if (v.isNegative && !s.duration.usesParameter()) {
                            errors += "${s.pos}: wait duration must be non-negative (got ${FloatText.repr(v.value)} s)"
                        }
                    }
                }
                is Stmt.Echo -> {
                    noDuplicates(s, s.qubits, "echo")
                    for (q in s.qubits) if (q in ports) echoes.getValue(s.pauli).merge(q, 1, Int::plus)
                }
                is Stmt.Barrier -> noDuplicates(s, s.qubits, "barrier")
                is Stmt.Measure -> when {
                    !Lexer.isIdentifier(s.cbit) -> errors += "${s.pos}: invalid measurement destination '${s.cbit}'"
                    s.cbit in ports -> errors += "${s.pos}: measurement destination '${s.cbit}' collides with declared qubit port"
                    !destinations.add(s.cbit) ->
                        errors += "${s.pos}: duplicate measurement destination '${s.cbit}' in gene '${g.name}'"
                }
            }
        }
        for (p in g.ports) {
            val x = echoes.getValue('X')[p] ?: 0
            val y = echoes.getValue('Y')[p] ?: 0
            if (x % 2 != 0 || y % 2 != 0) {
                warnings += "${g.pos}: dd-parity: gene '${g.name}' port '$p' has $x X and $y Y echoes; " +
                    "net action is a Pauli, not identity"
            }
        }
    }

    private fun checkInstance(inst: GeneInstance, g: Gene, errors: MutableList<String>) {
        if (inst.args.size != g.params.size) {
            errors += "${inst.pos}: gene '${g.name}' takes ${g.params.size} arg(s), got ${inst.args.size}"
        }
        if (inst.qubits.size != g.ports.size) {
            errors += "${inst.pos}: gene '${g.name}' has ${g.ports.size} port(s), got ${inst.qubits.size} qubits"
        }
        if (inst.qubits.toSet().size != inst.qubits.size) errors += "${inst.pos}: instance binds the same qubit to two ports"
        for (q in inst.qubits) if (q < 0) errors += "${inst.pos}: negative qubit index $q"

        val env = hashMapOf<String, Typed>()
        for ((p, a) in g.params.zip(inst.args)) attempt(errors) {
            val v = eval(a, emptyMap())
            when (p.type) {
                "duration" ->
                    if (v.dim == Dim.SCALAR) errors += "${a.pos}: parameter '${p.name}' requires a duration unit (ns/us/ms/s), got scalar"
                    else if (v.isNegative) errors += "${a.pos}: duration '${p.name}' must be non-negative"
                    else if (!v.value.isFinite()) errors += "${a.pos}: duration '${p.name}' is non-finite"
                    else env[p.name] = Typed.duration(v.exact ?: Rational.ofShortest(v.value))
                "int" ->
                    if (v.dim == Dim.DURATION) errors += "${a.pos}: parameter '${p.name}' must be an integer, got duration"
                    else if (!v.value.isFinite() || v.value != Math.rint(v.value)) {
                        errors += "${a.pos}: parameter '${p.name}' must be an integer"
                    } else env[p.name] = Typed.scalar(v.value, Rational.of(java.math.BigDecimal(v.value)))
                else ->
                    if (v.dim == Dim.DURATION) errors += "${a.pos}: parameter '${p.name}' expects an angle, got duration"
                    else if (!v.value.isFinite()) errors += "${a.pos}: parameter '${p.name}' is non-finite"
                    else env[p.name] = v
            }
        }
        // Catches wait(T - 20us) instantiated with T = 10us, and angles that only overflow once bound.
        if (env.size != g.params.size) return
        for (s in g.body) if (s is Stmt.Wait) attempt(errors) {
            val v = eval(s.duration, env)
            if (!v.value.isFinite() && v.dim != Dim.SCALAR) errors += "${s.pos}: wait duration is non-finite (instantiated at ${inst.pos})"
            else if (v.isNegative) {
                errors += "${s.pos}: wait duration must be non-negative (instantiated at ${inst.pos} to ${FloatText.repr(v.value)} s)"
            }
        }
    }

    private inline fun attempt(errors: MutableList<String>, block: () -> Unit) {
        try { block() } catch (e: SemaError) { errors += e.message!! }
    }
}
