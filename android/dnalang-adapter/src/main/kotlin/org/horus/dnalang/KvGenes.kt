// SPDX-License-Identifier: Apache-2.0
package org.horus.dnalang

import java.math.BigInteger
import java.util.Locale

/**
 * Static checks for rule and regulator genes, ported from dnalang-core `rules_ir.py`, `action_dsl.py`
 * and `regulation.py`. They are checked here, not run: this module executes circuit genes only.
 */
internal object KvGenes {
    private class Problem(message: String) : Exception(message)

    private val OPS = setOf("emit", "set", "send", "sever", "route", "adjust", "if", "seq",
        "reg", "var", "last", "not", "eq", "and", "or", "add")
    private val TOKEN = Regex("""\(|\)|[^\s()]+""")
    private val WHEN = Regex("""when\s+([a-z_][a-z0-9_]*)\s*(<=|>=|==|<|>)\s*(-?[0-9.]+(?:e-?\d+)?)""")

    fun check(org: Organism, errors: MutableList<String>, warnings: MutableList<String>) {
        val ids = hashSetOf<String>()
        org.kvGenes.forEachIndexed { i, g ->
            val id = id(g, i)
            if (id in ids) errors += "${g.pos}: duplicate gene id '$id'"
            ids += id
            if (g.kind == "data") warnings += "${g.pos}: gene '${g.name}' has neither condition nor trigger (data only)"
        }
        try { if (org.rules.isNotEmpty()) rules(org) } catch (e: Problem) { errors += e.message!! }
        try { if (org.regulators.isNotEmpty()) regulators(org) } catch (e: Problem) { errors += e.message!! }
        val declared = org.meta["metrics"] as? List<*> ?: return
        for (g in org.regulators) {
            val t = try { trigger(PyText.str(g.fields["trigger"]), true) } catch (_: Problem) { continue }
            if (t.first == "when" && t.second !in declared) {
                warnings += "${g.pos}: gene '${g.name}' triggers on undeclared metric '${t.second}'"
            }
        }
    }

    private fun id(g: KvGene, i: Int) = if ("id" in g.fields) PyText.str(g.fields["id"]) else "G$i"

    private fun rules(org: Organism) {
        val rules = org.rules
        val widths = rules.map { val c = PyText.str(it.fields["condition"]); c.codePointCount(0, c.length) }.toSortedSet()
        if (widths.size != 1) throw Problem("organism '${org.name}': rule conditions have mixed widths $widths")
        for (g in rules) {
            if (PyText.str(g.fields["condition"]).any { it !in "01#" }) {
                throw Problem("${g.pos}: gene '${g.name}' condition must be over 0/1/#")
            }
            action(g)
            val e = g.fields["expression"] ?: 1.0
            if (e !is Double && e !is Boolean && (e as? String)?.trim()?.toDoubleOrNull() == null) {
                throw Problem("${g.pos}: gene '${g.name}' expression must be a number")
            }
        }
    }

    private fun regulators(org: Organism) {
        val fold = org.langVersion !in Parser.STRICT_VERSIONS
        class Reg(val name: String, val deps: List<String>, val trigger: Pair<String, String?>)
        val byId = linkedMapOf<String, Reg>()
        org.kvGenes.forEachIndexed { i, g ->
            if (g.kind != "regulator") return@forEachIndexed
            val t = try { trigger(PyText.str(g.fields["trigger"]), fold) } catch (e: Problem) {
                throw Problem("${g.pos}: gene '${g.name}': ${e.message}")
            }
            action(g)
            val reg = Reg(g.name, strings(g, "dependencies"), t)
            strings(g, "outputs")
            val id = id(g, i)
            if (id in byId) throw Problem("${g.pos}: duplicate gene id '$id'")
            byId[id] = reg
        }
        for (r in byId.values) {
            for (d in r.deps) if (d !in byId) throw Problem("regulator '${r.name}' depends on unknown gene '$d'")
            // Python renders and re-parses the trigger, which upper-cases an `after` id when folding case.
            if (r.trigger.first == "after" && r.trigger.second !in byId) {
                throw Problem("regulator '${r.name}' trigger refers to unknown gene '${r.trigger.second}'")
            }
        }
        val done = hashSetOf<String>()
        fun visit(id: String, path: List<String>) {
            if (id in done) return
            if (id in path) throw Problem("dependency cycle: " + (path + id).joinToString(" -> "))
            for (d in byId.getValue(id).deps) visit(d, path + id)
            done += id
        }
        for (id in byId.keys) visit(id, emptyList())
    }

