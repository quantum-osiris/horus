// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

import java.util.Locale

/** Recursive-descent parser. Ported from dnalang-core `dnalang/parser.py`; the messages are the same text. */
class Parser private constructor(private val toks: List<Token>) {
    private var i = 0
    private var nesting = 0
    private val warnings = mutableListOf<String>()
    private var version = DEFAULT_VERSION
    private val strict get() = version in STRICT_VERSIONS

    private val cur get() = toks[i]
    private fun peek() = toks[minOf(i + 1, toks.size - 1)]

    private fun err(message: String, tok: Token = cur): Nothing =
        throw ParseError("${tok.pos}: $message (got ${tok.kind} ${PyText.repr(tok.text)})")

    private fun warn(tok: Token, code: String, message: String) {
        if (strict) throw ParseError("${tok.pos}: $code: $message (an error under 'lang dna $version')")
        warnings += "${tok.pos}: $code: $message"
    }

    private fun accept(kind: Tok, text: String? = null): Token? =
        cur.takeIf { it.kind == kind && (text == null || it.text == text) }?.also { i++ }

    private fun expect(kind: Tok, text: String? = null): Token = accept(kind, text) ?: err("expected ${text ?: kind.name}")
    private fun sym(c: String) = accept(Tok.SYM, c) != null
    private fun kw(word: String) = accept(Tok.KEYWORD, word) != null
    private fun atKeyword(vararg words: String) = cur.kind == Tok.KEYWORD && cur.text in words

    /** `( item, item, ... )` after the opening bracket was taken; may be empty. */
    private inline fun commaList(close: String, item: () -> Unit) {
        if (sym(close)) return
        while (true) {
            item()
            if (sym(close)) return
            expect(Tok.SYM, ",")
        }
    }

    private fun pragma() {
        if (!(cur.kind == Tok.IDENT && cur.text.lowercase(Locale.ROOT) == "lang")) return
        i++
        if (!kw("dna")) err("expected 'dna' after 'lang'")
        val v = cur
        if (v.kind != Tok.NUMBER || !VERSION.matches(v.text)) err("expected a language version such as 0.5")
        if (v.text !in SUPPORTED_VERSIONS) {
            err("unsupported language version ${v.text}; supported: ${SUPPORTED_VERSIONS.joinToString(", ")}", v)
        }
        i++
        expect(Tok.SYM, ";")
        version = v.text
    }

    private fun organism(): Organism {
        pragma()
        val start = cur
        if (!kw("organism")) err("expected 'organism'")
        val name = expect(Tok.IDENT).text
        expect(Tok.SYM, "{")
        var meta: Map<String, Any?> = emptyMap()
        var seenMeta = false
        val sections = linkedMapOf<String, Map<String, Any?>>()
        val genes = mutableListOf<Gene>()
        val kvGenes = mutableListOf<KvGene>()
        var genome: List<GeneInstance>? = null
        var fitness: Token? = null
        while (!sym("}")) {
            if (atKeyword("meta")) {
                val tok = toks[i++]
                if (seenMeta) warn(tok, "duplicate-meta", "a second 'meta' block replaces the first; merge them into one block")
                meta = keyValues("'meta' block")
                seenMeta = true
            } else if (atKeyword("dna", "metrics")) {
                val tok = toks[i++]
                if (tok.text in sections) {
                    warn(tok, "duplicate-section", "a second '${tok.text}' block replaces the first; merge them into one block")
                }
                sections[tok.text] = keyValues("'${tok.text}' block")
            } else if (kw("gene")) {
                if (peek().kind == Tok.SYM && peek().text == "{") kvGenes += kvGene() else genes += gene()
            } else if (kw("genome")) {
                if (genome != null) err("duplicate genome block")
                genome = genome(kvGenes)
            } else if (kw("fitness")) {
                val tok = expect(Tok.IDENT)
                fitness?.let {
                    warn(tok, "duplicate-fitness", "'fitness ${tok.text}' replaces 'fitness ${it.text}' declared at ${it.pos}")
                }
                fitness = tok
                sym(";")
            } else err("expected meta, gene, genome or fitness")
        }
        if (genome == null && kvGenes.isEmpty()) throw ParseError("${start.pos}: organism '$name' has no genome block")
        expect(Tok.EOF)
        return Organism(name, meta, genes, genome.orEmpty(), fitness?.text, start.pos, kvGenes, sections, warnings.toList(), version)
    }

