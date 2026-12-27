// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

/**
 * A second, independent reading of the expression rules: it types expressions by the named rules of
 * dnalang-core docs/TYPING.md without evaluating them. Ported from `dnalang/typecheck.py`.
 */
object TypeCheck {
    enum class Type(val text: String) { SCALAR("Scalar"), DURATION("Duration"), ZERO("Zero") }

    data class Issue(val rule: String, val pos: Pos, val message: String) {
        override fun toString() = "$pos: $rule: $message"
    }

    private class Violation(val issue: Issue) : Exception()

    private val FUNCTIONS = mapOf("pi" to 0, "phi" to 0, "sqrt" to 1)
    private fun declared(type: String) = if (type == "duration") Type.DURATION else Type.SCALAR

    fun render(e: Expr): String = when (e) {
        is Expr.Const -> if (e.dim == Dim.DURATION) "${e.exact} s" else e.exact.toString()
        is Expr.ParamRef -> e.name
        is Expr.BinOp -> "(${render(e.left)} ${e.op} ${render(e.right)})"
        is Expr.Call -> e.args.joinToString(", ", "${e.name}(", ")") { render(it) }
    }

    private fun fail(rule: String, pos: Pos, message: String): Nothing = throw Violation(Issue(rule, pos, message))

    private fun typeOf(e: Expr, env: Map<String, Type>): Type = when (e) {
        is Expr.Const -> if (e.dim == Dim.DURATION) Type.DURATION else if (e.exact.isZero) Type.ZERO else Type.SCALAR
        is Expr.ParamRef -> env[e.name] ?: fail("T-PARAM", e.pos, "unknown parameter '${e.name}'")
        is Expr.Call -> {
            val arity = FUNCTIONS[e.name] ?: fail("T-CALL", e.pos, "unknown function '${e.name}'")
            if (e.args.size != arity) fail("T-CALL", e.pos, "'${e.name}' takes $arity argument(s), got ${e.args.size}")
            if (e.args.any { typeOf(it, env) == Type.DURATION }) {
                fail("T-CALL", e.pos, "'${e.name}' takes a dimensionless argument, got Duration")
            }
            Type.SCALAR
        }
        is Expr.BinOp -> {
            val a = typeOf(e.left, env)
            val b = typeOf(e.right, env)
            when (e.op) {
                '+', '-' -> when {
                    a == Type.ZERO -> b
                    b == Type.ZERO || a == b -> a
                    else -> fail("T-ADD", e.pos, "cannot combine ${a.text} and ${b.text} with '${e.op}'")
                }
                '*' -> when {
                    a == Type.DURATION && b == Type.DURATION -> fail("T-MUL", e.pos, "cannot multiply two durations")
                    a == Type.DURATION || b == Type.DURATION -> Type.DURATION
                    a == Type.ZERO || b == Type.ZERO -> Type.ZERO
                    else -> Type.SCALAR
                }
                else -> when {
                    b == Type.ZERO -> fail("T-DIV", e.pos, "division by the literal zero")
                    b == Type.DURATION && a == Type.SCALAR -> fail("T-DIV", e.pos, "cannot divide Scalar by Duration")
                    b == Type.DURATION -> Type.SCALAR
                    else -> a
                }
            }
        }
    }

    fun check(org: Organism): Pair<Map<String, Any?>, List<Issue>> {
        val issues = mutableListOf<Issue>()
        fun typed(e: Expr, env: Map<String, Type>): Pair<Map<String, Any?>, Type?> {
            val t = try { typeOf(e, env) } catch (v: Violation) { issues += v.issue; null }
            return mapOf("expr" to render(e), "type" to t?.text) to t
        }
        val genes = org.genes.map { g ->
            val env = g.params.associate { it.name to declared(it.type) }
            val body = g.body.map { s ->
                when (s) {
                    is Stmt.Gate -> mapOf("kind" to "gate", "op" to s.op, "qubits" to s.qubits, "args" to s.args.map { a ->
                        val (doc, t) = typed(a, env)
                        if (t == Type.DURATION) issues += Issue("T-GATE", a.pos, "gate '${s.op}' takes an angle, got Duration")
                        doc
                    })
                    is Stmt.Wait -> {
                        val (doc, t) = typed(s.duration, env)
                        if (t == Type.SCALAR) issues += Issue("T-WAIT", s.duration.pos, "wait takes a Duration, got Scalar")
                        mapOf("kind" to "wait", "duration" to doc, "qubits" to s.qubits)
                    }
                    is Stmt.Echo -> mapOf("kind" to "echo", "pauli" to s.pauli.toString(), "qubits" to s.qubits)
                    is Stmt.Measure -> mapOf("kind" to "measure", "qubit" to s.qubit, "cbit" to s.cbit)
                    is Stmt.Barrier -> mapOf("kind" to "barrier", "qubits" to s.qubits)
                }
            }
            mapOf("name" to g.name, "ports" to g.ports, "body" to body,
                "params" to g.params.map { mapOf("name" to it.name, "declared" to it.type, "type" to declared(it.type).text) })
        }
        val byName = org.genes.associateBy { it.name }
        val instances = org.genome.map { inst ->
            val args = inst.args.mapIndexed { i, a ->
                val (doc, t) = typed(a, emptyMap())
                val p = byName[inst.gene]?.params?.getOrNull(i)
                if (p != null && t != null) {
                    if (declared(p.type) == Type.DURATION && t == Type.SCALAR) {
                        issues += Issue("T-INST", a.pos, "parameter '${p.name}' takes a Duration, got Scalar")
                    } else if (declared(p.type) == Type.SCALAR && t == Type.DURATION) {
                        issues += Issue("T-INST", a.pos, "parameter '${p.name}' (${p.type}) takes a Scalar, got Duration")
                    }
                }
                doc + ("param" to p?.name)
            }
            mapOf("gene" to inst.gene, "args" to args, "qubits" to inst.qubits)
        }
        return mapOf(
            "schema" to "dnalang.typed_ast.v1", "organism" to org.name, "lang_version" to org.langVersion,
            "ok" to issues.isEmpty(), "genes" to genes, "instances" to instances,
            "issues" to issues.map { mapOf("rule" to it.rule, "pos" to it.pos.toString(), "message" to it.message) },
        ) to issues
    }
}