    private fun strings(g: KvGene, key: String): List<String> = when (val v = g.fields[key]) {
        null, false, "", 0.0 -> emptyList()
        is List<*> -> v.map { PyText.str(it) }
        is String -> v.codePoints().toArray().map { String(Character.toChars(it)) }
        else -> throw Problem("${g.pos}: gene '${g.name}' $key must be a list")
    }

    private fun action(g: KvGene) {
        val src = g.fields["action"] as? String ?: throw Problem("${g.pos}: gene '${g.name}' has no action")
        try { validate(parse(src)) } catch (e: Problem) {
            throw Problem("${g.pos}: gene '${g.name}' action: ${e.message}")
        }
    }

    private fun parse(text: String): Any {
        val toks = TOKEN.findAll(text).map { it.value }.toList()
        if (toks.isEmpty()) throw Problem("empty action")
        var pos = 0
        fun read(depth: Int): Any {
            if (depth > Parser.MAX_DEPTH) throw Problem("nested more than ${Parser.MAX_DEPTH} levels deep")
            if (pos >= toks.size) throw Problem("unexpected end of action")
            val t = toks[pos++]
            if (t == "(") {
                val out = mutableListOf<Any>()
                while (pos < toks.size && toks[pos] != ")") out += read(depth + 1)
                if (pos >= toks.size) throw Problem("missing ')'")
                pos++
                return out
            }
            if (t == ")") throw Problem("unexpected ')'")
            return t.toBigIntegerOrNull() ?: t.takeIf { it.last().isDigit() || it.last() == '.' }?.toDoubleOrNull() ?: t
        }
        val node = read(0)
        if (pos != toks.size) throw Problem("trailing tokens")
        return node
    }

    private fun validate(node: Any) {
        if (node !is List<*>) return
        if (node.isEmpty()) throw Problem("empty node")
        if (node[0] !in OPS) throw Problem("unknown op ${show(node[0])}")
        for (a in node.drop(1)) validate(a!!)
    }

    private fun show(v: Any?): String = when (v) {
        is BigInteger -> v.toString()
        is Double -> FloatText.repr(v)
        is List<*> -> v.joinToString(", ", "[", "]") { show(it) }
        else -> PyText.repr(v.toString())
    }

    /** Returns (kind, reference). */
    private fun trigger(text: String, foldCase: Boolean): Pair<String, String?> {
        val raw = text.trim().split(Regex("""\s+""")).joinToString(" ")
        val t = raw.lowercase(Locale.ROOT)
        val rest = raw.substringAfter(' ', "")
        if (!foldCase && rest.isNotEmpty()) when (raw.substringBefore(' ').lowercase(Locale.ROOT)) {
            "after" -> return "after" to rest
            "on_signal" -> return "signal" to rest
        }
        return when {
            t == "on_genesis" || t == "genesis" -> "genesis" to null
            t == "continuous" || t == "on_tick" || t == "always" -> "continuous" to null
            t == "on_error" -> "error" to null
            t.startsWith("after ") -> "after" to t.substringAfter(' ').uppercase(Locale.ROOT)
            t.startsWith("on_signal ") -> "signal" to t.substringAfter(' ')
            else -> {
                val m = WHEN.matchEntire(t) ?: throw Problem("unknown trigger ${PyText.repr(text)}")
                if (m.groupValues[3].toDoubleOrNull() == null) {
                    throw Problem("could not convert string to float: ${PyText.repr(m.groupValues[3])}")
                }
                "when" to m.groupValues[1]
            }
        }
    }
}
