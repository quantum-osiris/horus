// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

/**
 * The dna::}{::lang syntax tree. Ported from dnalang-core `dnalang/ast.py` (see [DnaLang.PORTED_FROM]).
 * An organism holds gene templates and a genome that binds them to qubits. Nothing here is executed.
 */
data class Pos(val line: Int, val col: Int) {
    override fun toString() = "$line:$col"
}

enum class Dim(val text: String) { SCALAR("scalar"), DURATION("duration"), ZERO("zero") }

sealed interface Expr {
    val pos: Pos
    /** Height of the tree. The parser bounds it, so evaluation cannot overflow the stack. */
    val depth: Int

    data class Const(val value: Double, val exact: Rational, val dim: Dim, override val pos: Pos) : Expr {
        override val depth get() = 1
    }
    data class ParamRef(val name: String, override val pos: Pos) : Expr {
        override val depth get() = 1
    }
    data class BinOp(val op: Char, val left: Expr, val right: Expr, override val pos: Pos) : Expr {
        override val depth = 1 + maxOf(left.depth, right.depth)
    }
    data class Call(val name: String, val args: List<Expr>, override val pos: Pos) : Expr {
        override val depth = 1 + (args.maxOfOrNull { it.depth } ?: 0)
    }

    fun usesParameter(): Boolean = when (this) {
        is Const -> false
        is ParamRef -> true
        is BinOp -> left.usesParameter() || right.usesParameter()
        is Call -> args.any { it.usesParameter() }
    }
}

sealed interface Stmt {
    val pos: Pos

    data class Gate(val op: String, val args: List<Expr>, val qubits: List<String>, override val pos: Pos) : Stmt
    data class Wait(val duration: Expr, val qubits: List<String>, override val pos: Pos) : Stmt
    data class Echo(val pauli: Char, val qubits: List<String>, override val pos: Pos) : Stmt
    data class Measure(val qubit: String, val cbit: String, override val pos: Pos) : Stmt
    data class Barrier(val qubits: List<String>, override val pos: Pos) : Stmt
}

data class Param(val name: String, val type: String, val pos: Pos)

data class Gene(val name: String, val params: List<Param>, val ports: List<String>, val body: List<Stmt>, val pos: Pos)

/** A key-value gene: a rule (has `condition`), a regulator (has `trigger`) or plain data. */
data class KvGene(val name: String, val fields: Map<String, Any?>, val pos: Pos) {
    val kind: String get() = when {
        "condition" in fields -> "rule"
        "trigger" in fields -> "regulator"
        else -> "data"
    }
}

data class GeneInstance(val gene: String, val args: List<Expr>, val qubits: List<Int>, val pos: Pos)

data class Organism(
    val name: String,
    val meta: Map<String, Any?>,
    val genes: List<Gene>,
    val genome: List<GeneInstance>,
    val fitness: String?,
    val pos: Pos,
    val kvGenes: List<KvGene>,
    val sections: Map<String, Map<String, Any?>>,
    val parseWarnings: List<String>,
    val langVersion: String,
) {
    val rules: List<KvGene> get() = kvGenes.filter { it.kind == "rule" }
    val regulators: List<KvGene> get() = kvGenes.filter { it.kind == "regulator" }
}

/** A source error. The message starts with `line:col: ` whenever the position is known. */
open class DnaError(message: String) : IllegalArgumentException(message)
class LexError(message: String) : DnaError(message)
class ParseError(message: String) : DnaError(message)
class SemaError(message: String) : DnaError(message)
class TimingError(message: String) : DnaError(message)
class IrError(message: String) : DnaError(message)