    private fun value(): Any? {
        accept(Tok.STRING)?.let { return it.text }
        accept(Tok.NUMBER)?.let { return exact(it).first.toDouble() }
        if (kw("true")) return true
        if (kw("false")) return false
        if (sym("[")) return nested {
            val out = mutableListOf<Any?>()
            while (!sym("]")) {
                out += value()
                if (!sym(",") && !(cur.kind == Tok.SYM && cur.text == "]")) {
                    warn(cur, "list-missing-comma", "list elements are not separated by ','; write a comma between them")
                }
            }
            out
        }
        if (cur.kind == Tok.IDENT) return expect(Tok.IDENT).text
        err("expected a value (string, number, true/false, [list])")
    }

    private fun kvGene(): KvGene {
        val pos = cur.pos
        val name = expect(Tok.IDENT).text
        return KvGene(name, keyValues("gene '$name'"), pos)
    }

    private fun keyValues(where: String): Map<String, Any?> {
        expect(Tok.SYM, "{")
        val out = linkedMapOf<String, Any?>()
        val first = hashMapOf<String, Pos>()
        while (!sym("}")) {
            val key = accept(Tok.IDENT) ?: accept(Tok.KEYWORD) ?: err("expected a key")
            expect(Tok.SYM, ":")
            if (key.text in out) {
                warn(key, "duplicate-key", "key '${key.text}' repeated in $where (first at ${first[key.text]}); the last value is kept")
            } else first[key.text] = key.pos
            out[key.text] = value()
            sym(",")
        }
        return out
    }

    private fun gene(): Gene {
        val name = expect(Tok.IDENT)
        val params = mutableListOf<Param>()
        expect(Tok.SYM, "(")
        commaList(")") {
            val p = expect(Tok.IDENT)
            expect(Tok.SYM, ":")
            if (!atKeyword("angle", "duration", "int")) err("parameter type must be angle, duration or int")
            params += Param(p.text, toks[i++].text, p.pos)
        }
        if (!kw("on")) err("expected 'on' <ports>")
        val ports = names()
        expect(Tok.SYM, "{")
        val body = mutableListOf<Stmt>()
        while (!sym("}")) body += stmt()
        return Gene(name.text, params, ports, body, name.pos)
    }

    private fun names(): List<String> {
        val out = mutableListOf(expect(Tok.IDENT).text)
        while (sym(",")) out += expect(Tok.IDENT).text
        return out
    }

    private fun <T> finish(value: T): T { expect(Tok.SYM, ";"); return value }

    private fun stmt(): Stmt {
        val t = cur
        if (kw("wait")) {
            expect(Tok.SYM, "(")
            val d = expr()
            expect(Tok.SYM, ")")
            return finish(Stmt.Wait(d, names(), t.pos))
        }
        if (kw("echo")) {
            expect(Tok.SYM, "(")
            val p = expect(Tok.IDENT).text.uppercase(Locale.ROOT)
            if (p != "X" && p != "Y") err("echo pulse must be X or Y", t)
            expect(Tok.SYM, ")")
            return finish(Stmt.Echo(p[0], names(), t.pos))
        }
        if (kw("cleave")) {
            val q = expect(Tok.IDENT).text
            expect(Tok.ARROW)
            return finish(Stmt.Measure(q, expect(Tok.IDENT).text, t.pos))
        }
        if (kw("barrier")) return finish(Stmt.Barrier(names(), t.pos))
        val op = if (t.kind == Tok.IDENT) Lexer.GATE_ALIASES[t.text] else null
        if (op == null) err("expected a statement")
        i++
        return finish(Stmt.Gate(op, arguments(), names(), t.pos))
    }

    private fun arguments(): List<Expr> {
        val args = mutableListOf<Expr>()
        if (sym("(")) commaList(")") { args += expr() }
        return args
    }

    private fun genome(kvGenes: MutableList<KvGene>): List<GeneInstance> {
        expect(Tok.SYM, "{")
        val out = mutableListOf<GeneInstance>()
        while (!sym("}")) {
            if (kw("gene")) { kvGenes += kvGene(); continue }
            val t = expect(Tok.IDENT)
            val args = arguments()
            expect(Tok.SYM, "@")
            expect(Tok.SYM, "[")
            val qs = mutableListOf(qubitIndex())
            while (sym(",")) qs += qubitIndex()
            expect(Tok.SYM, "]")
            out += finish(GeneInstance(t.text, args, qs, t.pos))
        }
        return out
    }

    private inline fun <T> nested(block: () -> T): T {
        if (++nesting > MAX_DEPTH) throw ParseError("${cur.pos}: nested more than $MAX_DEPTH levels deep")
        return block().also { nesting-- }
    }

    private fun binary(op: Token, left: Expr, right: Expr): Expr = bounded(Expr.BinOp(op.text[0], left, right, op.pos))

    private fun bounded(e: Expr): Expr {
        if (e.depth > MAX_DEPTH) throw ParseError("${e.pos}: expression has more than $MAX_DEPTH chained operations")
        return e
    }

    private fun operator(chars: String): Token? = cur.takeIf { it.kind == Tok.SYM && it.text in chars }?.also { i++ }

    private fun expr(): Expr = nested {
        var left = term()
        while (true) { val op = operator("+-") ?: break; left = binary(op, left, term()) }
        left
    }

    private fun term(): Expr {
        var left = unary()
        while (true) { val op = operator("*/") ?: break; left = binary(op, left, unary()) }
        return left
    }

    private fun unary(): Expr {
        val op = operator("-") ?: return primary()
        return nested { binary(op, Expr.Const(0.0, Rational.ZERO, Dim.ZERO, op.pos), unary()) }
    }

    private fun primary(): Expr {
        val t = cur
        if (accept(Tok.NUMBER) != null) {
            val (exact, dim) = exact(t)
            return Expr.Const(exact.toDouble(), exact, dim, t.pos)
        }
        if (accept(Tok.IDENT) != null) {
            if (!(cur.kind == Tok.SYM && cur.text == "(")) return Expr.ParamRef(t.text, t.pos)
            return bounded(Expr.Call(t.text, arguments(), t.pos))
        }
        if (sym("(")) return expr().also { expect(Tok.SYM, ")") }
        err("expected an expression")
    }

    private fun exact(t: Token): Pair<Rational, Dim> =
        try { Timing.parseNumber(t.text) } catch (e: TimingError) { throw TimingError("${t.pos}: ${e.message}") }

    private fun qubitIndex(): Int {
        val negative = sym("-")
        val t = expect(Tok.NUMBER)
        if (strict && !t.text.all { it in '0'..'9' }) err("qubit index must be a plain integer under 'lang dna $version'", t)
        val (v, dim) = exact(t)
        if (dim == Dim.DURATION || !v.isInteger) err("expected an integer", t)
        if (v.num.bitLength() > 31) throw ParseError("${t.pos}: qubit index ${t.text} is too large")
        return if (negative) -v.num.toInt() else v.num.toInt()
    }

    companion object {
        const val DEFAULT_VERSION = "0.4"
        val SUPPORTED_VERSIONS = listOf("0.4", "0.5")
        val STRICT_VERSIONS = setOf("0.5")
        const val MAX_DEPTH = 200
        private val VERSION = Regex("""\d+\.\d+""")

        /** The version named by a leading `lang dna X.Y;`. It picks the lexing mode; the parser still checks it. */
        private fun declaredVersion(src: String): String? {
            val head = try { Lexer.tokenize(src, maxTokens = 4) } catch (_: LexError) { return null }
            val ok = head.size == 4 && head[0].kind == Tok.IDENT && head[0].text.lowercase(Locale.ROOT) == "lang" &&
                head[1].kind == Tok.KEYWORD && head[1].text == "dna" && head[2].kind == Tok.NUMBER &&
                head[3].kind == Tok.SYM && head[3].text == ";"
            return if (ok) head[2].text else null
        }

        fun parse(src: String): Organism =
            Parser(Lexer.tokenize(src, strict = declaredVersion(src) in STRICT_VERSIONS)).organism()
    }
}
